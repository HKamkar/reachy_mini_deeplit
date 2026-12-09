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
async def test_without_live_vision_it_is_pollens_move_head(monkeypatch: pytest.MonkeyPatch) -> None:
    """A personality that does not see: one turn, Pollen's result, no hold and no spoken follow-up."""
    monkeypatch.setattr(look_mod, "personality_sees", lambda: False)
    manager = FakeManager()
    assert await MoveHead()(_deps(manager), direction="right") == {"status": "looking right"}
    assert len(manager.moves) == 1 and not isinstance(manager.moves[0], HoldMove)
    assert not take_look_follow_up()


@pytest.mark.asyncio
async def test_head_tracking_keeps_pollens_move(monkeypatch: pytest.MonkeyPatch) -> None:
    """Head tracking owns the head: no hold, no look."""
    looks: list[Look] = []
    _seeing(monkeypatch, looks)
    manager = FakeManager(head_tracking=True)
    assert await MoveHead()(_deps(manager), direction="left") == {"status": "looking left"}
    assert len(manager.moves) == 1 and not looks


@pytest.mark.asyncio
async def test_a_look_holds_the_pose_and_reports_what_the_camera_sees(monkeypatch: pytest.MonkeyPatch) -> None:
    """The turn, then a hold; the result waits for the look and gets a spoken reply."""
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


@pytest.mark.asyncio
async def test_a_look_that_runs_out_of_time_says_it_may_be_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    """No still frame in time: the latest scene, marked as maybe incomplete."""
    monkeypatch.setattr(vision_scene, "LOOK_REACH_S", 0.05)
    _seeing(monkeypatch, [])
    result = await MoveHead()(_deps(FakeManager()), direction="up")
    assert result["camera_sees"] == "In view: a chair (ahead)."
    assert result["note"].startswith("may be incomplete")


@pytest.mark.asyncio
async def test_the_latest_look_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second move_head releases the first hold; the first result says it moved on, only the second is voiced."""
    looks: list[Look] = []
    _seeing(monkeypatch, looks)
    manager = FakeManager()
    first = asyncio.create_task(MoveHead()(_deps(manager), direction="left"))
    while len(manager.moves) < 2:
        await asyncio.sleep(0.01)
    second = asyncio.create_task(MoveHead()(_deps(manager), direction="right"))
    while len(manager.moves) < 4:
        await asyncio.sleep(0.01)
    assert manager.moves[1].duration == 0.0, "the first hold is released"
    looks[1].finish("Nothing in view.", complete=True)
    assert (await first)["note"].startswith("turned elsewhere")
    assert (await second)["camera_sees"] == "Nothing in view."
    assert take_look_follow_up() and not take_look_follow_up()


def test_a_hold_released_before_it_starts_never_marks_the_pose() -> None:
    """A hold that a later look replaced ends at once without telling its look the head is there."""
    marked: list[bool] = []
    hold = HoldMove(np.eye(4), lambda: marked.append(True))
    hold.release()
    hold.evaluate(0.0)
    assert hold.duration == 0.0 and not marked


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
