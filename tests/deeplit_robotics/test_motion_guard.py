"""The motion guard between Pollen's movement loop and the motors.

Guardrails, motor ranges, speed and acceleration, face tracking and speech sway, with the SDK's own kinematics and a
stand-in robot whose head follows what it is sent.
"""

import math
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest

from reachy_mini.utils import create_head_pose
from reachy_mini_deeplit.deeplit_robotics import motion_guard as mg
from reachy_mini_deeplit.deeplit_robotics.motion_guard import MotionGuard


TICK = 0.01


class FakeMedia:
    """The robot's audio output, played at 16 kHz."""

    def __init__(self) -> None:
        """Nothing played yet."""
        self.played: list[np.ndarray] = []

    def push_audio_sample(self, data: np.ndarray) -> None:
        """Play a chunk."""
        self.played.append(data)

    def get_output_audio_samplerate(self) -> int:
        """Return the output rate."""
        return 16_000


class FakeRobot:
    """Its head is where it was last sent; records targets and tracking calls."""

    def __init__(self, head: np.ndarray | None = None) -> None:
        """At rest unless ``head`` is given."""
        self.head = create_head_pose(0, 0, 0, 0, 0, 0, degrees=True) if head is None else head
        self.body_yaw, self.antennas = 0.0, np.zeros(2)
        self.sent: list[tuple[np.ndarray, np.ndarray, float]] = []
        self.calls: list[tuple[str, object]] = []
        self.face = SimpleNamespace(detected=False, x=None, y=None, roll=None, ts=None)
        self.media = FakeMedia()

    def get_current_head_pose(self) -> np.ndarray:
        """Return the head's pose now."""
        return self.head.copy()

    def get_current_joint_positions(self) -> tuple[list[float], np.ndarray]:
        """Return the body yaw first among the head joints, and the antennas."""
        return [self.body_yaw] + [0.0] * 6, self.antennas.copy()

    def set_target(self, head=None, antennas=None, body_yaw=None) -> None:
        """Move there at once."""
        self.head, self.antennas, self.body_yaw = np.asarray(head), np.asarray(antennas, dtype=float), float(body_yaw)
        self.sent.append((self.head.copy(), self.antennas.copy(), self.body_yaw))

    def start_head_tracking(self, weight: float = 1.0) -> None:
        """Record the daemon call."""
        self.calls.append(("start_head_tracking", weight))

    def stop_head_tracking(self) -> None:
        """Record the daemon call."""
        self.calls.append(("stop_head_tracking", None))

    def get_tracked_face(self, wait: bool = True) -> SimpleNamespace:
        """Return the face the daemon reports."""
        return self.face

    def disable_wobbling(self) -> None:
        """Record the daemon call."""
        self.calls.append(("disable_wobbling", None))


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        """Start at zero."""
        self.t = 0.0

    def __call__(self) -> float:
        """Return the time now."""
        return self.t


def _guard(robot: FakeRobot | None = None, **kwargs: object) -> tuple[MotionGuard, FakeRobot, Clock]:
    robot, clock = robot or FakeRobot(), Clock()
    return MotionGuard(robot, now=clock, **kwargs), robot, clock


def _play(guard: MotionGuard, clock: Clock, targets: list[tuple[np.ndarray, object, float]]) -> None:
    for head, antennas, body_yaw in targets:
        clock.t += TICK
        guard.set_target(head=head, antennas=antennas, body_yaw=body_yaw)


def _euler_deg(pose: np.ndarray) -> tuple[float, float, float]:
    return tuple(math.degrees(a) for a in mg._euler_xyz(pose[:3, :3]))  # type: ignore[return-value]


def _speeds(sent: list[tuple[np.ndarray, np.ndarray, float]]) -> list[float]:
    return [mg._turn_deg(a[0], b[0]) / TICK for a, b in zip(sent, sent[1:])]


def _motors_ok(pose: np.ndarray, body_yaw: float) -> bool:
    return MotionGuard(FakeRobot())._motors_fit(pose, body_yaw)


@pytest.mark.parametrize(
    ("asked", "check"),
    [
        (create_head_pose(0, 0, 0, 0, 60, 0, degrees=True), lambda p, b: abs(_euler_deg(p)[1]) <= 38.0 + 1e-6),
        (create_head_pose(0, 0, 0, 55, 0, 0, degrees=True), lambda p, b: abs(_euler_deg(p)[0]) <= 38.0 + 1e-6),
        (create_head_pose(0, 0, 0, 0, 0, 90, degrees=True), lambda p, b: abs(_euler_deg(p)[2]) <= 60.0 + 1e-6),
        (create_head_pose(0, 0, -0.06, 0, 0, 0, degrees=True, mm=False), lambda p, b: p[2, 3] * 1000 >= -25.0 - 1e-6),
    ],
)
def test_the_head_never_leaves_the_guardrails(asked: np.ndarray, check) -> None:
    """Pitch, roll, yaw off the body and shifts beyond the guardrails are held at them."""
    guard, robot, clock = _guard()
    _play(guard, clock, [(asked, (0.0, 0.0), 0.0)] * 300)
    assert all(check(head, body) for head, _, body in robot.sent)


