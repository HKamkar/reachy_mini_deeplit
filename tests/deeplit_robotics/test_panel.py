"""The console's conversation panels follow the personality of each session, and clear when it is forgotten."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from realtime_fakes import FakeConnection, deps

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.console import LocalStream
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler


def _console(handler: Any = None) -> LocalStream:
    stream = LocalStream(handler or MagicMock(), SimpleNamespace(media=SimpleNamespace(audio=None)))
    stream._rpc = MagicMock()
    return stream


def test_a_new_personality_starts_the_panels_over() -> None:
    """The first session shows its saved turns; a reconnect does not repeat them; another personality clears them."""
    stream = _console()
    panel = stream._conversation_panel
    stream._conversation_history.append({"method": "conversation.transcript", "params": {"text": "old"}})

    assert panel.session_opened("default") is True
    assert len(stream._conversation_history) == 1  # first session of the run: nothing to clear
    assert panel.session_opened("default") is False  # a reconnect
    assert panel.session_opened("queen_antennette") is True

    assert list(stream._conversation_history) == []
    stream._rpc.broadcast_threadsafe.assert_called_with("conversation.cleared", {"profile": "queen_antennette"})


async def _on_this_loop(coroutine: Any, timeout: float = 10.0) -> Any:
    return await coroutine


@pytest.mark.asyncio
async def test_clearing_the_shown_conversation_forgets_it_and_clears_every_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not cosmetic: the live session starts over and every panel clears; another personality's leaves them alone."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    handler = DeeplitRoboticsHandler(deps())
    stream = _console(handler)
    stream._run_on_stream_loop = _on_this_loop
    await handler.conversation.open(FakeConnection(), "default")
    handler.connection = FakeConnection()
    restarted: list[bool] = []

    async def restart() -> None:
        restarted.append(True)

    monkeypatch.setattr(handler, "_restart_session", restart)
    stream._conversation_history.append({"method": "conversation.transcript", "params": {"text": "hi"}})
    deleted: list[str] = []

    assert await stream._conversation_panel.forget("default", lambda: deleted.append("default")) is True

    assert deleted == ["default"] and restarted == [True]
    assert list(stream._conversation_history) == []
    stream._rpc.broadcast_threadsafe.assert_called_with("conversation.cleared", {"profile": "default"})

    # The Memory page can forget any personality's conversation; the panels show the active one.
    stream._conversation_panel.session_opened("default")
    stream._conversation_history.append({"method": "conversation.transcript", "params": {"text": "hi"}})
    stream._rpc.reset_mock()

    assert await stream._conversation_panel.forget("noir_detective", lambda: None) is False

    assert len(stream._conversation_history) == 1
    stream._rpc.broadcast_threadsafe.assert_not_called()
