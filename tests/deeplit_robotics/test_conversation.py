"""Each personality's conversation as the sessions save it, replay it and fold it into a summary."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from realtime_fakes import FakeClient, FakeConnection, event, response

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.prompts import get_session_instructions
from reachy_mini_deeplit.deeplit_robotics.conversation import (
    GREETING_METADATA,
    SavedConversation,
    summarize_conversation,
)
from reachy_mini_deeplit.deeplit_robotics.conversation_store import (
    FOLD_AT,
    KEEP_TURNS,
    Turn,
    append_turn,
    count_turns,
    read_summary,
    recent_turns,
)


@pytest.fixture(autouse=True)
def _memory_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})


def _texts(scope: str) -> list[str]:
    return [turn.text for turn in recent_turns(None, scope)]


@pytest.mark.asyncio
async def test_a_session_gets_its_personalitys_last_turns_in_order() -> None:
    """Queen Antennette's last turns go into her new session, as the user's and her own words."""
    append_turn(None, "queen_antennette", "user", "Tell me a story", at=1)
    append_turn(None, "queen_antennette", "assistant", "Once upon a time...", at=2)
    append_turn(None, "default", "user", "Not for the queen", at=3)
    conversation = SavedConversation(None, AsyncMock())
    conn = FakeConnection()

    turns = await conversation.open(conn, "queen_antennette")

    items = [call.kwargs["item"] for call in conn.conversation.item.create.await_args_list]
    assert [(item["role"], item["content"][0]["type"], item["content"][0]["text"]) for item in items] == [
        ("user", "input_text", "Tell me a story"),
        ("assistant", "output_text", "Once upon a time..."),
    ]
    assert [turn.text for turn in turns] == ["Tell me a story", "Once upon a time..."]


@pytest.mark.asyncio
async def test_turns_are_saved_in_spoken_order_and_the_greeting_is_not() -> None:
    """A user transcript that trails the reply is still saved before it; the greeting's reply is left out."""
    conversation = SavedConversation(None, AsyncMock())
    await conversation.open(FakeConnection(), "default")
    conversation.reply_started(response("greeting-1", dict(GREETING_METADATA)))
    await conversation.save_reply("greeting-1", "Hello there!")
    conversation.user_started("item-1")
    await asyncio.sleep(0.01)
    conversation.reply_started(response("reply-1"))
    await conversation.save_reply("reply-1", "Hello, human.")
    await conversation.save_user_turn("item-1", "Hi robot")

    assert _texts("default") == ["Hi robot", "Hello, human."]


@pytest.mark.asyncio
async def test_a_late_transcript_after_a_switch_stays_with_its_own_personality(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switching to Captain Circuit before Queen Antennette's last words arrive must not hand them to him."""
    conversation = SavedConversation(None, AsyncMock())
    await conversation.open(FakeConnection(), "queen_antennette")
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "captain_circuit")

    await conversation.save_reply("reply-1", "Farewell, loyal subject.")

    assert _texts("queen_antennette") == ["Farewell, loyal subject."]
    assert _texts("captain_circuit") == []


@pytest.mark.asyncio
async def test_memory_off_means_nothing_saved_and_nothing_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    """With long-term memory off, conversations are neither kept nor brought back."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", False)
    append_turn(None, "default", "user", "From before", at=1)
    conversation = SavedConversation(None, AsyncMock())
    conn = FakeConnection()

    assert await conversation.open(conn, "default") == []
    await conversation.save_user_turn("item-1", "Secret")

    conn.conversation.item.create.assert_not_awaited()
    assert _texts("default") == ["From before"]


@pytest.mark.asyncio
async def test_older_turns_are_folded_into_the_summary_and_the_live_session_gets_it() -> None:
    """With a summary writer (Azure), older turns become the summary the instructions carry."""
    for index in range(FOLD_AT - 1):
        append_turn(None, "default", "user" if index % 2 == 0 else "assistant", f"turn {index}", at=index)
    folded: list[int] = []

    async def write_summary(previous: str, turns: list[Turn]) -> str:
        folded.append(len(turns))
        assert previous == ""
        return "They counted turns together."

    refresh = AsyncMock(return_value=True)
    conversation = SavedConversation(None, refresh)
    conversation.write_summary = write_summary
    await conversation.open(FakeConnection(), "default")
    await conversation.save_user_turn("item-1", "one more")
    assert conversation._summary_task is not None
    await conversation._summary_task

    assert folded == [FOLD_AT - KEEP_TURNS]
    assert read_summary(None, "default") == "They counted turns together."
    assert count_turns(None, "default") == KEEP_TURNS
    assert "They counted turns together." in get_session_instructions(None)
    refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_forgetting_stops_saving_and_summarizing_before_deleting() -> None:
    """A summary in progress is cancelled and nothing of the forgotten conversation is written back."""
    conversation = SavedConversation(None, AsyncMock())
    await conversation.open(FakeConnection(), "default")
    never = asyncio.get_running_loop().create_future()
    conversation._summary_task = asyncio.ensure_future(never)
    deleted: list[bool] = []

    def delete() -> None:
        assert conversation.scope is None
        deleted.append(True)

    await conversation.forget(delete)
    await conversation.save_user_turn("item-1", "After forgetting")
    await asyncio.sleep(0)

    assert never.cancelled() and deleted == [True]
    assert _texts("default") == []


@pytest.mark.asyncio
async def test_summarize_conversation_asks_for_a_short_text_summary() -> None:
    """The side request is text only, capped, and fails loudly instead of saving nothing."""
    conn = FakeConnection(
        [event("response.output_text.done", text="  They planned a picnic.  "), event("response.done")]
    )
    client: Any = FakeClient(conn)

    summary = await summarize_conversation(
        client, "gpt-realtime-2.1-mini", "", [Turn("user", "Picnic on Saturday?", 1)]
    )

    assert summary == "They planned a picnic."
    assert client.connect_kwargs == {"model": "gpt-realtime-2.1-mini"}
    session = conn.session.update.await_args.kwargs["session"]
    assert (session["output_modalities"], session["max_output_tokens"]) == (["text"], 600)
    assert "User: Picnic on Saturday?" in conn.conversation.item.create.await_args.kwargs["item"]["content"][0]["text"]
    with pytest.raises(RuntimeError):
        await summarize_conversation(
            FakeClient(FakeConnection([event("response.done")])),
            "gpt-realtime-2.1-mini",
            "",
            [Turn("user", "hi", 1)],
        )
