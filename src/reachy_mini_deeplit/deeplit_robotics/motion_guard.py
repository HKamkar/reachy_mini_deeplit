"""The motion guard: every pose Pollen's movement loop sends goes through the guardrails before it reaches the motors.

Why (MOTION.md has the review): on a Wireless robot the daemon passes targets to the motors unsmoothed, checks no
collision, clamps only yaw, and blends in face tracking and a speech sway of its own after the app's pose; Pollen's
recorded moves reach 4,000 deg/s and poses past the motors' range; the head hit the body (owner, 2026-12-08).

Per target, in order:
1. speech sway (the SDK's SwayRollRT, fed with the audio the app plays; the daemon's own sway is switched off);
2. face tracking (the face the daemon reports, turned into a look-at pose here; its weight ramps, never steps);
3. guardrails: head pitch and roll, body yaw, head yaw relative to the body, head shift;
4. motors: the SDK's inverse kinematics; each head motor stays inside its range with a margin, or the pose is pulled
   back toward the last safe one (never refused, so the head never freezes and steps);
5. speed and acceleration per channel, from where the head is (the guard starts again from the measured pose when
   the head has been moved by something else).
Readings and every other call pass straight to the robot.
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

Pose = NDArray[np.float64]

# Guardrails (AGENTS.md: pitch and roll 40 deg, body yaw 160 deg, head yaw minus body yaw 65 deg), with margins.
PITCH_ROLL_MAX_DEG = 38.0
BODY_YAW_MAX_DEG = 155.0
YAW_DELTA_MAX_DEG = 60.0
SHIFT_XY_MAX_MM = 20.0
SHIFT_Z_MIN_MM = -25.0
SHIFT_Z_MAX_MM = 20.0
# The six head motors' ranges in the kinematics' own angles: the SDK's robot model (descriptions/reachy_mini/mjcf,
# stewart_1-6), the same as the motors' limits in assets/config/hardware_config.yaml.
MOTOR_RANGES_DEG = ((-48.0, 80.0), (-80.0, 70.0), (-48.0, 80.0), (-80.0, 48.0), (-70.0, 80.0), (-80.0, 48.0))
# Pollen's recorded nods run 1.5-3 deg from a motor's end (recorded on real robots): a wider margin flattens them.
MOTOR_MARGIN_DEG = 1.0
BACK_OFF_STEPS = 8

# Speed (per second) and acceleration (per second squared) per channel.
HEAD_TURN_DEG_S, HEAD_TURN_DEG_S2 = 180.0, 1200.0
HEAD_SHIFT_MM_S, HEAD_SHIFT_MM_S2 = 300.0, 3000.0
BODY_TURN_DEG_S, BODY_TURN_DEG_S2 = 120.0, 600.0
ANTENNA_DEG_S, ANTENNA_DEG_S2 = 600.0, 8000.0
TICK_S = 0.01
MAX_TICK_S = 0.02
# The head moved this far from the last command by something else (a goto, sleep): start again from where it is.
REANCHOR_DEG = 20.0
REANCHOR_MM = 20.0
REANCHOR_GAP_S = 0.25

# Face tracking through the guard.
DETECTOR_WEIGHT = 0.02  # keeps the daemon's face detector running while its own aim stays negligible
TRACKING_RAMP_S = 0.5
FACE_LOST_S = 2.0
# Speech sway: silence for this long eases it to rest.
SWAY_SILENCE_S = 0.3
SWAY_RATE = 16_000


# ---- rotations


def _rot_xyz(roll: float, pitch: float, yaw: float) -> NDArray[np.float64]:
    """Rotation of extrinsic x, y, z angles (radians), as the SDK's create_head_pose builds it."""
    cr, sr, cp, sp, cy, sy = (
        math.cos(roll),
        math.sin(roll),
        math.cos(pitch),
        math.sin(pitch),
        math.cos(yaw),
        math.sin(yaw),
    )
    return np.array(
        [
            [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
            [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
            [-sp, cp * sr, cp * cr],
        ]
    )


def _euler_xyz(rotation: NDArray[np.float64]) -> tuple[float, float, float]:
    """Roll, pitch, yaw (radians) of a rotation, the inverse of ``_rot_xyz``."""
    pitch = math.asin(max(-1.0, min(1.0, -rotation[2, 0])))
    return math.atan2(rotation[2, 1], rotation[2, 2]), pitch, math.atan2(rotation[1, 0], rotation[0, 0])


def _log(rotation: NDArray[np.float64]) -> NDArray[np.float64]:
    """Rotation vector (axis times angle) of a rotation."""
    angle = math.acos(max(-1.0, min(1.0, (np.trace(rotation) - 1.0) / 2.0)))
    if angle < 1e-9:
        return np.zeros(3)
    axis = np.array(
        [rotation[2, 1] - rotation[1, 2], rotation[0, 2] - rotation[2, 0], rotation[1, 0] - rotation[0, 1]]
    )
    norm = np.linalg.norm(axis)
    if norm < 1e-9:  # a half turn; the head never turns that far in one step
        return np.zeros(3)
    return np.asarray(axis / norm * angle, dtype=np.float64)


def _exp(vector: NDArray[np.float64]) -> NDArray[np.float64]:
    """Rotation of a rotation vector."""
    angle = float(np.linalg.norm(vector))
    if angle < 1e-12:
        return np.eye(3)
    x, y, z = vector / angle
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    rotation: NDArray[np.float64] = np.eye(3) + math.sin(angle) * k + (1.0 - math.cos(angle)) * (k @ k)
    return rotation


def _turn_deg(a: Pose, b: Pose) -> float:
    return math.degrees(float(np.linalg.norm(_log(a[:3, :3].T @ b[:3, :3]))))


def _interpolate(a: Pose, b: Pose, t: float) -> Pose:
    pose = np.eye(4)
    pose[:3, :3] = a[:3, :3] @ _exp(_log(a[:3, :3].T @ b[:3, :3]) * t)
    pose[:3, 3] = a[:3, 3] + (b[:3, 3] - a[:3, 3]) * t
    return pose


def _approach(
    delta: NDArray[np.float64], velocity: NDArray[np.float64], vmax: float, amax: float, dt: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """One tick toward ``delta`` away: speed at most ``vmax``, changing by at most ``amax`` a second, braking in time."""
    distance = float(np.linalg.norm(delta))
    # The fastest speed from which the remaining distance can still be stopped in whole ticks.
    braking = amax * dt * (math.sqrt(0.25 + 2 * distance / (amax * dt * dt)) - 0.5) if dt > 0 else vmax
    wanted = np.zeros_like(delta) if distance < 1e-12 else delta / distance * min(vmax, braking)
    change = wanted - velocity
    change_norm = float(np.linalg.norm(change))
    if change_norm > amax * dt:
        change *= amax * dt / change_norm
    velocity = velocity + change
    step = velocity * dt
    if distance < 1e-12 or float(np.dot(step, delta)) >= distance * distance:
        return delta.copy(), (delta / dt if dt > 0 else np.zeros_like(delta)) if distance > 1e-12 else np.zeros_like(
            delta
        )
    return step, velocity


# ---- the guard


class MotionGuard:
    """The robot as Pollen's movement loop sees it, with every target kept inside the guardrails."""

    def __init__(
        self,
        robot: Any,
        *,
        now: Callable[[], float] = time.monotonic,
        kinematics: Any = None,
        look_at: Callable[[float, float, Pose], Pose | None] | None = None,
    ) -> None:
        """Guard ``robot``; ``kinematics`` and ``look_at`` are the SDK's unless given (tests)."""
        self._robot = robot
        self._now = now
        self._kinematics = kinematics
        self._look_at = look_at
        self._lock = threading.Lock()
        # What was last sent, and how fast each channel was moving.
        self._head: Pose | None = None
        self._antennas: NDArray[np.float64] | None = None
        self._body_yaw: float | None = None
        self._velocity = {"turn": np.zeros(3), "shift": np.zeros(3), "body": np.zeros(1), "antennas": np.zeros(2)}
        self._at: float | None = None
        self._safe: tuple[Pose, float] | None = None
        self._backed_off = 0
        # Face tracking.
        self._tracking = False
        self._tracking_requested = 0.0
        self._tracking_weight = 0.0
        self._face_pose: Pose | None = None
        self._face_seen_at: float | None = None
        self._face_ts: float | None = None
        # Speech sway.
        self._sway_rt: Any = None
        self._sway: tuple[float, ...] = (0.0,) * 6
        self._sway_at: float | None = None
        self._sway_rate: int | None = None

    # ---- the one call every move goes through

    def set_target(self, head: Any = None, antennas: Any = None, body_yaw: Any = None, **kwargs: Any) -> Any:
        """Send the target, after the sway, tracking, guardrails, motor check and speed limits."""
        with self._lock:
            now = self._now()
            dt = TICK_S if self._at is None else min(MAX_TICK_S, max(0.0, now - self._at))
            gap = self._at is not None and now - self._at > REANCHOR_GAP_S
            self._at = now
            self._start_from_robot(force=self._head is None or gap)

            assert self._head is not None and self._antennas is not None and self._body_yaw is not None
            target = np.asarray(head, dtype=np.float64).copy() if head is not None else self._head.copy()
            target_antennas = (
                np.asarray(antennas, dtype=np.float64).reshape(-1) if antennas is not None else self._antennas.copy()
            )
            target_body = float(body_yaw) if body_yaw is not None else self._body_yaw

            target = self._with_sway(target, now)
            target = self._with_tracking(target, now, dt)
            target, target_body = self._within_guardrails(target, target_body)
            target, target_body = self._within_motors(target, target_body)
            before = (self._head.copy(), self._body_yaw)
            self._step(target, target_antennas, target_body, dt)
            # On the way between two poses that fit, the motors can still pass an end: check what is sent too.
            if not self._motors_fit(self._head, self._body_yaw):
                lowered = self._centred_enough(self._head, self._body_yaw)
                if lowered is not None:
                    self._head = lowered
                else:
                    self._head, self._body_yaw = before
                    self._velocity["turn"][:] = 0.0
                    self._velocity["shift"][:] = 0.0
                    self._velocity["body"][:] = 0.0

            sent_head = self._head.copy()
            sent_antennas = tuple(float(a) for a in self._antennas)
            sent_body = float(self._body_yaw)
        return self._robot.set_target(head=sent_head, antennas=sent_antennas, body_yaw=sent_body, **kwargs)

    def _start_from_robot(self, *, force: bool) -> None:
        """Take the measured pose when starting, after a pause, or when something else moved the head far."""
        try:
            measured = np.asarray(self._robot.get_current_head_pose(), dtype=np.float64)
            joints, antennas = self._robot.get_current_joint_positions()
            measured_body = float(np.asarray(joints).reshape(-1)[0])
            measured_antennas = np.asarray(antennas, dtype=np.float64).reshape(-1)
        except Exception:
            if self._head is None:
                self._head, self._antennas, self._body_yaw = np.eye(4), np.zeros(2), 0.0
            return
        drifted = self._head is not None and (
            _turn_deg(self._head, measured) > REANCHOR_DEG
            or float(np.linalg.norm(self._head[:3, 3] - measured[:3, 3])) * 1000 > REANCHOR_MM
        )
        if force or drifted:
            if drifted:
                logger.info("Motion guard: the head was moved elsewhere; starting again from where it is")
            self._head, self._antennas, self._body_yaw = measured.copy(), measured_antennas.copy(), measured_body
            self._velocity = {key: np.zeros_like(value) for key, value in self._velocity.items()}
            if self._safe is None or force:
                self._safe = (measured.copy(), measured_body)

    # ---- guardrails and motors

    @staticmethod
    def _within_guardrails(pose: Pose, body_yaw: float) -> tuple[Pose, float]:
        limit = math.radians(PITCH_ROLL_MAX_DEG)
        roll, pitch, yaw = _euler_xyz(pose[:3, :3])
        body = max(-math.radians(BODY_YAW_MAX_DEG), min(math.radians(BODY_YAW_MAX_DEG), body_yaw))
        delta = math.radians(YAW_DELTA_MAX_DEG)
        relative = math.atan2(math.sin(yaw - body), math.cos(yaw - body))
        clamped = pose.copy()
        clamped[:3, :3] = _rot_xyz(
            max(-limit, min(limit, roll)), max(-limit, min(limit, pitch)), body + max(-delta, min(delta, relative))
        )
        x, y, z = pose[:3, 3] * 1000
        clamped[:3, 3] = (
            np.array(
                [
                    max(-SHIFT_XY_MAX_MM, min(SHIFT_XY_MAX_MM, x)),
                    max(-SHIFT_XY_MAX_MM, min(SHIFT_XY_MAX_MM, y)),
                    max(SHIFT_Z_MIN_MM, min(SHIFT_Z_MAX_MM, z)),
                ]
            )
            / 1000
        )
        return clamped, body

    def _motors_fit(self, pose: Pose, body_yaw: float) -> bool:
        if self._kinematics is None:
            from reachy_mini.kinematics import AnalyticalKinematics

            self._kinematics = AnalyticalKinematics()
        try:
            joints = self._kinematics.ik(pose, body_yaw=body_yaw)
        except Exception:
            return False
        if joints is None or np.any(np.isnan(joints)):
            return False
        angles = np.degrees(np.asarray(joints, dtype=np.float64).reshape(-1)[1:7])
        return all(
            low + MOTOR_MARGIN_DEG <= angle <= high - MOTOR_MARGIN_DEG
            for angle, (low, high) in zip(angles, MOTOR_RANGES_DEG)
        )

    def _centred_enough(self, pose: Pose, body_yaw: float) -> Pose | None:
        """Return ``pose`` with its shift brought toward the middle just enough for the motors, or None if even none.

        Height goes before angle: Pollen's nods hold the head 20 mm up, where a 22 deg nod runs a motor past its end;
        at mid height the same nod fits. The rotation carries the expression, the shift rarely does.
        """
        centred = pose.copy()
        centred[:3, 3] = 0.0
        if not self._motors_fit(centred, body_yaw):
            return None
        low, high = 0.0, 1.0
        for _ in range(BACK_OFF_STEPS):
            middle = (low + high) / 2
            shifted = pose.copy()
            shifted[:3, 3] = pose[:3, 3] * middle
            if self._motors_fit(shifted, body_yaw):
                low = middle
            else:
                high = middle
        lowered = pose.copy()
        lowered[:3, 3] = pose[:3, 3] * low
        return lowered

    def _within_motors(self, pose: Pose, body_yaw: float) -> tuple[Pose, float]:
        """Return the pose if every head motor stays in range, else the furthest point toward it from the last safe one."""
        if self._motors_fit(pose, body_yaw):
            self._safe = (pose.copy(), body_yaw)
            return pose, body_yaw
        lowered = self._centred_enough(pose, body_yaw)
        if lowered is not None:
            self._safe = (lowered.copy(), body_yaw)
            return lowered, body_yaw
        assert self._safe is not None
        safe_pose, safe_body = self._safe
        low, high = 0.0, 1.0
        for _ in range(BACK_OFF_STEPS):
            middle = (low + high) / 2
            if self._motors_fit(_interpolate(safe_pose, pose, middle), safe_body + (body_yaw - safe_body) * middle):
                low = middle
            else:
                high = middle
        self._backed_off += 1
        if self._backed_off % 50 == 1:
            logger.info(
                "Motion guard: a pose past the motors' range was held back (%d ticks so far)", self._backed_off
            )
        held = _interpolate(safe_pose, pose, low), safe_body + (body_yaw - safe_body) * low
        self._safe = (held[0].copy(), held[1])
        return held

    # ---- speed and acceleration

    def _step(self, head: Pose, antennas: NDArray[np.float64], body_yaw: float, dt: float) -> None:
        assert self._head is not None and self._antennas is not None and self._body_yaw is not None
        turn, self._velocity["turn"] = _approach(
            _log(self._head[:3, :3].T @ head[:3, :3]),
            self._velocity["turn"],
            math.radians(HEAD_TURN_DEG_S),
            math.radians(HEAD_TURN_DEG_S2),
            dt,
        )
        shift, self._velocity["shift"] = _approach(
            head[:3, 3] - self._head[:3, 3],
            self._velocity["shift"],
            HEAD_SHIFT_MM_S / 1000,
            HEAD_SHIFT_MM_S2 / 1000,
            dt,
        )
        body, self._velocity["body"] = _approach(
            np.array([body_yaw - self._body_yaw]),
            self._velocity["body"],
            math.radians(BODY_TURN_DEG_S),
            math.radians(BODY_TURN_DEG_S2),
            dt,
        )
        if antennas.shape != self._antennas.shape:
            self._antennas = antennas.copy()
            self._velocity["antennas"] = np.zeros_like(antennas)
        antenna_step, self._velocity["antennas"] = _approach(
            antennas - self._antennas,
            self._velocity["antennas"],
            math.radians(ANTENNA_DEG_S),
            math.radians(ANTENNA_DEG_S2),
            dt,
        )
        stepped = np.eye(4)
        stepped[:3, :3] = self._head[:3, :3] @ _exp(turn)
        stepped[:3, 3] = self._head[:3, 3] + shift
        self._head = stepped
        self._body_yaw = self._body_yaw + float(body[0])
        self._antennas = self._antennas + antenna_step

    # ---- face tracking

    def start_head_tracking(self, weight: float = 1.0) -> None:
        """Follow the face with ``weight`` (0 pauses it), through the guardrails; the weight ramps."""
        with self._lock:
            starting = not self._tracking
            self._tracking = True
            self._tracking_requested = min(max(float(weight), 0.0), 1.0)
        if starting:
            # The daemon only reports the face; its own aim would bypass the guardrails.
            self._robot.start_head_tracking(weight=DETECTOR_WEIGHT)

    def stop_head_tracking(self) -> None:
        """Stop following the face: the weight eases back to 0."""
        with self._lock:
            self._tracking = False
            self._tracking_requested = 0.0
        self._robot.stop_head_tracking()

    def _with_tracking(self, pose: Pose, now: float, dt: float) -> Pose:
        wanted = 0.0
        if self._tracking:
            self._update_face(now)
            seen = self._face_seen_at is not None and now - self._face_seen_at < FACE_LOST_S
            wanted = self._tracking_requested if seen and self._face_pose is not None else 0.0
        step = dt / TRACKING_RAMP_S
        self._tracking_weight += max(-step, min(step, wanted - self._tracking_weight))
        if self._tracking_weight <= 1e-6 or self._face_pose is None:
            return pose
        return _interpolate(pose, self._face_pose, self._tracking_weight)

    def _update_face(self, now: float) -> None:
        try:
            face = self._robot.get_tracked_face(wait=False)
        except Exception:
            return
        if not getattr(face, "detected", False) or face.x is None or face.y is None:
            return
        if face.ts is not None and face.ts == self._face_ts:
            return
        self._face_ts = face.ts
        try:
            looked = self._look_at_face(float(face.x), float(face.y))
        except Exception:
            logger.debug("Could not turn the face into a look-at pose", exc_info=True)
            return
        if looked is not None:
            self._face_pose = looked
            self._face_seen_at = now

    def _look_at_face(self, x: float, y: float) -> Pose | None:
        measured = np.asarray(self._robot.get_current_head_pose(), dtype=np.float64)
        if self._look_at is not None:
            return self._look_at(x, y, measured)
        from reachy_mini.vision.look_at import look_at_image_pose

        camera = self._robot.media.camera
        width, height = camera.resolution
        return np.asarray(
            look_at_image_pose(
                u=(x + 1.0) / 2.0 * width,
                v=(y + 1.0) / 2.0 * height,
                K=camera.K,
                D=camera.D,
                T_world_head=measured,
                T_head_cam=self._robot.T_head_cam,
            ),
            dtype=np.float64,
        )

    # ---- speech sway

    def enable_wobbling(self) -> None:
        """Sway the head with the robot's voice, through the guardrails; the daemon's own sway stays off."""
        from reachy_mini.motion.speech_tapper import SwayRollRT

        try:
            self._robot.disable_wobbling()
        except Exception:
            logger.debug("Could not switch the daemon's sway off", exc_info=True)
        with self._lock:
            if self._sway_rt is None:
                self._sway_rt = SwayRollRT(sample_rate=SWAY_RATE)
        media = self._robot.media
        played = media.push_audio_sample
        if getattr(played, "_motion_guard_tap", False):
            return

        def push_audio_sample(data: Any) -> Any:
            result = played(data)
            try:
                self.hear_reply(np.asarray(data, dtype=np.float32))
            except Exception:
                logger.debug("Sway could not read the audio", exc_info=True)
            return result

        push_audio_sample._motion_guard_tap = True  # type: ignore[attr-defined]
        media.push_audio_sample = push_audio_sample

    def disable_wobbling(self) -> None:
        """Stop the sway (it eases to rest)."""
        with self._lock:
            self._sway_rt = None

    def hear_reply(self, pcm: NDArray[np.float32]) -> None:
        """Feed audio the robot plays to the sway."""
        with self._lock:
            if self._sway_rt is None:
                return
            if self._sway_rate is None:
                try:
                    self._sway_rate = int(self._robot.media.get_output_audio_samplerate())
                except Exception:
                    self._sway_rate = SWAY_RATE
            mono = pcm.reshape(len(pcm), -1).mean(axis=1) if pcm.ndim > 1 else pcm
            if self._sway_rate != SWAY_RATE and mono.size:
                count = int(mono.size * SWAY_RATE / self._sway_rate)
                mono = np.interp(np.linspace(0, mono.size - 1, count), np.arange(mono.size), mono).astype(np.float32)
            for hop in self._sway_rt.feed(mono):
                self._sway = (
                    hop["x_mm"] / 1000,
                    hop["y_mm"] / 1000,
                    hop["z_mm"] / 1000,
                    hop["roll_rad"],
                    hop["pitch_rad"],
                    hop["yaw_rad"],
                )
                self._sway_at = self._now()

    def _with_sway(self, pose: Pose, now: float) -> Pose:
        if self._sway_at is None or now - self._sway_at > SWAY_SILENCE_S:
            if self._sway_at is not None and self._sway_rt is not None:
                self._sway_rt.reset()
            self._sway_at = None
            return pose
        x, y, z, roll, pitch, yaw = self._sway
        offset = np.eye(4)
        offset[:3, :3] = _rot_xyz(roll, pitch, yaw)
        offset[:3, 3] = (x, y, z)
        # A world-frame offset, as the daemon composes its own sway.
        swayed = np.eye(4)
        swayed[:3, :3] = offset[:3, :3] @ pose[:3, :3]
        swayed[:3, 3] = pose[:3, 3] + offset[:3, 3]
        return swayed

    def __getattr__(self, name: str) -> Any:
        """Pass every reading and other call to the robot."""
        return getattr(self._robot, name)


def motion_guarded(robot: Any) -> MotionGuard:
    """Return ``robot`` with every target kept inside the guardrails, for Pollen's movement loop."""
    return MotionGuard(robot)