def test_a_pose_past_the_motors_range_is_held_back_not_refused() -> None:
    """A pose inside the angle guardrails but past a motor's range is held back, never sent.

    Pitch -38 deg and roll 30 deg with the head shifted 20 mm: the guard sends the furthest pose that fits.
    """
    asked = create_head_pose(-0.02, 0, 0, 30, -38, 0, degrees=True, mm=False)
    assert not _motors_ok(*mg.MotionGuard._within_guardrails(asked, 0.0))
    guard, robot, clock = _guard()
    _play(guard, clock, [(asked, (0.0, 0.0), 0.0)] * 300)

    assert all(_motors_ok(head, body) for head, _, body in robot.sent)
    assert mg._turn_deg(robot.sent[-1][0], create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)) > 5  # it still moved


def test_moves_start_and_stop_gradually_and_never_overshoot() -> None:
    """A 30 deg snap: speed rises and falls within the acceleration limit, stays under the speed limit, lands exactly."""
    guard, robot, clock = _guard()
    target = create_head_pose(0, 0, 0, 0, 0, 30, degrees=True)
    _play(guard, clock, [(target, (0.0, 0.0), 0.0)] * 120)

    speeds = _speeds([(create_head_pose(0, 0, 0, 0, 0, 0, degrees=True), None, 0.0), *robot.sent])
    assert max(speeds) <= mg.HEAD_TURN_DEG_S + 1e-6
    # The landing tick may exceed the acceleration limit slightly (13 deg/s change at under 0.2 deg from the target).
    assert max(abs(b - a) for a, b in zip(speeds, speeds[1:])) <= mg.HEAD_TURN_DEG_S2 * TICK * 1.15
    yaws = [_euler_deg(head)[2] for head, _, _ in robot.sent]
    assert max(yaws) <= 30.0 + 1e-6 and yaws[-1] == pytest.approx(30.0, abs=1e-6)


def test_body_and_antennas_are_limited_too() -> None:
    """A body turn and antenna flicks at once are each held to their speed, then reached."""
    guard, robot, clock = _guard()
    _play(guard, clock, [(create_head_pose(0, 0, 0, 0, 0, 0, degrees=True), (1.5, -1.5), 1.0)] * 400)
    bodies = [body for *_, body in robot.sent]
    antennas = [a for _, a, _ in robot.sent]
    assert max(abs(b - a) for a, b in zip(bodies, bodies[1:])) <= math.radians(mg.BODY_TURN_DEG_S) * TICK + 1e-9
    assert max(float(np.max(np.abs(b - a))) for a, b in zip(antennas, antennas[1:])) <= (
        math.radians(mg.ANTENNA_DEG_S) * TICK + 1e-9
    )
    assert bodies[-1] == pytest.approx(1.0) and np.allclose(antennas[-1], [1.5, -1.5])


def test_gentle_moves_are_not_slowed() -> None:
    """A 10 deg nod at 0.5 Hz (31 deg/s at most) is sent as asked, after the first ease-in."""
    guard, robot, clock = _guard()
    targets = [
        (create_head_pose(0, 0, 0, 0, 10 * math.sin(math.pi * t), 0, degrees=True), (0.0, 0.0), 0.0)
        for t in np.arange(1, 400) * TICK
    ]
    _play(guard, clock, targets)
    for (head, _, _), (sent, _, _) in list(zip(targets, robot.sent))[50:]:
        assert mg._turn_deg(head, sent) < 0.5


def test_the_guard_starts_again_from_where_the_head_is() -> None:
    """After something else moved the head 30 deg (a goto), the next targets move from where the head is."""
    guard, robot, clock = _guard()
    rest = create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)
    _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 5)
    robot.head = create_head_pose(0, 0, 0, 0, 0, 30, degrees=True)
    _play(guard, clock, [(robot.head, (0.0, 0.0), 0.0)])
    assert mg._turn_deg(robot.sent[-1][0], robot.head) < 0.5


@pytest.mark.parametrize("dance", ["grid_snap", "jackson_square", "yeah_nod", "chicken_peck", "dizzy_spin"])
def test_the_dances_stay_inside_every_limit(dance: str) -> None:
    """Pollen's snapping dances, sampled at 100 Hz as the loop does: guardrails, motors and speed hold throughout."""
    from reachy_mini_deeplit.dance_emotion_moves import DanceQueueMove

    move = DanceQueueMove(dance)
    guard, robot, clock = _guard()
    _play(guard, clock, [move.evaluate(t) for t in np.arange(0, move.duration, TICK)])

    assert max(_speeds(robot.sent)) <= mg.HEAD_TURN_DEG_S + 1e-6
    for head, _, body in robot.sent:
        roll, pitch, _ = _euler_deg(head)
        assert abs(roll) <= 38.0 + 1e-6 and abs(pitch) <= 38.0 + 1e-6 and _motors_ok(head, body)


