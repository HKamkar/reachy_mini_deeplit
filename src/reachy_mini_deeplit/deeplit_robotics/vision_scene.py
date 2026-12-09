"""What the robot sees, for the model: Live vision's scene line as one system note in the conversation.

A personality sees when Live vision runs (the Vision page) and "live_vision" is ticked in its Tools: a passive
ability, left out of the tools the model can call.

When the user starts speaking and the scene has changed, the previous note is deleted and the new one added, so the
conversation holds one note, the latest, before the user's words. No reply is asked for, and the note is never saved
with the conversation (only user and assistant turns are). The same items work on every backend.

When the model turns the head (move_head, deeplit_robotics/look.py), a ``Look`` asks the thread for fresh frames at
the new pose, so the tool's result says what the camera sees there.
"""

import time
import logging
import threading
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


# A look: still yolo frames needed at the pose, the wait for the head to settle once there (frames lag the pose),
# how long the frames may take once there, and how long the turn itself may take (moves queued ahead of it).
LOOK_FRAMES = 2
LOOK_SETTLE_S = 0.5
LOOK_DEADLINE_S = 5.0
LOOK_REACH_S = 10.0


class Look:
    """One turn to look: the hold move marks the pose, Live vision's thread counts still frames grabbed after it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Wait for the head to reach the pose."""
        self._clock = clock
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._at_pose: float | None = None
        self.asked = clock()
        self.frames = 0
        self.line: str | None = None
        self.complete = False
        self.superseded = False

    def at_pose(self) -> None:
        """Mark that the head holds the pose from now (the hold move's first tick)."""
        with self._lock:
            if self._at_pose is None:
                self._at_pose = self._clock()

    def timing(self) -> dict[str, float | int | None]:
        """For the debug log: seconds from the ask to the pose, and the still frames counted."""
        with self._lock:
            reached = None if self._at_pose is None else round(self._at_pose - self.asked, 2)
        return {"pose_after_s": reached, "frames": self.frames}

    def due(self, now: float) -> bool:
        """Return whether a frame grabbed now counts: the head has held the pose long enough to settle."""
        with self._lock:
            return not self._done.is_set() and self._at_pose is not None and now >= self._at_pose + LOOK_SETTLE_S

    def seen(self, grabbed_at: float, line: str) -> bool:
        """Count one still yolo frame grabbed at ``grabbed_at``; return whether the look is done."""
        if not self.due(grabbed_at):
            return False
        self.frames += 1
        if self.frames >= LOOK_FRAMES:
            self.finish(line, complete=True)
        return self._done.is_set()

    def finish(self, line: str | None, complete: bool = False, superseded: bool = False) -> None:
        """End the look: with what the camera saw, or not (Live vision stopped, another look took over)."""
        with self._lock:
            if self._done.is_set():
                return
            self.line, self.complete, self.superseded = line, complete, superseded
            self._done.set()

    def wait(self) -> bool:
        """Block until the look ends or its time runs out (a thread, not the event loop); return whether it ended."""
        reach_by = self._clock() + LOOK_REACH_S
        while not self._done.is_set():
            with self._lock:
                limit = self._at_pose + LOOK_SETTLE_S + LOOK_DEADLINE_S if self._at_pose is not None else reach_by
            left = limit - self._clock()
            if left <= 0:
                return False
            self._done.wait(min(left, 0.1))
        return True


_scene_source: Callable[[], str | None] | None = None
_look_source: Callable[[], Look | None] | None = None
_looks_to_voice = 0


def set_scene_source(
    source: Callable[[], str | None] | None, look_source: Callable[[], Look | None] | None = None
) -> None:
    """Let Live vision's thread give the conversation its scene line and its looks (None when Live vision stops)."""
    global _scene_source, _look_source
    _scene_source, _look_source = source, look_source


def request_look() -> Look | None:
    """Ask Live vision for a look at the head's next pose; None when it does not run."""
    return _look_source() if _look_source is not None else None


def look_reported() -> None:
    """Note that a move_head result carries a look, so it gets a spoken reply."""
    global _looks_to_voice
    _looks_to_voice += 1


def take_look_follow_up() -> bool:
    """Return whether a look was reported and not yet voiced, and count it voiced."""
    global _looks_to_voice
    if _looks_to_voice <= 0:
        return False
    _looks_to_voice -= 1
    return True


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
            _log_note(line)
        except Exception as exc:  # the conversation goes on without the scene
            logger.warning("Could not update the scene note: %s", exc)


def _system_note(item_id: str, text: str) -> RealtimeConversationItemSystemMessageParam:
    return {"type": "message", "role": "system", "id": item_id, "content": [{"type": "input_text", "text": text}]}


def _log_note(line: str | None) -> None:
    from reachy_mini_deeplit.deeplit_robotics.vision_log import log_event  # it imports this module

    log_event("scene_note", text=line)
