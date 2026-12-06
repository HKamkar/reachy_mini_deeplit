"""Tests for the memory.* JSON-RPC methods."""

from typing import Any
from pathlib import Path
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reachy_mini.apps.jsonrpc_server import JsonRpcServer
import reachy_mini_deeplit.memory_routes as memory_routes_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import (
    MAX_FACTS,
    add_memory_fact,
    list_memory_facts,
    active_memory_scope,
    format_memory_for_prompt,
)
from reachy_mini_deeplit.memory_routes import register_memory_methods
from reachy_mini_deeplit.conversation_store import append_turn, recent_turns


def _rpc_call(client: TestClient, method: str, params: dict[str, object] | None = None) -> dict[str, Any]:
    with client.websocket_connect("/rpc") as websocket:
        websocket.send_json({"jsonrpc": "2.0", "id": "1", "method": method, "params": params or {}})
        response: dict[str, Any] = websocket.receive_json()
        return response


def _client(
    instance_path: Path,
    enabled_calls: list[bool] | None = None,
    refreshed: list[bool] | None = None,
    live: bool = True,
    restarted: list[bool] | None = None,
) -> TestClient:
    app = FastAPI()
    rpc = JsonRpcServer()

    def _set_enabled(enabled: bool) -> None:
        if enabled_calls is not None:
            enabled_calls.append(enabled)
        config.MEMORY_ENABLED = enabled

    async def _refresh_instructions() -> bool:
        if refreshed is not None:
            refreshed.append(True)
        return live

    async def _forget_live_conversation(scope: str, delete: Callable[[], None]) -> bool:
        # The live session belongs to the active personality.
        if not live or scope != active_memory_scope():
            return False
        delete()
        if restarted is not None:
            restarted.append(True)
        return True

    register_memory_methods(
        rpc,
        instance_path=instance_path,
        set_enabled=_set_enabled,
        refresh_instructions=_refresh_instructions,
        forget_live_conversation=_forget_live_conversation,
    )
    rpc.mount(app)
    return TestClient(app)


def test_list_returns_facts_newest_first(tmp_path: Path) -> None:
    """The client sees stored facts with the cap and the enabled flag."""
    add_memory_fact(tmp_path, "Has a dog named Mochi")
    add_memory_fact(tmp_path, "Prefers replies in French")

    result = _rpc_call(_client(tmp_path), "memory.list")["result"]

    assert [fact["text"] for fact in result["facts"]] == [
        "Prefers replies in French",
        "Has a dog named Mochi",
    ]
    assert result["max_facts"] == 60
    assert result["enabled"] is True


def test_forget_by_id(tmp_path: Path) -> None:
    """A list-and-tap client removes the exact fact it displayed."""
    kept = add_memory_fact(tmp_path, "Has a dog named Mochi")
    doomed = add_memory_fact(tmp_path, "Prefers replies in French")
    assert kept is not None and doomed is not None

    refreshed: list[bool] = []
    result = _rpc_call(_client(tmp_path, refreshed=refreshed), "memory.forget", {"id": doomed.id})["result"]

    assert result["removed"]["id"] == doomed.id
    assert [fact.id for fact in list_memory_facts(tmp_path)] == [kept.id]
    # The fact is in the live prompt too, so forgetting must refresh it.
    assert result["applied_live"] is True
    assert refreshed == [True]


def test_forget_of_nothing_leaves_the_session_alone(tmp_path: Path) -> None:
    """No fact removed means no prompt change worth pushing."""
    refreshed: list[bool] = []

    result = _rpc_call(_client(tmp_path, refreshed=refreshed), "memory.forget", {"id": "m_missing"})["result"]

    assert result == {"ok": True, "removed": None, "applied_live": False}
    assert refreshed == []


def test_forget_by_query_still_works(tmp_path: Path) -> None:
    """The substring path the model's forget tool uses is unchanged."""
    add_memory_fact(tmp_path, "Has a dog named Mochi")

    result = _rpc_call(_client(tmp_path), "memory.forget", {"query": "mochi"})["result"]

    assert result["removed"]["text"] == "Has a dog named Mochi"
    assert list_memory_facts(tmp_path) == []


def test_forget_without_target_is_invalid(tmp_path: Path) -> None:
    """Refusing an empty forget avoids deleting an arbitrary fact."""
    error = _rpc_call(_client(tmp_path), "memory.forget")["error"]

    assert error["data"]["reason"] == "invalid_params"


def test_clear_empties_the_store_and_the_live_prompt(tmp_path: Path) -> None:
    """Facts live in the prompt, so clearing must also refresh the session."""
    add_memory_fact(tmp_path, "Has a dog named Mochi")
    refreshed: list[bool] = []

    result = _rpc_call(_client(tmp_path, refreshed=refreshed), "memory.clear")["result"]

    assert result == {"ok": True, "applied_live": True}
    assert list_memory_facts(tmp_path) == []
    assert refreshed == [True]


def test_clear_reports_when_no_session_was_live(tmp_path: Path) -> None:
    """With no connection the store is still emptied; the next session rebuilds."""
    add_memory_fact(tmp_path, "Has a dog named Mochi")

    result = _rpc_call(_client(tmp_path, live=False), "memory.clear")["result"]

    assert result == {"ok": True, "applied_live": False}
    assert list_memory_facts(tmp_path) == []