def test_face_tracking_eases_in_without_the_daemons_aim() -> None:
    """The daemon only reports the face (weight 0.02); the guard eases the head toward it over 0.5 s."""
    face_pose = create_head_pose(0, 0, 0, 0, 0, 25, degrees=True)
    guard, robot, clock = _guard(look_at=lambda x, y, measured: face_pose)
    rest = create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)
    guard.start_head_tracking(weight=1.0)
    robot.face = SimpleNamespace(detected=True, x=0.5, y=0.0, roll=0.0, ts=1.0)
    _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 150)

    assert robot.calls == [("start_head_tracking", mg.DETECTOR_WEIGHT)]
    assert max(_speeds(robot.sent)) <= mg.HEAD_TURN_DEG_S + 1e-6
    assert _euler_deg(robot.sent[10][0])[2] < 10  # still easing in after 0.1 s
    assert mg._turn_deg(robot.sent[-1][0], face_pose) < 0.5


def test_pausing_tracking_hands_the_head_back_gently() -> None:
    """Pollen pauses tracking (weight 0) when the robot speaks: the head eases back, it does not snap."""
    face_pose = create_head_pose(0, 0, 0, 0, 0, 25, degrees=True)
    guard, robot, clock = _guard(look_at=lambda x, y, measured: face_pose)
    rest = create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)
    guard.start_head_tracking(weight=1.0)
    robot.face = SimpleNamespace(detected=True, x=0.5, y=0.0, roll=0.0, ts=1.0)
    _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 150)
    guard.start_head_tracking(weight=0.0)
    start = len(robot.sent)
    _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 150)

    after = robot.sent[start - 1 :]
    assert max(_speeds(after)) <= mg.HEAD_TURN_DEG_S + 1e-6
    assert mg._turn_deg(after[1][0], after[0][0]) < 2  # no snap on the first tick
    assert mg._turn_deg(robot.sent[-1][0], rest) < 0.5


def test_the_speech_sway_follows_the_voice_and_eases_out() -> None:
    """The daemon's sway is switched off; the guard sways with the audio played and eases back when it stops."""
    guard, robot, clock = _guard()
    guard.enable_wobbling()
    rest = create_head_pose(0, 0, 0, 0, 0, 0, degrees=True)
    voice = (0.3 * np.sin(np.arange(1600) * 2 * np.pi * 220 / 16000)).astype(np.float32)
    for _ in range(100):  # 2 s of speech, played 100 ms at a time while the loop runs
        robot.media.push_audio_sample(voice)
        _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 10)
    swayed = max(mg._turn_deg(head, rest) for head, _, _ in robot.sent)
    _play(guard, clock, [(rest, (0.0, 0.0), 0.0)] * 200)

    assert ("disable_wobbling", None) in robot.calls and len(robot.media.played) == 100
    assert swayed > 1.0
    assert max(_speeds(robot.sent)) <= mg.HEAD_TURN_DEG_S + 1e-6
    assert mg._turn_deg(robot.sent[-1][0], rest) < 0.5


def test_everything_else_reaches_the_robot_unchanged() -> None:
    """Readings and attributes the movement loop uses come from the robot itself."""
    guard, robot, _ = _guard()
    assert guard.media is robot.media
    assert np.allclose(guard.get_current_head_pose(), robot.get_current_head_pose())


def test_the_movement_loop_and_the_sway_go_through_the_guard() -> None:
    """Pollen's main.py builds its movement manager on the guarded robot and switches the sway on through it."""
    main = (Path(__file__).resolve().parents[2] / "src" / "reachy_mini_deeplit" / "main.py").read_text()
    assert "guarded_robot = motion_guarded(robot)" in main
    assert "movement_manager = MovementManager(current_robot=guarded_robot)" in main
    assert "guarded_robot.enable_wobbling()" in main and "    robot.enable_wobbling()" not in main


@pytest.mark.parametrize("emotion", ["yes1", "welcoming2", "understanding2", "fear1"])
def test_pollens_nods_keep_their_angle_inside_the_motors_range(emotion: str) -> None:
    """The common gestures keep their nod, and every pose sent fits the motors.

    They hold the head 20 mm up, where their 22 deg nod runs a motor past its end: the guard lowers the head instead.
    """
    from reachy_mini_deeplit.dance_emotion_moves import emotions_library

    try:
        move = emotions_library().get(emotion)
    except Exception:
        pytest.skip("Pollen's emotions library is not downloaded")
    guard, robot, clock = _guard()
    targets = [move.evaluate(t) for t in np.arange(0, move.duration - 1e-3, TICK)]
    _play(guard, clock, targets)

    recorded = max(abs(_euler_deg(np.asarray(head))[1]) for head, _, _ in targets)
    sent = max(abs(_euler_deg(head)[1]) for head, _, _ in robot.sent)
    assert sent >= recorded - 3.0
    assert all(_motors_ok(head, body) for head, _, body in robot.sent)
