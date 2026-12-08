"""The speed guard between Pollen's movement loop and the motors: no target moves faster than the limits."""

import math
from pathlib import Path

import numpy as np
import pytest

from reachy_mini.utils import create_head_pose
from reachy_mini_deeplit.deeplit_robotics import speed_guard
from reachy_mini_deeplit.deeplit_robotics.speed_guard import (
    ANTENNA_DEG_S,
    BODY_TURN_DEG_S,
    HEAD_SHIFT_MM_S,
    HEAD_TURN_DEG_S,
    SpeedGuard,
)


TICK = 0.01  # the movement loop's 100 Hz


class FakeRobot:
    """Records the targets sent; starts at rest."""

    def __init__(self) -> None:
        """At rest: neutral head, body straight, antennas at zero."""
        self.sent: list[tuple[np.ndarray, np.ndarray, float]] = []
        self.client = "the robot's client"

    def get_current_head_pose(self) -> np.ndarray:
        """Return the head's pose now."""
        return create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)

    def get_current_joint_positions(self) -> tuple[list[float], list[float]]:
        """Head joints (body yaw first) and antennas."""
        return [0.0] * 7, [0.0, 0.0]

    def set_target(self, head=None, antennas=None, body_yaw=None) -> None:
        """Record a target."""
        self.sent.append((np.asarray(head), np.asarray(antennas, dtype=float), float(body_yaw)))


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        """Start at zero."""
        self.t = 0.0

    def __call__(self) -> float:
        """Return the time now."""
        return self.t


def _guard() -> tuple[SpeedGuard, FakeRobot, Clock]:
    robot, clock = FakeRobot(), Clock()
    return SpeedGuard(robot, now=clock), robot, clock


def _turn_deg(a: np.ndarray, b: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(a[:3, :3].T @ b[:3, :3]) - 1) / 2))))


def _play(guard: SpeedGuard, clock: Clock, targets: list[tuple[np.ndarray, tuple[float, float], float]]) -> None:
    for head, antennas, body_yaw in targets:
        clock.t += TICK
        guard.set_target(head=head, antennas=antennas, body_yaw=body_yaw)


def _fastest(sent: list[tuple[np.ndarray, np.ndarray, float]]) -> tuple[float, float, float, float]:
    """Fastest head turn (deg/s), head shift (mm/s), body turn and antenna speed (deg/s) in what was sent."""
    turns, shifts, bodies, antennas = [0.0], [0.0], [0.0], [0.0]
    for (h0, a0, b0), (h1, a1, b1) in zip(sent, sent[1:]):
        turns.append(_turn_deg(h0, h1) / TICK)
        shifts.append(float(np.linalg.norm(h1[:3, 3] - h0[:3, 3])) * 1000 / TICK)
        bodies.append(math.degrees(abs(b1 - b0)) / TICK)
        antennas.append(math.degrees(float(np.max(np.abs(a1 - a0)))) / TICK)
    return max(turns), max(shifts), max(bodies), max(antennas)


def test_a_snap_of_the_head_becomes_a_quick_smooth_turn() -> None:
    """A 20 deg jump in one tick is spread over the ticks the limit needs, and then reached exactly."""
    guard, robot, clock = _guard()
    snapped = create_head_pose(0, 0, 0, 0, 0, 20, degrees=True)
    _play(guard, clock, [(snapped, (0.0, 0.0), 0.0)] * 30)

    turn, *_ = _fastest(robot.sent)
    assert turn <= HEAD_TURN_DEG_S + 1e-6
    assert (
        _turn_deg(robot.sent[0][0], create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)) <= HEAD_TURN_DEG_S * TICK + 1e-6
    )
    assert np.allclose(robot.sent[-1][0], snapped)


