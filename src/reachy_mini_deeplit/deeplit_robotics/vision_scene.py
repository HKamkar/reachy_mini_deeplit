"""What the robot sees, for the model: Live vision's scene line as one system note in the conversation.

A personality sees when Live vision runs (the Vision page) and "live_vision" is ticked in its Tools: a passive
ability, left out of the tools the model can call.

When the user starts speaking and the scene has changed, the previous note is deleted and the new one added, so the
conversation holds one note, the latest, before the user's words. No reply is asked for, and the note is never saved
with the conversation (only user and assistant turns are). The same items work on every backend.
"""

import logging
from typing import TYPE_CHECKING
from collections.abc import Callable

from openai.types.realtime import RealtimeServerEvent, RealtimeConversationItemSystemMessageParam

from reachy_mini_deeplit.tools.core_tools import ToolSpec, get_tools


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection


logger = logging.getLogger(__name__)

# Event ids of the scene notes, so a server that refuses one is not shown as an error.
SCENE_NOTE_EVENT_PREFIX = "deeplit_vision_"
SCENE_NOTE_PREFIX = "What your camera sees now (live vision; it can be wrong): "
# The Tools section's entry for Live vision (tools/live_vision.py).
LIVE_VISION_TOOL = "live_vision"


_scene_source: Callable[[], str | None] | None = None


def set_scene_source(source: Callable[[], str | None] | None) -> None:
    """Let Live vision's thread give the conversation its scene line (None when Live vision stops)."""
    global _scene_source
    _scene_source = source


def seeing() -> bool:
    """Return whether Live vision runs, so the prompt says the robot can see."""
    return _scene_source is not None


def personality_sees() -> bool:
    """Return whether the active personality sees: Live vision runs and it is ticked in the personality's Tools."""
    return seeing() and LIVE_VISION_TOOL in get_tools()


def callable_tools(tool_specs: list[ToolSpec]) -> list[ToolSpec]:
    """Leave Live vision, a passive ability, out of the tools the model can call."""
    return [spec for spec in tool_specs if spec["name"] != LIVE_VISION_TOOL]


def current_scene() -> str | None:
    """Return what Live vision sees now, for the conversation; None when it is off or has seen nothing lately."""
    return _scene_source() if _scene_source is not None else None


class SceneNotes:
    """Keeps one up-to-date scene note in the live session."""

    def __init__(
        self, connection: Callable[[], "AsyncRealtimeConnection | None"], scene: Callable[[], str | None]
    ) -> None:
        """Read the session's connection and Live vision's scene line through these."""
        self._connection = connection
        self._scene = scene
        self._count = 0
        self._item_id: str | None = None
        self._sent: str | None = None
        self._notes_ok = True

    def start_session(self) -> None:
        """Forget the note of an earlier session: a new session starts without one."""
        self._item_id = None
        self._sent = None
        self._notes_ok = True

    def on_event(self, event: RealtimeServerEvent) -> bool:
        """Return True for a refused scene note, which is no error to show; stop sending them then."""
        if event.type == "error" and (event.error.event_id or "").startswith(SCENE_NOTE_EVENT_PREFIX):
            if self._notes_ok:
                logger.info("The realtime server refused a scene note (%s); not sending more", event.error.message)
            self._notes_ok = False
            return True
        return False

    async def update(self) -> None:
        """Put the latest scene before the user's words, if it changed; take the note away when vision stops."""
        line = self._scene()
        connection = self._connection()
        if connection is None or not self._notes_ok or line == self._sent:
            return
        self._count += 1
        try:
            if self._item_id is not None:
                await connection.conversation.item.delete(
                    item_id=self._item_id, event_id=f"{SCENE_NOTE_EVENT_PREFIX}delete_{self._count}"
                )
                self._item_id = None
            if line is not None:
                item_id = f"vision_{self._count}"
                await connection.conversation.item.create(
                    item=_system_note(item_id, SCENE_NOTE_PREFIX + line),
                    event_id=f"{SCENE_NOTE_EVENT_PREFIX}{self._count}",
                )
                self._item_id = item_id
            self._sent = line
        except Exception as exc:  # the conversation goes on without the scene
            logger.warning("Could not update the scene note: %s", exc)


def _system_note(item_id: str, text: str) -> RealtimeConversationItemSystemMessageParam:
    return {"type": "message", "role": "system", "id": item_id, "content": [{"type": "input_text", "text": text}]}
