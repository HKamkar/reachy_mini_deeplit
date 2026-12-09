"""A real look: with Live vision, move_head holds the new pose and its result says what the camera sees there.

Pollen's move_head turns the head in one second, and breathing brings it back as soon as the move ends: the camera
never had a still frame at the new pose, and the model spoke of the room as it was before the turn (robot's log,
2026-12-09). Here the same tool (Pollen's code does the turn) adds a hold, waits for two still frames there and
returns them; the conversation then asks for a spoken reply (handlers.py). Without Live vision for the personality,
or while head tracking owns the head, it is Pollen's move_head unchanged.
"""

import asyncio
import logging
from typing import Any
from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from reachy_mini.utils import create_head_pose
from reachy_mini.motion.move import Move
from reachy_mini_deeplit.tools.move_head import MoveHead as PollenMoveHead
from reachy_mini_deeplit.tools.core_tools import ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.vision_log import log_event
from reachy_mini_deeplit.deeplit_robotics.vision_scene import (
    Look,
    request_look,
    current_scene,
    look_reported,
    personality_sees,
)


logger = logging.getLogger(__name__)

# How long the head stays at the pose: the look (about 2 s there) and the start of the reply about it.
LOOK_HOLD_S = 6.0


class HoldMove(Move):  # type: ignore[misc]
    """Hold a head pose (Pollen's move_head target) so breathing does not bring the head back; marks its start."""

    def __init__(
        self,
        head: NDArray[np.float64],
        on_start: Callable[[], None],
        duration: float = LOOK_HOLD_S,
    ) -> None:
        """Hold ``head`` with Pollen's move_head antennas (0, 0) and body yaw (0)."""
        self._head = head
        self._on_start = on_start
        self._duration = duration
        self._started = False
        self._released = False

    @property
    def duration(self) -> float:
        """The hold, or nothing once released (MovementManager reads it every tick)."""
        return 0.0 if self._released else self._duration

    def release(self) -> None:
        """End the hold at the next tick (a later look took over)."""
        self._released = True

    def evaluate(self, t: float) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
        """Return the held pose; the first call marks that the head is there."""
        if not self._started and not self._released:
            self._started = True
            self._on_start()
        return self._head.copy(), np.zeros(2, dtype=np.float64), 0.0


_holding: HoldMove | None = None


class MoveHead(PollenMoveHead):
    """Pollen's move_head; with Live vision, it holds the pose and reports what the camera sees there."""

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> dict[str, Any]:
        """Turn (Pollen's move), then hold and look when the personality sees."""
        global _holding
        direction = kwargs.get("direction")
        manager = deps.movement_manager
        # Head tracking owns the head (MovementManager keeps the switch; test_glance.py guards the name).
        if not personality_sees() or manager is None or manager._head_tracking or direction not in self.DELTAS:
            return await super().__call__(deps, **kwargs)
        look = request_look()
        if look is None:
            return await super().__call__(deps, **kwargs)
        result = await super().__call__(deps, **kwargs)
        if "error" in result:
            look.finish(None)
            return result
        hold = HoldMove(create_head_pose(*self.DELTAS[direction], degrees=True), look.at_pose)
        if _holding is not None:
            _holding.release()  # the latest look wins
        _holding = hold
        manager.queue_move(hold)
        ended = await asyncio.to_thread(look.wait)
        result = {**result, **_seen(look, ended)}
        outcome = (
            "superseded" if look.superseded else "timed_out" if not ended else "done" if look.complete else "stopped"
        )
        log_event("look", direction=direction, outcome=outcome, **look.timing())
        if not look.superseded:
            look_reported()
        logger.info("Looked %s: %s", direction, result.get("camera_sees") or result.get("note"))
        return result


def _seen(look: Look, ended: bool) -> dict[str, Any]:
    if look.superseded:
        return {"note": "turned elsewhere before this look was done"}
    if ended and look.complete:
        return {"camera_sees": look.line}
    line = current_scene()
    if line is None:
        return {"note": "could not look: live vision has no picture right now"}
    return {"camera_sees": line, "note": "may be incomplete: the camera had no still view there in time"}
