"""Eyes: the robot glances at a person Live vision has just seen arrive, then looks back.

One short move through Pollen's MovementManager.play_gesture, which plays it only while nothing but breathing runs: a
dance, an emotion or a move the model asked for is never interrupted. No glance while head tracking owns the head,
for someone already nearly in front, or within a while of the last one. Targets stay inside the robot's limits.
"""

import math
import time
import logging
from typing import Any
from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from reachy_mini import ReachyMini
from reachy_mini.motion.move import Move
from reachy_mini.vision.look_at import look_at_world_pose
from reachy_mini.utils.interpolation import linear_pose_interpolation
from reachy_mini_deeplit.moves import MovementManager
from reachy_mini_deeplit.deeplit_robotics.vision_log import log_event


logger = logging.getLogger(__name__)

TURN_S = 0.6
HOLD_S = 0.4
BACK_S = 0.7
# Someone already this close to where the head points gets no glance.
MIN_TURN_DEG = 10.0
# Inside the robot's limits (head yaw minus body yaw at most 65°, pitch ±40°), with a margin.
MAX_YAW_FROM_BODY_DEG = 60.0
MAX_PITCH_DEG = 25.0
COOLDOWN_S = 20.0
# The point looked at, along the person's direction: the head turns the same at any distance past a metre.
LOOK_DISTANCE_M = 1.5


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


class GlanceMove(Move):  # type: ignore[misc]
    """Turn the head to a target, hold, and come back; the body and antennas stay where they are."""

    def __init__(
        self,
        start_head: NDArray[np.float64],
        target_head: NDArray[np.float64],
        antennas: tuple[float, float],
        body_yaw: float,
    ) -> None:
        """Glance from ``start_head`` to ``target_head`` (4x4 poses) and back."""
        self._start = start_head
        self._target = target_head
        self._antennas = np.array(antennas, dtype=np.float64)
        self._body_yaw = body_yaw

    @property
    def duration(self) -> float:
        """Out, hold and back."""
        return TURN_S + HOLD_S + BACK_S

    def evaluate(self, t: float) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
        """Return the head pose, antennas and body yaw at ``t`` seconds."""
        if t < TURN_S:
            share = _ease(t / TURN_S)
        elif t < TURN_S + HOLD_S:
            share = 1.0
        else:
            share = 1.0 - _ease((t - TURN_S - HOLD_S) / BACK_S)
        head = linear_pose_interpolation(self._start, self._target, share)
        return head, self._antennas.copy(), self._body_yaw


def target_direction(look_yaw: float, look_pitch: float, body_yaw: float) -> tuple[float, float]:
    """Return the head's world yaw and pitch for a glance, inside the robot's limits (degrees)."""
    from_body = (look_yaw - body_yaw + 180.0) % 360.0 - 180.0
    from_body = max(-MAX_YAW_FROM_BODY_DEG, min(MAX_YAW_FROM_BODY_DEG, from_body))
    pitch = max(-MAX_PITCH_DEG, min(MAX_PITCH_DEG, look_pitch))
    return body_yaw + from_body, pitch


def head_yaw(pose: NDArray[np.float64]) -> float:
    """Return where a head pose points, as a world yaw in degrees."""
    return math.degrees(math.atan2(pose[1, 0], pose[0, 0]))


class Glancer:
    """Turns Live vision's "a person appeared" into a glance, when the robot is free to make one."""

    def __init__(
        self,
        robot: ReachyMini,
        movement_manager: MovementManager | None,
        *,
        allowed: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Glance with this robot's movement manager, when ``allowed`` says so."""
        self._robot = robot
        self._movement_manager = movement_manager
        self._allowed = allowed
        self._clock = clock
        self._last_glance: float | None = None
        self._last_direction: tuple[float, float] = (0.0, 0.0)  # yaw from the body (plus is left), pitch
        self._glances = 0

    def last(self) -> dict[str, float] | None:
        """Return the latest glance for the map: its number, how long ago, and its direction from the body."""
        if self._last_glance is None:
            return None
        yaw, pitch = self._last_direction
        return {
            "number": self._glances,
            "seconds_ago": round(self._clock() - self._last_glance, 1),
            "yaw": round(yaw, 1),
            "pitch": round(pitch, 1),
        }

    def on_update(self, update: Any) -> None:
        """Glance at the first person in this update's events who just appeared."""
        person = next(
            (event for event in update.events if event["kind"] == "appeared" and event["label"] == "person"), None
        )
        if person is not None:
            self.glance(float(person["look_yaw"]), float(person["look_pitch"]))

    def glance(self, look_yaw: float, look_pitch: float) -> bool:
        """Glance toward a world direction (degrees); return whether a glance was asked for."""
        manager = self._movement_manager
        now = self._clock()
        if manager is None or not self._allowed():
            return _skipped("off")
        if self._last_glance is not None and now - self._last_glance < COOLDOWN_S:
            return _skipped("cooldown")
        # The daemon's head tracking owns the head; MovementManager keeps the switch (test_glance.py guards it).
        if manager._head_tracking:
            return _skipped("head_tracking")
        head_joints, antennas = self._robot.get_current_joint_positions()
        body_yaw = math.degrees(head_joints[0])
        start = np.asarray(self._robot.get_current_head_pose(), dtype=np.float64)
        yaw, pitch = target_direction(look_yaw, look_pitch, body_yaw)
        if abs((yaw - head_yaw(start) + 180.0) % 360.0 - 180.0) < MIN_TURN_DEG:
            return _skipped("already_facing")
        a, b = math.radians(yaw), math.radians(pitch)
        target = look_at_world_pose(
            LOOK_DISTANCE_M * math.cos(b) * math.cos(a),
            LOOK_DISTANCE_M * math.cos(b) * math.sin(a),
            LOOK_DISTANCE_M * math.sin(b),
        )
        manager.play_gesture(GlanceMove(start, target, (antennas[0], antennas[1]), math.radians(body_yaw)))
        self._last_glance = now
        self._glances += 1
        self._last_direction = (-((body_yaw - yaw + 180.0) % 360.0 - 180.0), pitch)
        logger.info("Glancing at a person who appeared (yaw %.0f°, pitch %.0f°)", yaw, pitch)
        log_event("glance", outcome="asked", yaw=round(yaw, 1), pitch=round(pitch, 1))
        return True


def _skipped(reason: str) -> bool:
    """Log a glance not made, and why (for the debug log)."""
    log_event("glance", outcome="skipped", reason=reason)
    return False
