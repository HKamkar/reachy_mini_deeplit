"""Eyes: a glance at a person who appears, inside the robot's limits, only when the robot is free to make one."""

import math
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest

from reachy_mini_deeplit.moves import MovementManager
from reachy_mini_deeplit.deeplit_robotics.glance import (
    BACK_S,
    HOLD_S,
    TURN_S,
    COOLDOWN_S,
    Glancer,
    GlanceMove,
    head_yaw,
    target_direction,
)


class FakeRobot:
    """A robot at rest: head straight, body at ``body_deg``."""

    def __init__(self, body_deg: float = 0.0) -> None:
        """Body turned ``body_deg``."""
        self.body = math.radians(body_deg)

    def get_current_joint_positions(self) -> tuple[list[float], list[float]]:
        """Give the body yaw and antennas."""
        return [self.body, 0, 0, 0, 0, 0, 0], [0.1, -0.1]

    def get_current_head_pose(self) -> Any:
        """Give the head pointing ahead."""
        return np.eye(4)


class FakeManager:
    """Records the gestures it is asked to play."""

    def __init__(self) -> None:
        """Head tracking off, no gesture yet."""
        self._head_tracking = False
        self.gestures: list[GlanceMove] = []

    def play_gesture(self, move: GlanceMove) -> None:
        """Keep the move."""
        self.gestures.append(move)


def _glancer(robot: FakeRobot | None = None, allowed: bool = True) -> tuple[Glancer, FakeManager, list[float]]:
    manager = FakeManager()
    clock = [100.0]
    glancer = Glancer(robot or FakeRobot(), manager, allowed=lambda: allowed, clock=lambda: clock[0])  # type: ignore[arg-type]
    return glancer, manager, clock


def _appeared(label: str, yaw: float, pitch: float = 5.0) -> Any:
    return SimpleNamespace(events=[{"kind": "appeared", "label": label, "look_yaw": yaw, "look_pitch": pitch}])


def test_targets_stay_inside_the_robots_limits() -> None:
    """At most 60° from the body and 25° up or down, the short way round."""
    assert target_direction(120.0, 50.0, 0.0) == (60.0, 25.0)
    assert target_direction(-170.0, -60.0, 150.0) == (190.0, -25.0)
    assert target_direction(30.0, 5.0, 20.0) == (30.0, 5.0)


def test_the_glance_goes_out_holds_and_comes_back_with_the_body_still() -> None:
    """The head reaches the target, holds it, and ends where it started; body yaw never changes."""
    robot, manager = FakeRobot(body_deg=10.0), FakeManager()
    glancer = Glancer(robot, manager, allowed=lambda: True)  # type: ignore[arg-type]
    assert glancer.last() is None
    assert glancer.glance(40.0, 5.0)
    last = glancer.last()  # for the Vision page's map: the direction seen from the body (it stands at 10 deg)
    assert last is not None and last["number"] == 1 and last["yaw"] == pytest.approx(30.0, abs=1.0)
    (move,) = manager.gestures
    assert move.duration == pytest.approx(TURN_S + HOLD_S + BACK_S)
    start, _, body = move.evaluate(0.0)
    out, antennas, body_out = move.evaluate(TURN_S + HOLD_S / 2)
    back, _, body_back = move.evaluate(move.duration)
    assert head_yaw(start) == pytest.approx(0.0) and head_yaw(back) == pytest.approx(0.0, abs=1e-6)
    assert head_yaw(out) == pytest.approx(40.0, abs=1.0)
    assert body == body_out == body_back == pytest.approx(math.radians(10.0))
    assert antennas.tolist() == [0.1, -0.1]


def test_a_person_who_appears_gets_one_glance_only_when_the_robot_is_free() -> None:
    """Only people, once per pause, not in front; never under head tracking, the page's switch or a blind personality."""
    glancer, manager, clock = _glancer()
    glancer.on_update(_appeared("laptop", 40.0))
    assert manager.gestures == []
    glancer.on_update(_appeared("person", 40.0))
    glancer.on_update(_appeared("person", -40.0))
    assert len(manager.gestures) == 1
    clock[0] += COOLDOWN_S + 1
    glancer.on_update(_appeared("person", 4.0))
    assert len(manager.gestures) == 1, "already nearly in front"

    glancer, manager, _ = _glancer()
    manager._head_tracking = True
    assert not glancer.glance(40.0, 0.0)
    glancer, manager, _ = _glancer(allowed=False)
    assert not glancer.glance(40.0, 0.0) and manager.gestures == []
    # The glancer reads MovementManager._head_tracking; this fails if Pollen renames it.
    assert MovementManager(current_robot=MagicMock())._head_tracking is False
