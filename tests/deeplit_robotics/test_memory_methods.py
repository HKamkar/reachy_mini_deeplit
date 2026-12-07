"""Deeplit Robotics' memory.* methods, which replace Pollen's in the console."""

from typing import Any
from pathlib import Path
from collections.abc import Callable

import pytest

import reachy_mini_deeplit.memory_routes as pollens_routes
import reachy_mini_deeplit.deeplit_robotics.memory_routes as routes_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import MAX_FACTS, add_memory_fact, list_memory_facts
from reachy_mini_deeplit.deeplit_robotics.memory import HOUSEHOLD_SCOPE, memory_dir, active_memory_scope
from reachy_mini_deeplit.deeplit_robotics.conversation_store import append_turn, recent_turns


Methods = dict[str, Callable[[dict[str, Any]], Any]]


class FakeRpc:
    """Collects registered methods."""

    def __init__(self) -> None:
        """Start empty."""
        self.methods: Methods = {}

    def register(self, name: str, method: Callable[[dict[str, Any]], Any]) -> None:
        """Keep the method by name."""
        self.methods[name] = method


@pytest.fixture(autouse=True)
def _memory_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)


def _methods(instance_path: Path, restarted: list[bool] | None = None, live: bool = True) -> Methods:
    async def _refresh_instructions() -> bool:
        return live

    async def _forget_live_conversation(scope: str, delete: Callable[[], None]) -> bool:
        # The live session belongs to the active personality.
        if not live or scope != active_memory_scope():
            return False
        delete()
        if restarted is not None:
            restarted.append(True)
        return True

    rpc = FakeRpc()
    routes_mod.register_memory_methods(
        rpc,
        instance_path=instance_path,
        set_enabled=lambda enabled: setattr(config, "MEMORY_ENABLED", enabled),
        refresh_instructions=_refresh_instructions,
        forget_live_conversation=_forget_live_conversation,
    )
    return rpc.methods


def _add(instance: Path, scope: str, text: str) -> str:
    fact = add_memory_fact(memory_dir(instance, scope), text)
    assert fact is not None
    return fact.id


@pytest.mark.asyncio
async def test_pollens_methods_are_all_answered_with_pollens_keys(tmp_path: Path) -> None:
    """A client written for Pollen's memory.* (the phone app) gets every method and every key it reads."""
    pollens_rpc = FakeRpc()

    async def _refresh_instructions() -> bool:
        return True

    pollens_routes.register_memory_methods(
        pollens_rpc,
        instance_path=tmp_path / "pollens",
        set_enabled=lambda enabled: setattr(config, "MEMORY_ENABLED", enabled),
        refresh_instructions=_refresh_instructions,
    )
    ours = _methods(tmp_path / "ours")
    assert set(pollens_rpc.methods) <= set(ours)

    calls: list[tuple[str, dict[str, Any]]] = [
        ("memory.list", {}),
        ("memory.forget", {"query": "Mochi"}),
        ("memory.forget", {"id": "missing"}),
        ("memory.clear", {}),
        ("memory.set_enabled", {"enabled": True}),
    ]
    for instance, methods in ((tmp_path / "pollens", pollens_rpc.methods), (tmp_path / "ours", ours)):
        add_memory_fact(instance, "Has a dog named Mochi")
        add_memory_fact(instance, "Prefers replies in French")
    for name, params in calls:
        pollens = await pollens_rpc.methods[name](dict(params))
        result = await ours[name](dict(params))
        assert set(pollens) <= set(result), name
        if name == "memory.list":
            assert set(pollens["facts"][0]) <= set(result["facts"][0])
        if name == "memory.forget" and pollens["removed"] is not None:
            assert set(pollens["removed"]) <= set(result["removed"])


@pytest.mark.asyncio
async def test_list_without_scope_returns_what_the_active_personality_knows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone app's plain memory.list gets the personality's own facts and the household's, tagged, newest first."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    _add(tmp_path, "queen_antennette", "Promised a story")
    _add(tmp_path, HOUSEHOLD_SCOPE, "The dog is called Pashmak")
    _add(tmp_path, "default", "Likes jazz")

    facts = (await _methods(tmp_path)["memory.list"]({}))["facts"]

    assert {(fact["text"], fact["scope"]) for fact in facts} == {
        ("Promised a story", "queen_antennette"),
        ("The dog is called Pashmak", HOUSEHOLD_SCOPE),
    }
    assert [fact["createdAt"] for fact in facts] == sorted((fact["createdAt"] for fact in facts), reverse=True)


