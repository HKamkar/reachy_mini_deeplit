"""The console's conversation panels follow the personality: they start over when a session opens for another one.

The console keeps this run's transcripts and replays them to a page opened mid-conversation; every open page shows
them live. A session that opens for another personality clears both and shows that personality's saved turns; a
reconnect of the same personality shows nothing again. Forgetting the shown conversation clears them too.
"""

from typing import TYPE_CHECKING
from collections.abc import Callable

from reachy_mini_deeplit.conversation_handler import ConversationHandler
from reachy_mini_deeplit.deeplit_robotics.memory import active_memory_scope
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler


if TYPE_CHECKING:
    from reachy_mini_deeplit.console import LocalStream


class ConversationPanel:
    """The console's conversation history and open pages, and whose conversation they show."""

    def __init__(self, console: "LocalStream") -> None:
        """Follow ``console``'s history and pages."""
        self._console = console
        self._personality: str | None = None

    def attach(self, handler: ConversationHandler) -> None:
        """Let a newly installed handler tell the panels about its sessions."""
        if isinstance(handler, DeeplitRoboticsHandler):
            handler.panel = self

    def session_opened(self, personality: str) -> bool:
        """Start the panels over for another personality; return whether they need its saved turns."""
        if personality == self._personality:
            return False
        if self._personality is not None:
            self._clear(personality)
        self._personality = personality
        return True

    async def forget(self, scope: str, delete: Callable[[], None]) -> bool:
        """Forget ``scope``'s conversation in the live session (memory.forget_conversation); return whether it was."""
        handler = self._console.handler
        restarted = False
        if isinstance(handler, DeeplitRoboticsHandler):
            restarted = await self._console._run_on_stream_loop(handler.forget_live_conversation(scope, delete))
        if scope == self._personality or (self._personality is None and scope == active_memory_scope()):
            self._clear(scope)
        return restarted

    def _clear(self, personality: str) -> None:
        self._console._conversation_history.clear()
        if self._console._rpc is not None:
            self._console._rpc.broadcast_threadsafe("conversation.cleared", {"profile": personality})
