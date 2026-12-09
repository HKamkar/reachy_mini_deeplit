"""A personality's own moves: keyframes in a `moves.json` beside its `profile.md`, played by the `signature_move` tool.

A move is a few poses in time (head turn, tilt and roll in degrees, head height in mm, both antennas in degrees,
body turn in degrees). The robot eases from where it is into the first pose, then from pose to pose along
minimum-jerk curves (no sudden start or stop), and back to rest at the end.

Safety first: a move loads only when every moment of it, sampled at 100 Hz, stays inside limits well within the
robot's (AGENTS.md: head pitch and roll 40 deg, head yaw minus body yaw 65 deg), under speed and acceleration caps
lower than Pollen's own moves use, and every head motor (the SDK's inverse kinematics, the motor ranges of its robot
model) keeps a margin from its end. A move that fails any check is refused and logged; the robot never plays it.

moves.json:
    {"version": 1, "moves": [{"name": "scan", "description": "...", "say": "...",
      "keyframes": [{"at": 0.0}, {"at": 1.2, "yaw": 30, "pitch": 5, "roll": 0, "z": 0,
                     "antennas": [-10, 10], "body": 0}, ...]}]}
Missing fields are rest: head straight, z 0, antennas at rest (-10, 10), body 0. The first keyframe is at 0 s and the
last one must be rest.
"""

from __future__ import annotations
import json
import math
import logging
from typing import Any, Dict
from pathlib import Path
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from reachy_mini.motion.move import Move
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.tools.core_tools import Tool, ToolDependencies


logger = logging.getLogger(__name__)

MOVES_FILENAME = "moves.json"
# Antennas at rest, as Pollen's robot starts (about 10 deg out of vertical, against shaking).
REST_ANTENNAS_DEG = (-10.0, 10.0)

# Limits, each well inside the robot's.
PITCH_ROLL_MAX_DEG = 30.0  # the robot's limit: 40
HEAD_YAW_MAX_DEG = 70.0
BODY_YAW_MAX_DEG = 60.0  # the robot's limit: 160
YAW_DELTA_MAX_DEG = 55.0  # head yaw minus body yaw; the robot's limit: 65
Z_MIN_MM, Z_MAX_MM = -10.0, 15.0
ANTENNA_MAX_DEG = 70.0  # from vertical, either side
# Speeds and accelerations, below Pollen's own guard values of 1.6.0 (head 180 deg/s, body 120, antennas 600).
HEAD_DEG_S, HEAD_DEG_S2 = 90.0, 500.0
BODY_DEG_S, BODY_DEG_S2 = 45.0, 200.0
Z_MM_S = 60.0
ANTENNA_DEG_S, ANTENNA_DEG_S2 = 300.0, 3000.0
# The six head motors' ranges in the kinematics' own angles (the SDK's robot model, descriptions/reachy_mini/mjcf,
# stewart_1-6, as in assets/config/hardware_config.yaml), and the margin every move keeps from their ends.
MOTOR_RANGES_DEG = ((-48.0, 80.0), (-80.0, 70.0), (-48.0, 80.0), (-80.0, 48.0), (-70.0, 80.0), (-80.0, 48.0))
MOTOR_MARGIN_DEG = 8.0
# How fast any head motor may turn (measured through the kinematics; a height bounce moves them more than its angles).
MOTOR_DEG_S = 90.0
SAMPLE_HZ = 100
# Lead-in from wherever the head is to the first pose: never faster than this.
LEAD_IN_MIN_S = 0.8
LEAD_IN_DEG_S = 30.0  # on average: the minimum-jerk peak is 1.9x, so about 56 deg/s at most
MAX_MOVE_S = 12.0


@dataclass(frozen=True)
class Pose:
    """One keyframe: degrees for angles, mm for height."""

    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0
    z: float = 0.0
    left: float = REST_ANTENNAS_DEG[0]
    right: float = REST_ANTENNAS_DEG[1]
    body: float = 0.0

    def channels(self) -> NDArray[np.float64]:
        """Return the pose as one vector: yaw, pitch, roll, z, left, right, body."""
        return np.array([self.yaw, self.pitch, self.roll, self.z, self.left, self.right, self.body], dtype=np.float64)


REST = Pose()


