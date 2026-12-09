"""Events for Live vision's debug log: what happened around the frames, for tuning on real days.

Speech turns (who spoke and when, no words), tool calls by name (with arguments only for moves), the scene note as
sent, looks and glances. Kept in memory only while Live vision runs, like the frames' log (bounded, never saved),
and downloaded with the frames from the Vision page (owner, 2026-12-09: no spoken words; the scene note's text kept).
"""

import datetime
import threading
from typing import Any
from collections import deque

from reachy_mini_deeplit.deeplit_robotics.vision_scene import seeing


# About the frames' 30 minutes of a busy conversation.
EVENTS_KEPT = 3000
# Tools whose arguments say how the robot moved (never a user's words); other tools are logged by name only.
MOVE_TOOLS = frozenset({"move_head", "dance", "play_emotion", "signature_move", "head_tracking", "sweep_look"})

_lock = threading.Lock()
_events: deque[dict[str, Any]] = deque(maxlen=EVENTS_KEPT)


def log_event(event: str, **fields: Any) -> None:
    """Keep one event, stamped now, while Live vision runs."""
    if seeing():
        with _lock:
            _events.append({"at": _now(), "event": event, **fields})


def log_tool_call(name: str, arguments: dict[str, Any]) -> None:
    """Keep a tool call: its name, and its arguments only for moves."""
    log_event("tool", name=name, **({"arguments": arguments} if name in MOVE_TOOLS else {}))


def events() -> list[dict[str, Any]]:
    """Return the events kept, oldest first."""
    with _lock:
        return list(_events)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