def test_set_enabled_stops_prompt_injection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Turning memory off keeps the facts but drops them from the prompt."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    add_memory_fact(tmp_path, "Has a dog named Mochi")
    assert "Mochi" in format_memory_for_prompt(tmp_path)

    calls: list[bool] = []
    refreshed: list[bool] = []
    result = _rpc_call(_client(tmp_path, calls, refreshed), "memory.set_enabled", {"enabled": False})["result"]

    assert calls == [False]
    # Read live, so a prompt refresh applies it without a reconnect.
    assert result == {"enabled": False, "applied_live": True}
    assert refreshed == [True]
    assert format_memory_for_prompt(tmp_path) == ""
    assert len(list_memory_facts(tmp_path)) == 1


def test_set_enabled_rejects_non_boolean(tmp_path: Path) -> None:
    """A malformed toggle must not silently disable memory."""
    error = _rpc_call(_client(tmp_path), "memory.set_enabled", {"enabled": "yes"})["error"]

    assert error["data"]["reason"] == "invalid_params"


def test_list_without_scope_returns_what_the_active_personality_knows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone app's plain memory.list gets the personality's own facts and the household's, tagged, newest first."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    add_memory_fact(tmp_path, "Promised a story", "queen_antennette")
    add_memory_fact(tmp_path, "The dog is called Pashmak", "household")
    add_memory_fact(tmp_path, "Likes jazz", "default")

    facts = _rpc_call(_client(tmp_path), "memory.list")["result"]["facts"]

    assert {(fact["text"], fact["scope"]) for fact in facts} == {
        ("Promised a story", "queen_antennette"),
        ("The dog is called Pashmak", "household"),
    }
    assert [fact["createdAt"] for fact in facts] == sorted((fact["createdAt"] for fact in facts), reverse=True)


def test_overview_counts_facts_and_saved_turns_per_personality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The memory page's picker shows every personality with its counts."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    add_memory_fact(tmp_path, "Promised a story", "queen_antennette")
    add_memory_fact(tmp_path, "The dog is called Pashmak", "household")
    append_turn(tmp_path, "queen_antennette", "user", "Hello", at=1)

    overview = _rpc_call(_client(tmp_path), "memory.overview")["result"]

    queen = next(entry for entry in overview["personalities"] if entry["name"] == "queen_antennette")
    assert (queen["facts"], queen["turns"], queen["active"]) == (1, 1, True)
    assert overview["household"]["facts"] == 1


def test_move_puts_a_fact_in_the_household(tmp_path: Path) -> None:
    """A fact a personality saved for itself can be shared with all of them."""
    fact = add_memory_fact(tmp_path, "The dog is called Pashmak", "queen_antennette")
    assert fact is not None

    result = _rpc_call(
        _client(tmp_path), "memory.move", {"id": fact.id, "from": "queen_antennette", "to": "household"}
    )

    assert result["result"]["moved"]["text"] == "The dog is called Pashmak"
    assert [f.text for f in list_memory_facts(tmp_path, "household")] == ["The dog is called Pashmak"]


def test_unknown_scope_is_refused(tmp_path: Path) -> None:
    """Only the household and existing personalities are lists."""
    error = _rpc_call(_client(tmp_path), "memory.list", {"scope": "nobody"})["error"]

    assert error["data"]["reason"] == "invalid_scope"


@pytest.mark.parametrize(("active", "expect_restart"), [("queen_antennette", True), ("default", False)])
def test_forgetting_a_conversation_restarts_only_the_one_in_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active: str, expect_restart: bool
) -> None:
    """Forgetting the active personality's conversation starts it over; another one's is just deleted."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", active)
    append_turn(tmp_path, "queen_antennette", "user", "Hello", at=1)
    restarted: list[bool] = []

    result = _rpc_call(
        _client(tmp_path, restarted=restarted), "memory.forget_conversation", {"scope": "queen_antennette"}
    )["result"]

    assert recent_turns(tmp_path, "queen_antennette") == []
    assert result["restarted"] is expect_restart
    assert bool(restarted) is expect_restart


def test_phone_calls_without_scope_act_on_everything_the_personality_knows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clear empties what the list showed; forget by id finds a fact listed before a switch."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    add_memory_fact(tmp_path, "Promised a story", "queen_antennette")
    add_memory_fact(tmp_path, "The dog is called Pashmak", "household")
    jazz = add_memory_fact(tmp_path, "Likes jazz", "default")
    assert jazz is not None
    client = _client(tmp_path)

    assert _rpc_call(client, "memory.forget", {"id": jazz.id})["result"]["removed"]["text"] == "Likes jazz"
    _rpc_call(client, "memory.clear")

    assert list_memory_facts(tmp_path, "queen_antennette") == []
    assert list_memory_facts(tmp_path, "household") == []


def test_a_hidden_active_personality_can_still_be_managed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A personality hidden from the picker may still be the one talking; its memory page must load."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "secret_agent")
    monkeypatch.setattr(memory_routes_mod, "list_personalities", lambda: ["default"])
    add_memory_fact(tmp_path, "Knows the code", "secret_agent")
    client = _client(tmp_path)

    overview = _rpc_call(client, "memory.overview")["result"]
    facts = _rpc_call(client, "memory.list", {"scope": "secret_agent"})["result"]["facts"]

    assert "secret_agent" in [entry["name"] for entry in overview["personalities"]]
    assert [fact["text"] for fact in facts] == ["Knows the code"]


def test_moving_into_a_full_list_reports_it(tmp_path: Path) -> None:
    """The page says the list is full instead of losing a fact."""
    for index in range(MAX_FACTS):
        add_memory_fact(tmp_path, f"Household fact {index}", "household")
    fact = add_memory_fact(tmp_path, "One more", "queen_antennette")
    assert fact is not None

    error = _rpc_call(_client(tmp_path), "memory.move", {"id": fact.id, "from": "queen_antennette", "to": "household"})

    assert error["error"]["data"]["reason"] == "list_full"