@pytest.mark.asyncio
async def test_overview_counts_facts_and_saved_turns_per_personality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The memory page's picker shows every personality with its counts."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    _add(tmp_path, "queen_antennette", "Promised a story")
    _add(tmp_path, HOUSEHOLD_SCOPE, "The dog is called Pashmak")
    append_turn(tmp_path, "queen_antennette", "user", "Hello", at=1)

    overview = await _methods(tmp_path)["memory.overview"]({})

    queen = next(entry for entry in overview["personalities"] if entry["name"] == "queen_antennette")
    assert (queen["facts"], queen["turns"], queen["active"]) == (1, 1, True)
    assert overview["household"]["facts"] == 1


@pytest.mark.asyncio
async def test_move_puts_a_fact_in_the_household(tmp_path: Path) -> None:
    """A fact a personality saved for itself can be shared with all of them."""
    fact_id = _add(tmp_path, "queen_antennette", "The dog is called Pashmak")

    result = await _methods(tmp_path)["memory.move"]({"id": fact_id, "from": "queen_antennette", "to": "household"})

    assert result["moved"]["text"] == "The dog is called Pashmak"
    assert [f.text for f in list_memory_facts(memory_dir(tmp_path, HOUSEHOLD_SCOPE))] == ["The dog is called Pashmak"]


@pytest.mark.asyncio
async def test_unknown_scope_is_refused(tmp_path: Path) -> None:
    """Only the household and existing personalities are lists."""
    with pytest.raises(routes_mod.JsonRpcError) as refused:
        await _methods(tmp_path)["memory.list"]({"scope": "nobody"})

    assert refused.value.reason == "invalid_scope"


@pytest.mark.asyncio
@pytest.mark.parametrize(("active", "expect_restart"), [("queen_antennette", True), ("default", False)])
async def test_forgetting_a_conversation_restarts_only_the_one_in_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active: str, expect_restart: bool
) -> None:
    """Forgetting the active personality's conversation starts it over; another one's is just deleted."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", active)
    append_turn(tmp_path, "queen_antennette", "user", "Hello", at=1)
    restarted: list[bool] = []

    result = await _methods(tmp_path, restarted=restarted)["memory.forget_conversation"]({"scope": "queen_antennette"})

    assert recent_turns(tmp_path, "queen_antennette") == []
    assert result["restarted"] is expect_restart
    assert bool(restarted) is expect_restart


@pytest.mark.asyncio
async def test_calls_without_scope_act_on_what_the_personality_knows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Forget looks in the personality's list and the household's, not in another personality's; clear empties both."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    _add(tmp_path, "queen_antennette", "Promised a story")
    household = _add(tmp_path, HOUSEHOLD_SCOPE, "The dog is called Pashmak")
    jazz = _add(tmp_path, "default", "Likes jazz")
    methods = _methods(tmp_path)

    assert (await methods["memory.forget"]({"id": jazz}))["removed"] is None
    assert (await methods["memory.forget"]({"id": household}))["removed"]["text"] == "The dog is called Pashmak"
    await methods["memory.clear"]({})

    assert list_memory_facts(memory_dir(tmp_path, "queen_antennette")) == []
    assert [fact.text for fact in list_memory_facts(memory_dir(tmp_path, "default"))] == ["Likes jazz"]


@pytest.mark.asyncio
async def test_a_hidden_active_personality_can_still_be_managed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A personality hidden from the picker may still be the one talking; its memory page must load."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "secret_agent")
    monkeypatch.setattr(routes_mod, "list_personalities", lambda: ["default"])
    _add(tmp_path, "secret_agent", "Knows the code")
    methods = _methods(tmp_path)

    overview = await methods["memory.overview"]({})
    facts = (await methods["memory.list"]({"scope": "secret_agent"}))["facts"]

    assert "secret_agent" in [entry["name"] for entry in overview["personalities"]]
    assert [fact["text"] for fact in facts] == ["Knows the code"]


@pytest.mark.asyncio
async def test_moving_into_a_full_list_reports_it(tmp_path: Path) -> None:
    """The page says the list is full instead of losing a fact."""
    for index in range(MAX_FACTS):
        _add(tmp_path, HOUSEHOLD_SCOPE, f"Household fact {index}")
    fact_id = _add(tmp_path, "queen_antennette", "One more")

    with pytest.raises(routes_mod.JsonRpcError) as refused:
        await _methods(tmp_path)["memory.move"]({"id": fact_id, "from": "queen_antennette", "to": "household"})

    assert refused.value.reason == "list_full"