@dataclass(frozen=True)
class MoveSpec:
    """A personality's move as it was loaded and checked."""

    name: str
    description: str
    say: str
    times: tuple[float, ...]
    poses: tuple[Pose, ...]

    @property
    def duration(self) -> float:
        """Return the move's length in seconds (without the lead-in)."""
        return self.times[-1]


def _minimum_jerk(s: NDArray[np.float64] | float) -> Any:
    """Ease 0..1 to 0..1 with zero speed and acceleration at both ends."""
    return s**3 * (10 - 15 * s + 6 * s**2)


def sample(spec: MoveSpec, hz: int = SAMPLE_HZ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return times and the channel vectors of the move at `hz` (no lead-in)."""
    times = np.arange(0.0, spec.duration + 1e-9, 1.0 / hz)
    keys = np.array([pose.channels() for pose in spec.poses])
    out = np.empty((times.size, keys.shape[1]))
    for i, t in enumerate(times):
        out[i] = _channels_at(spec, keys, float(t))
    return times, out


def _channels_at(spec: MoveSpec, keys: NDArray[np.float64], t: float) -> NDArray[np.float64]:
    if t >= spec.times[-1]:
        return np.array(keys[-1], dtype=np.float64)
    k = max(0, int(np.searchsorted(spec.times, t, side="right")) - 1)
    t0, t1 = spec.times[k], spec.times[k + 1]
    s = _minimum_jerk((t - t0) / (t1 - t0))
    return np.asarray(keys[k] + (keys[k + 1] - keys[k]) * s, dtype=np.float64)


def _head_pose(yaw: float, pitch: float, roll: float, z: float) -> NDArray[np.float64]:
    from reachy_mini.utils import create_head_pose

    return np.asarray(create_head_pose(0, 0, z, roll, pitch, yaw, mm=True, degrees=True), dtype=np.float64)


_kinematics: Any = None


def motor_angles(yaw: float, pitch: float, roll: float, z: float, body: float) -> NDArray[np.float64] | None:
    """Return the six head motors' angles (degrees) for this pose by the SDK's kinematics, or None if unreachable."""
    global _kinematics
    if _kinematics is None:
        from reachy_mini.kinematics import AnalyticalKinematics

        _kinematics = AnalyticalKinematics()
    try:
        joints = _kinematics.ik(_head_pose(yaw, pitch, roll, z), body_yaw=math.radians(body))
    except Exception:
        return None
    if joints is None or np.any(np.isnan(joints)):
        return None
    return np.degrees(np.asarray(joints, dtype=np.float64).reshape(-1)[1:7])


def motors_fit(yaw: float, pitch: float, roll: float, z: float, body: float) -> bool:
    """Return whether every head motor stays in its range, with the margin, for this pose."""
    angles = motor_angles(yaw, pitch, roll, z, body)
    return angles is not None and all(
        low + MOTOR_MARGIN_DEG <= a <= high - MOTOR_MARGIN_DEG for a, (low, high) in zip(angles, MOTOR_RANGES_DEG)
    )


def problems(spec: MoveSpec) -> list[str]:
    """Return why the move is unsafe; empty when every check passes."""
    found: list[str] = []
    if spec.times[0] != 0.0 or any(b <= a for a, b in zip(spec.times, spec.times[1:])):
        found.append("keyframes must start at 0 s and go forward in time")
        return found
    if spec.poses[-1] != REST:
        found.append("the last keyframe must be rest")
    if spec.duration > MAX_MOVE_S:
        found.append(f"longer than {MAX_MOVE_S:g} s")
    times, ch = sample(spec)
    yaw, pitch, roll, z, left, right, body = ch.T
    checks = [
        (np.abs(pitch).max(), PITCH_ROLL_MAX_DEG, "head pitch"),
        (np.abs(roll).max(), PITCH_ROLL_MAX_DEG, "head roll"),
        (np.abs(yaw).max(), HEAD_YAW_MAX_DEG, "head yaw"),
        (np.abs(body).max(), BODY_YAW_MAX_DEG, "body yaw"),
        (np.abs(yaw - body).max(), YAW_DELTA_MAX_DEG, "head yaw minus body yaw"),
        (max(np.abs(left).max(), np.abs(right).max()), ANTENNA_MAX_DEG, "antenna angle"),
    ]
    found += [f"{what} {value:.1f} past {limit:g}" for value, limit, what in checks if value > limit + 1e-6]
    if z.min() < Z_MIN_MM - 1e-6 or z.max() > Z_MAX_MM + 1e-6:
        found.append(f"head height outside {Z_MIN_MM:g}..{Z_MAX_MM:g} mm")
    dt = 1.0 / SAMPLE_HZ
    speed = np.abs(np.diff(ch, axis=0)) / dt
    accel = np.abs(np.diff(ch, n=2, axis=0)) / dt**2
    for columns, vmax, amax, what in (
        ([0, 1, 2], HEAD_DEG_S, HEAD_DEG_S2, "head"),
        ([6], BODY_DEG_S, BODY_DEG_S2, "body"),
        ([4, 5], ANTENNA_DEG_S, ANTENNA_DEG_S2, "antennas"),
    ):
        if speed[:, columns].max() > vmax:
            found.append(f"{what} faster than {vmax:g} deg/s ({speed[:, columns].max():.0f})")
        if accel[:, columns].max() > amax:
            found.append(f"{what} accelerates past {amax:g} deg/s2 ({accel[:, columns].max():.0f})")
    if speed[:, 3].max() > Z_MM_S:
        found.append(f"head height faster than {Z_MM_S:g} mm/s")
    # Every 10 ms through the kinematics: each head motor's range (with the margin) and speed.
    previous = None
    for i in range(times.size):
        angles = motor_angles(yaw[i], pitch[i], roll[i], z[i], body[i])
        if angles is None or not motors_fit(yaw[i], pitch[i], roll[i], z[i], body[i]):
            found.append(f"a head motor comes within {MOTOR_MARGIN_DEG:g} deg of its end at {times[i]:.2f} s")
            break
        if previous is not None and np.abs(angles - previous).max() / dt > MOTOR_DEG_S:
            found.append(f"a head motor turns faster than {MOTOR_DEG_S:g} deg/s at {times[i]:.2f} s")
            break
        previous = angles
    return found


def parse(raw: dict[str, Any]) -> MoveSpec:
    """Build a move from its moves.json entry (raises ValueError when malformed)."""
    name = str(raw["name"]).strip()
    if not name or not name.replace("_", "").isalnum():
        raise ValueError(f"bad move name {name!r}")
    times: list[float] = []
    poses: list[Pose] = []
    for key in raw["keyframes"]:
        antennas = key.get("antennas", REST_ANTENNAS_DEG)
        times.append(float(key["at"]))
        poses.append(
            Pose(
                yaw=float(key.get("yaw", 0)),
                pitch=float(key.get("pitch", 0)),
                roll=float(key.get("roll", 0)),
                z=float(key.get("z", 0)),
                left=float(antennas[0]),
                right=float(antennas[1]),
                body=float(key.get("body", 0)),
            )
        )
    if len(poses) < 2:
        raise ValueError(f"{name}: a move needs at least two keyframes")
    return MoveSpec(name, str(raw.get("description", "")), str(raw.get("say", "")), tuple(times), tuple(poses))


def load_moves(profile_dir: Path) -> dict[str, MoveSpec]:
    """Return the personality's safe moves by name; unsafe or malformed ones are left out and logged."""
    path = Path(profile_dir) / MOVES_FILENAME
    if not path.is_file():
        return {}
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("moves", [])
    except (OSError, ValueError) as exc:
        logger.warning("Signature moves: cannot read %s: %s", path, exc)
        return {}
    moves: dict[str, MoveSpec] = {}
    for raw in entries:
        try:
            spec = parse(raw)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Signature moves: a move in %s is malformed: %s", path, exc)
            continue
        found = problems(spec)
        if found:
            logger.warning("Signature moves: %r refused, unsafe: %s", spec.name, "; ".join(found))
            continue
        moves[spec.name] = spec
    return moves


def active_moves() -> dict[str, MoveSpec]:
    """Return the moves of the personality talking now."""
    profile = config.REACHY_MINI_CUSTOM_PROFILE or "default"
    try:
        return load_moves(config.resolve_profile_dir(profile))
    except Exception as exc:
        logger.warning("Signature moves: cannot find %r: %s", profile, exc)
        return {}


class KeyframeMove(Move):  # type: ignore[misc]
    """A signature move in Pollen's movement queue: a lead-in from the current pose, then the keyframes."""

    def __init__(self, spec: MoveSpec, start_head: Any, start_antennas: Any, start_body: float) -> None:
        """Start from the robot's current head pose (4x4), antennas (radians) and body yaw (radians)."""
        from reachy_mini.utils.interpolation import linear_pose_interpolation

        self._interpolate = linear_pose_interpolation
        self.spec = spec
        self._keys = np.array([pose.channels() for pose in spec.poses])
        self._first = spec.poses[0]
        self._start_head = np.asarray(start_head, dtype=np.float64)
        self._start_antennas = np.asarray(start_antennas, dtype=np.float64).reshape(-1)[:2]
        self._start_body = float(start_body)
        first_head = _head_pose(self._first.yaw, self._first.pitch, self._first.roll, self._first.z)
        relative = self._start_head[:3, :3].T @ first_head[:3, :3]
        head_turn = math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(relative)) - 1) / 2))))
        antenna_turn = float(
            np.degrees(np.abs(self._start_antennas - np.radians([self._first.left, self._first.right]))).max()
        )
        # Slow enough for the largest change: the head's turn, the body's, a quarter of the antennas' (they are light).
        turn = max(head_turn, abs(math.degrees(self._start_body) - self._first.body), antenna_turn / 4)
        self._lead = max(LEAD_IN_MIN_S, turn / LEAD_IN_DEG_S)

    @property
    def duration(self) -> float:
        """Return the lead-in plus the move."""
        return self._lead + self.spec.duration

    def evaluate(self, t: float) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
        """Return head pose, antennas (radians) and body yaw (radians) at time t."""
        if t < self._lead:
            s = float(_minimum_jerk(max(0.0, t) / self._lead))
            first = self._first
            head = self._interpolate(self._start_head, _head_pose(first.yaw, first.pitch, first.roll, first.z), s)
            target = np.radians([first.left, first.right])
            antennas = self._start_antennas + (target - self._start_antennas) * s
            body = self._start_body + (math.radians(first.body) - self._start_body) * s
            return np.asarray(head, dtype=np.float64), antennas, body
        yaw, pitch, roll, z, left, right, body_deg = _channels_at(
            self.spec, self._keys, min(t - self._lead, self.spec.duration)
        )
        return _head_pose(yaw, pitch, roll, z), np.radians([left, right]), math.radians(body_deg)


