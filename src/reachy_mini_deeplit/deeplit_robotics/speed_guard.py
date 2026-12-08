"""A speed guard on the targets Pollen's movement loop sends to the motors, 100 times a second.

Some recorded emotions and dances command speeds no motor can follow, so the robot jumps (measured 2026-12-08 at
100 Hz, as the loop samples them): the dance grid_snap turns the head at 4,000 deg/s, jackson_square 2,169, yeah_nod
1,500, chicken_peck shifts it at 2,000 mm/s, the emotion dying1 760 deg/s; the median of the 107 moves is 119 deg/s.
None leaves the angle limits; the speed made them sudden and dangerous (owner, 2026-12-08). Every move goes through
one call, ``set_target``: here each target may move from the last one only so far. Gentle moves are unchanged; the
violent ones become fast but smooth. Readings and every other call pass straight to the robot.
"""

import math
import time
import logging
import threading
from typing import Any
from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray


logger = logging.getLogger(__name__)

HEAD_TURN_DEG_S = 180.0
HEAD_SHIFT_MM_S = 300.0
BODY_TURN_DEG_S = 120.0
ANTENNA_DEG_S = 600.0
# The loop's period; the first target gets one tick's worth of motion.
TICK_S = 0.01
# After a pause of the loop the robot still eases on: a tick never allows more than this much time's worth of motion.
# A loop slower than 50 Hz (a busy board) moves a little slower rather than in bigger steps.
MAX_TICK_S = 0.02


def _turn_toward(current: NDArray[np.float64], target: NDArray[np.float64], max_rad: float) -> NDArray[np.float64]:
    """Turn ``current`` toward ``target`` by at most ``max_rad`` (to the target itself if it is closer)."""
    relative = current.T @ target
    angle = math.acos(max(-1.0, min(1.0, (np.trace(relative) - 1.0) / 2.0)))
    if angle <= max_rad or angle < 1e-9:
        return target
    axis = np.array(
        [relative[2, 1] - relative[1, 2], relative[0, 2] - relative[2, 0], relative[1, 0] - relative[0, 1]]
    )
    norm = np.linalg.norm(axis)
    if norm < 1e-9:  # a half turn: no stable axis, take the target's own as the robot never turns its head that far
        return target
    x, y, z = axis / norm
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    step = np.eye(3) + math.sin(max_rad) * k + (1.0 - math.cos(max_rad)) * (k @ k)
    turned: NDArray[np.float64] = current @ step
    return turned


def _step(current: float, target: float, max_step: float) -> float:
    return current + max(-max_step, min(max_step, target - current))


class SpeedGuard:
    """The robot as Pollen's movement loop sees it, with ``set_target`` limited to safe speeds."""

    def __init__(self, robot: Any, *, now: Callable[[], float] = time.monotonic) -> None:
        """Guard ``robot``: the first target starts from where the robot is."""
        self._robot = robot
        self._now = now
        self._lock = threading.Lock()
        self._head: NDArray[np.float64] | None = None
        self._antennas: NDArray[np.float64] | None = None
        self._body_yaw: float | None = None
        self._at: float | None = None
        self._limited_ticks = 0

    def _start_from_robot(self) -> None:
        try:
            self._head = np.asarray(self._robot.get_current_head_pose(), dtype=np.float64).copy()
            body_yaw, antennas = self._robot.get_current_joint_positions()
            self._antennas = np.asarray(antennas, dtype=np.float64).copy()
            self._body_yaw = float(np.asarray(body_yaw).reshape(-1)[0])
        except Exception:
            logger.debug("Could not read the robot's pose; the guard starts from the first target", exc_info=True)

    def set_target(self, head: Any = None, antennas: Any = None, body_yaw: Any = None, **kwargs: Any) -> Any:
        """Send the target, moved from the last one no faster than the limits."""
        with self._lock:
            now = self._now()
            if self._at is None:
                self._start_from_robot()
            dt = min(MAX_TICK_S, max(0.0, now - self._at)) if self._at is not None else TICK_S
            self._at = now
            limited = False

            if head is not None:
                target = np.asarray(head, dtype=np.float64)
                if self._head is None:
                    self._head = target.copy()
                pose = target.copy()
                pose[:3, :3] = _turn_toward(self._head[:3, :3], target[:3, :3], math.radians(HEAD_TURN_DEG_S) * dt)
                shift = target[:3, 3] - self._head[:3, 3]
                max_shift = HEAD_SHIFT_MM_S / 1000.0 * dt
                length = float(np.linalg.norm(shift))
                if length > max_shift:
                    pose[:3, 3] = self._head[:3, 3] + shift * (max_shift / length)
                limited |= not np.allclose(pose, target)
                self._head = pose
                head = pose.astype(np.asarray(head).dtype)

            if antennas is not None:
                target_antennas = np.asarray(antennas, dtype=np.float64).reshape(-1)
                if self._antennas is None or self._antennas.shape != target_antennas.shape:
                    self._antennas = target_antennas.copy()
                max_step = math.radians(ANTENNA_DEG_S) * dt
                stepped = np.array([_step(c, t, max_step) for c, t in zip(self._antennas, target_antennas)])
                limited |= not np.allclose(stepped, target_antennas)
                self._antennas = stepped
                antennas = tuple(float(a) for a in stepped) if isinstance(antennas, tuple) else stepped

            if body_yaw is not None:
                if self._body_yaw is None:
                    self._body_yaw = float(body_yaw)
                stepped_yaw = _step(self._body_yaw, float(body_yaw), math.radians(BODY_TURN_DEG_S) * dt)
                limited |= not math.isclose(stepped_yaw, float(body_yaw), abs_tol=1e-9)
                self._body_yaw = stepped_yaw
                body_yaw = stepped_yaw

            if limited:
                self._limited_ticks += 1
                if self._limited_ticks % 100 == 1:
                    logger.info("Speed guard slowed a move (%d ticks so far)", self._limited_ticks)
        return self._robot.set_target(head=head, antennas=antennas, body_yaw=body_yaw, **kwargs)

    def __getattr__(self, name: str) -> Any:
        """Pass every reading and other call to the robot."""
        return getattr(self._robot, name)


def speed_guarded(robot: Any) -> SpeedGuard:
    """Return ``robot`` with its targets limited to safe speeds, for Pollen's movement loop."""
    return SpeedGuard(robot)
