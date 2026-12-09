"""A real look: move_head holds the pose and reports what the camera sees there, only when the personality sees."""

import asyncio
import importlib
from typing import Any

import numpy as np
import pytest

from reachy_mini_deeplit.tools import core_tools
from reachy_mini_deeplit.tools.move_head import MoveHead as PollenMoveHead
from reachy_mini_deeplit.deeplit_robotics import look as look_mod
from reachy_mini_deeplit.deeplit_robotics import vision_scene
from reachy_mini_deeplit.tools.core_tools import ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.look import HoldMove, MoveHead
from reachy_mini_deeplit.deeplit_robotics.vision_scene import Look, take_look_follow_up


class FakeRobot:
    """A robot at rest."""

    def get_current_head_pose(self) -> Any:
        """Head straight."""
        return np.eye(4)

    def get_current_joint_positions(self) -> tuple[list[float], list[float]]:
        """Body straight, antennas a little apart."""
        return [0.0] * 7, [0.1, -0.1]


class FakeManager:
    """Records the moves queued."""

    def __init__(self, head_tracking: bool = False) -> None:
        """Nothing queued."""
        self._head_tracking = head_tracking
        self.moves: list[Any] = []

    def queue_move(self, move: Any) -> None:
        """Keep the move."""
        self.moves.append(move)

    def set_moving_state(self, duration: float) -> None:
        """Pollen's move_head calls it."""


def _deps(manager: FakeManager) -> ToolDependencies:
    return ToolDependencies(reachy_mini=FakeRobot(), movement_manager=manager)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(look_mod, "_holding", None)
    monkeypatch.setattr(vision_scene, "_looks_to_voice", 0)


def _seeing(monkeypatch: pytest.MonkeyPatch, looks: list[Look]) -> None:
    def new_look() -> Look:
        for earlier in looks:
            earlier.finish(None, superseded=True)
        looks.append(Look())
        return looks[-1]

    monkeypatch.setattr(look_mod, "personality_sees", lambda: True)
    monkeypatch.setattr(look_mod, "request_look", new_look)
    monkeypatch.setattr(look_mod, "current_scene", lambda: "In view: a chair (ahead).")


def test_the_registry_loads_the_extensions_move_head() -> None:
    """Pollen's name, our class: if Pollen renames MoveHead the import fails and this test says so."""
    # The modules as imported now: Pollen's loader tests re-import them.
    (loaded,) = importlib.import_module(core_tools.__name__)._load_enabled_tools(["move_head"], set())
    assert (loaded.__module__, loaded.__name__) == (look_mod.__name__, "MoveHead")
    assert [(c.__module__, c.__name__) for c in loaded.__mro__[1:2]] == [(PollenMoveHead.__module__, "MoveHead")]
    assert loaded.name == "move_head" and loaded.needs_response is False


@pytest.mark.asyncio
async def test_without_live_vision_or_with_head_tracking_it_is_pollens_move_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A personality that does not see, or head tracking on: one turn, Pollen's result, no hold and no look."""
    monkeypatch.setattr(look_mod, "personality_sees", lambda: False)
    manager = FakeManager()
    assert await MoveHead()(_deps(manager), direction="right") == {"status": "looking right"}
    assert len(manager.moves) == 1 and not isinstance(manager.moves[0], HoldMove)
    assert not take_look_follow_up()
    looks: list[Look] = []
    _seeing(monkeypatch, looks)
    manager = FakeManager(head_tracking=True)
    assert await MoveHead()(_deps(manager), direction="left") == {"status": "looking left"}
    assert len(manager.moves) == 1 and not looks


@pytest.mark.asyncio
async def test_a_look_holds_the_pose_and_reports_what_the_camera_sees_or_runs_out_of_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The turn, then a hold; the result waits for the look and gets one spoken reply.

    No still frame in time: the latest scene, marked as maybe incomplete.
    """
    looks: list[Look] = []
    _seeing(monkeypatch, looks)
    manager = FakeManager()
    call = asyncio.create_task(MoveHead()(_deps(manager), direction="right"))
    while len(manager.moves) < 2:
        await asyncio.sleep(0.01)
    turn, hold = manager.moves
    assert isinstance(hold, HoldMove)
    head, antennas, body_yaw = hold.evaluate(0.0)
    assert np.allclose(head, turn.target_head_pose) and body_yaw == 0.0
    looks[0].finish("In view: a person (ahead, looking at you).", complete=True)
    result = await call
    assert result == {"status": "looking right", "camera_sees": "In view: a person (ahead, looking at you)."}
    assert take_look_follow_up() and not take_look_follow_up(), "one spoken reply per look"

    monkeypatch.setattr(vision_scene, "LOOK_REACH_S", 0.05)
    late = await MoveHead()(_deps(FakeManager()), direction="up")
    assert late["camera_sees"] == "In view: a chair (ahead)." and late["note"].startswith("may be incomplete")


def test_a_look_counts_only_frames_grabbed_after_the_head_settled() -> None:
    """Frames before the pose, or within the settle time, do not count; two after it end the look."""
    clock = [10.0]
    look = Look(clock=lambda: clock[0])
    assert not look.due(10.0)
    look.at_pose()
    assert not look.seen(10.2, "too early")
    assert not look.seen(10.6, "one")
    assert look.seen(11.4, "In view: a cup (ahead).")
    assert look.complete and look.line == "In view: a cup (ahead)."