def test_shifts_body_turns_and_antennas_are_limited_too() -> None:
    """A 20 mm shift, a body turn and antenna flicks at once are each held to their limits, then reached."""
    guard, robot, clock = _guard()
    far = create_head_pose(0, 0, 0.02, 0, 0, 0, degrees=True, mm=False)  # 20 mm up at once
    _play(guard, clock, [(far, (1.5, -1.5), 1.0)] * 200)

    _, shift, body, antenna = _fastest(robot.sent)
    assert shift <= HEAD_SHIFT_MM_S + 1e-6
    assert body <= BODY_TURN_DEG_S + 1e-6
    assert antenna <= ANTENNA_DEG_S + 1e-6
    head, antennas, body_yaw = robot.sent[-1]
    assert np.allclose(head, far) and np.allclose(antennas, [1.5, -1.5]) and body_yaw == pytest.approx(1.0)


def test_gentle_moves_pass_unchanged() -> None:
    """A nod at 60 deg/s and slow antennas are sent exactly as asked."""
    guard, robot, clock = _guard()
    targets = [
        (create_head_pose(0, 0, 0, 0, 10 * math.sin(t * 2 * math.pi), 0, degrees=True), (0.3 * math.sin(t), 0.0), 0.0)
        for t in np.arange(1, 200) * TICK
    ]
    _play(guard, clock, targets)

    for (head, antennas, _), (sent_head, sent_antennas, _) in zip(targets, robot.sent):
        assert np.allclose(head, sent_head) and np.allclose(antennas, sent_antennas)


def test_after_a_pause_of_the_loop_the_robot_still_eases_on() -> None:
    """A tick that comes a second late allows only MAX_TICK_S worth of motion, not a second's."""
    guard, robot, clock = _guard()
    _play(guard, clock, [(create_head_pose(0, 0, 0, 0, 0, 0, degrees=True), (0.0, 0.0), 0.0)])
    clock.t += 1.0
    guard.set_target(head=create_head_pose(0, 0, 0, 0, 0, 30, degrees=True), antennas=(0.0, 0.0), body_yaw=0.0)

    assert _turn_deg(robot.sent[0][0], robot.sent[1][0]) <= HEAD_TURN_DEG_S * speed_guard.MAX_TICK_S + 1e-6


def test_the_first_target_starts_from_where_the_robot_is() -> None:
    """The first target moves from the robot's own pose, one tick's worth."""
    guard, robot, clock = _guard()
    _play(guard, clock, [(create_head_pose(0, 0, 0, 0, 0, 40, degrees=True), (0.0, 0.0), 0.0)])

    assert _turn_deg(robot.sent[0][0], robot.get_current_head_pose()) <= HEAD_TURN_DEG_S * TICK + 1e-6


def test_everything_else_reaches_the_robot_unchanged() -> None:
    """Readings and attributes the movement loop uses come from the robot itself."""
    guard, robot, _ = _guard()
    assert guard.client == "the robot's client"
    assert np.allclose(guard.get_current_head_pose(), robot.get_current_head_pose())


@pytest.mark.parametrize("dance", ["grid_snap", "jackson_square", "yeah_nod", "chicken_peck"])
def test_the_snapping_dances_stay_within_the_limits(dance: str) -> None:
    """The dances measured at 573-4,000 deg/s and 2,000 mm/s, sampled at 100 Hz as the loop does, through the guard."""
    from reachy_mini_deeplit.dance_emotion_moves import DanceQueueMove

    move = DanceQueueMove(dance)
    guard, robot, clock = _guard()
    _play(guard, clock, [move.evaluate(t) for t in np.arange(0, move.duration, TICK)])

    turn, shift, body, antenna = _fastest(robot.sent)
    assert turn <= HEAD_TURN_DEG_S + 1e-6 and shift <= HEAD_SHIFT_MM_S + 1e-6
    assert body <= BODY_TURN_DEG_S + 1e-6 and antenna <= ANTENNA_DEG_S + 1e-6


def test_the_movement_loop_gets_the_guarded_robot() -> None:
    """Pollen's main.py builds its movement manager on the guarded robot: every move goes through the guard."""
    main = (Path(__file__).resolve().parents[2] / "src" / "reachy_mini_deeplit" / "main.py").read_text()
    assert "movement_manager = MovementManager(current_robot=speed_guarded(robot))" in main
    assert "from reachy_mini_deeplit.deeplit_robotics.speed_guard import speed_guarded" in main