class SignatureMove(Tool):
    """Play one of the active personality's own moves; the tool lists only that personality's moves."""

    name = "signature_move"
    description = "Play one of your own signature moves."
    parameters_schema: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    def spec(self) -> Any:
        """Describe this personality's moves (sessions read it each time they start)."""
        moves = active_moves()
        listing = "\n".join(
            f"{m.name}: {m.description}" + (f' While it plays, say "{m.say}".' if m.say else "")
            for m in moves.values()
        )
        return {
            "type": "function",
            "name": self.name,
            "description": (
                "Play one of your own signature moves with your head and antennas. Use one when it fits the moment "
                "or when asked; at most one per reply.\n" + (listing or "You have no signature moves.")
            ),
            "parameters": {
                "type": "object",
                "properties": {"move": {"type": "string", "enum": list(moves)}},
                "required": ["move"],
            },
        }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> Dict[str, Any]:
        """Queue the move, starting from where the robot is."""
        moves = active_moves()
        spec = moves.get(str(kwargs.get("move", "")))
        if spec is None:
            return {"error": f"Unknown move. Yours: {', '.join(moves) or 'none'}"}
        try:
            head = deps.reachy_mini.get_current_head_pose()
            joints, antennas = deps.reachy_mini.get_current_joint_positions()
            move = KeyframeMove(spec, head, antennas, float(joints[0]))
            deps.movement_manager.queue_move(move)
            deps.movement_manager.set_moving_state(move.duration)
        except Exception as exc:
            logger.error("signature_move %s failed: %s", spec.name, exc)
            return {"error": f"signature_move failed: {type(exc).__name__}"}
        logger.info("Tool call: signature_move %s (%.1f s)", spec.name, move.duration)
        result: Dict[str, Any] = {"status": "playing", "move": spec.name}
        if spec.say:
            result["say"] = spec.say
        return result
