"""Live vision's thread and the Vision page's methods, with a fake robot and a fake vision package."""

import json
import time
import threading
from typing import Any
from pathlib import Path
from dataclasses import field, dataclass
from collections.abc import Callable

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import reachy_mini_deeplit.deeplit_robotics.live_vision as live_vision
from reachy_mini_deeplit.deeplit_robotics import vision_scene
from reachy_mini_deeplit.deeplit_robotics.settings import DEEPLIT_ROBOTICS_SETTINGS_FILENAME, settings
from reachy_mini_deeplit.deeplit_robotics.vision_scene import seeing, current_scene
from reachy_mini_deeplit.deeplit_robotics.live_vision_routes import LOG_PATH, register_live_vision_methods


class FakeRobot:
    """A robot whose camera gives a black frame, or nothing."""

    T_head_cam = np.eye(4)

    def __init__(self, frames: bool = True) -> None:
        """Camera on or off."""
        self.frames = frames
        self.media = self

    def get_frame(self) -> Any:
        """Give a 720p frame, or None like a camera that gives nothing."""
        return np.zeros((720, 1280, 3), np.uint8) if self.frames else None

    def get_current_head_pose(self) -> Any:
        """Give the head at rest."""
        return np.eye(4)

    def get_current_joint_positions(self) -> tuple[list[float], list[float]]:
        """Give the body turned 0.5 rad."""
        return [0.5, 0, 0, 0, 0, 0, 0], [0, 0]


@dataclass
class Work:
    """Say what is due."""

    faces: bool
    yolo_size: int | None

    @property
    def any(self) -> bool:
        """Whether a frame is needed."""
        return self.faces or self.yolo_size is not None


@dataclass
class Update:
    """What LiveVision.run returns."""

    line: str
    yolo_size: int | None
    faces: int | None
    tracks: list[dict[str, object]] = field(default_factory=list)
    events: list[dict[str, object]] = field(default_factory=list)
    found: list[dict[str, object]] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)
    view: dict[str, float] = field(default_factory=lambda: {"yaw": 28.6, "pitch": 0.0, "width": 90.0, "height": 59.0})
    body_yaw: float = 28.6


class FakeEngine:
    """Faces every call, a yolo frame every other one; records what the thread passed."""

    def __init__(self) -> None:
        """No calls yet."""
        self.calls: list[dict[str, Any]] = []
        self.contexts: list[dict[str, object]] = []

    def context(self, **values: object) -> dict[str, object]:
        """Keep the context the thread built."""
        self.contexts.append(values)
        return values

    def due(self, now: float, context: Any = None) -> Work:
        """Say something is always due."""
        return Work(True, 640 if len(self.calls) % 2 == 0 else None)

    def run(
        self,
        work: Work,
        frame: Any,
        r_before: Any,
        r_after: Any,
        body_yaw: float,
        now: float,
        grab_seconds: float = 0.0,
    ) -> Update:
        """See a person."""
        self.calls.append({"shape": frame.shape, "body_yaw": body_yaw})
        events = [{"kind": "appeared", "id": 1, "label": "person", "where": "ahead"}] if len(self.calls) == 2 else []
        return Update(
            line="In view: a person (ahead).",
            yolo_size=work.yolo_size,
            faces=1,
            tracks=[{"id": 1, "label": "person", "state": "confirmed", "where": "ahead", "seen_s_ago": 0.0}],
            events=events,
            found=[{"label": "person", "score": 0.9, "yaw": 0.0, "pitch": 0.0}],
            timings_ms={"faces": 4.0, **({"yolo": 650.0} if work.yolo_size else {})},
        )


@pytest.fixture(autouse=True)
def _installed(monkeypatch: pytest.MonkeyPatch) -> None:
    # The vision package is private; these tests stand in for it.
    monkeypatch.setattr(live_vision, "INSTALLED", True)
    monkeypatch.setattr(live_vision, "lower_priority", lambda: None, raising=False)
    monkeypatch.setattr(live_vision, "TICK_S", 0.01)
    monkeypatch.setattr(live_vision, "PAUSE_S", 0.01)
    monkeypatch.setattr(live_vision, "FRAME_WAIT_S", 0.02)


def _feed(robot: FakeRobot, engine: Any, camera: Callable[[], bool] = lambda: True, idle_s: float = 0.0) -> Any:
    return live_vision.VisionFeed(
        robot,  # type: ignore[arg-type]
        camera_enabled=camera,
        seconds_since_activity=lambda: idle_s,
        app_stopping=lambda: False,
        engine_factory=lambda _robot: engine,
    )


def _wait(condition: Callable[[], bool], seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_the_thread_feeds_frames_and_reports_what_it_sees() -> None:
    """Frames with the body's yaw go to the vision; the page gets the line, tracks, counts and the log."""
    engine = FakeEngine()
    feed = _feed(FakeRobot(), engine)
    feed.start()
    _wait(lambda: len(engine.calls) >= 4)
    feed.stop()

    assert engine.calls[0] == {"shape": (720, 1280, 3), "body_yaw": pytest.approx(28.65, abs=0.01)}
    assert engine.contexts[0] == {"conversation": True, "look": False}
    status = feed.status()
    assert status["state"] == "off"
    assert status["line"] is None, "a stopped feed forgets what it saw"
    assert current_scene() is None and not seeing(), "a stopped feed gives the conversation nothing"
    assert status["yolo_frames"] >= 2 and status["face_frames"] >= 4
    assert set(status["median_ms"]) >= {"grab", "faces", "yolo_640"}
    lines = [json.loads(line) for line in feed.debug_log().splitlines()]
    assert lines[0]["found"] == [{"label": "person", "score": 0.9, "yaw": 0.0, "pitch": 0.0}]
    assert lines[0]["view"]["width"] == 90.0 and lines[0]["body_yaw"] == 28.6, "a log can be replayed"
    assert lines[1]["events"][0]["kind"] == "appeared"


def test_idle_and_running_states() -> None:
    """Without a word for a minute the robot is idle; while running the page sees the line."""
    engine = FakeEngine()
    feed = _feed(FakeRobot(), engine, idle_s=120.0)
    feed.start()
    _wait(lambda: feed.status()["state"] == "running")
    assert feed.status()["line"] == "In view: a person (ahead)."
    assert seeing() and current_scene() == "In view: a person (ahead).", "the conversation gets the line"
    feed.stop()
    assert engine.contexts[0] == {"conversation": False, "look": False}


def test_camera_switched_off_pauses_and_no_frames_says_so() -> None:
    """The camera switch pauses it; a camera that gives nothing is reported, not fatal."""
    paused = _feed(FakeRobot(), FakeEngine(), camera=lambda: False)
    paused.start()
    _wait(lambda: paused.status()["state"] == "camera_off")
    paused.stop()

    blind = _feed(FakeRobot(frames=False), FakeEngine())
    blind.start()
    _wait(lambda: blind.status()["state"] == "no_camera")
    blind.stop()


def test_a_model_that_fails_to_load_is_an_error_on_the_page() -> None:
    """The conversation never sees it: the thread ends and the page says why."""

    def broken(_robot: Any) -> Any:
        raise FileNotFoundError("model not found")

    feed = live_vision.VisionFeed(
        FakeRobot(),  # type: ignore[arg-type]
        camera_enabled=lambda: True,
        seconds_since_activity=lambda: 0.0,
        app_stopping=lambda: False,
        engine_factory=broken,
    )
    feed.start()
    _wait(lambda: feed.status()["state"] == "error")
    assert "model not found" in str(feed.status()["error"])


def test_the_app_stopping_ends_the_thread() -> None:
    """The thread watches the app's stop event, so it never outlives the app."""
    stopping = threading.Event()
    feed = live_vision.VisionFeed(
        FakeRobot(),  # type: ignore[arg-type]
        camera_enabled=lambda: True,
        seconds_since_activity=lambda: 0.0,
        app_stopping=stopping.is_set,
        engine_factory=lambda _robot: FakeEngine(),
    )
    feed.start()
    _wait(lambda: feed.status()["state"] == "running")
    stopping.set()
    _wait(lambda: feed._thread is not None and not feed._thread.is_alive())


def test_without_the_package_it_says_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The public source tree has no vision package: the switch cannot start anything."""
    monkeypatch.setattr(live_vision, "INSTALLED", False)
    feed = _feed(FakeRobot(), FakeEngine())
    feed.start()
    assert feed.status()["state"] == "not_installed" and feed._thread is None


class FakeRpc:
    """Collects registered methods."""

    def __init__(self) -> None:
        """Start empty."""
        self.methods: dict[str, Any] = {}

    def register(self, name: str, method: Any) -> None:
        """Keep the method by name."""
        self.methods[name] = method


@pytest.mark.asyncio
async def test_the_switch_is_saved_and_starts_and_stops_the_thread(tmp_path: Path) -> None:
    """live_vision.set_config saves the choice and starts or stops the thread; the log comes as JSON lines."""
    rpc = FakeRpc()
    engine = FakeEngine()
    feed = _feed(FakeRobot(), engine)
    app = FastAPI()
    refreshed: list[bool] = []

    async def refresh() -> bool:
        refreshed.append(True)
        return True

    register_live_vision_methods(
        rpc,  # type: ignore[arg-type]
        instance_path=tmp_path,
        feed=feed,
        settings_app=app,
        refresh_instructions=refresh,
    )
    assert (await rpc.methods["live_vision.config"]({}))["enabled"] is False

    turned_on = await rpc.methods["live_vision.set_config"]({"enabled": True})
    assert turned_on["enabled"] is True and settings.live_vision is True
    assert json.loads((tmp_path / DEEPLIT_ROBOTICS_SETTINGS_FILENAME).read_text())["live_vision"] is True
    _wait(lambda: len(engine.calls) >= 2)
    assert (await rpc.methods["live_vision.log"]({}))["jsonl"].count("\n") >= 2
    download = TestClient(app).get(LOG_PATH)
    assert download.status_code == 200 and download.text.count("\n") >= 2
    assert download.headers["content-disposition"].startswith('attachment; filename="live-vision-')

    glances_off = await rpc.methods["live_vision.set_config"]({"glances": False})
    assert glances_off["glances"] is False and settings.vision_glances is False and glances_off["enabled"] is True
    turned_off = await rpc.methods["live_vision.set_config"]({"enabled": False})
    assert turned_off["enabled"] is False and turned_off["state"] == "off"
    assert refreshed == [True, True], "the prompt follows the switch at once"


@pytest.mark.asyncio
async def test_a_saved_switch_starts_the_thread_with_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Live vision on at the last run is on again after a restart."""
    monkeypatch.setattr(settings, "live_vision", True)
    engine = FakeEngine()
    feed = _feed(FakeRobot(), engine)
    register_live_vision_methods(
        FakeRpc(),  # type: ignore[arg-type]
        instance_path=tmp_path,
        feed=feed,
        settings_app=None,
        refresh_instructions=lambda: _true(),
    )
    _wait(lambda: len(engine.calls) >= 1)
    feed.stop()


async def _true() -> bool:
    return True


def test_every_update_reaches_the_glances() -> None:
    """The feed hands each frame's result to on_update (the glancer)."""
    heard: list[Any] = []
    engine = FakeEngine()
    feed = live_vision.VisionFeed(
        FakeRobot(),  # type: ignore[arg-type]
        camera_enabled=lambda: True,
        seconds_since_activity=lambda: 0.0,
        app_stopping=lambda: False,
        engine_factory=lambda _robot: engine,
        on_update=heard.append,
    )
    feed.start()
    _wait(lambda: len(heard) >= 2)
    feed.stop()
    assert heard[1].events[0]["kind"] == "appeared"


def test_a_look_counts_two_still_frames_grabbed_after_the_pose(monkeypatch: pytest.MonkeyPatch) -> None:
    """move_head's look: frames at the new pose run as a look, and two yolo frames end it with what they saw."""
    monkeypatch.setattr(vision_scene, "LOOK_SETTLE_S", 0.0)
    engine = FakeEngine()
    feed = _feed(FakeRobot(), engine)
    assert feed.request_look() is None, "no look before the thread runs"
    feed.start()
    _wait(lambda: feed.status()["state"] == "running")
    look = feed.request_look()
    assert look is not None
    time.sleep(0.1)
    assert look.frames == 0, "frames before the head reaches the pose do not count"
    look.at_pose()
    assert look.wait()
    feed.stop()
    assert look.complete and look.line == "In view: a person (ahead)." and look.frames == 2
    assert {"conversation": True, "look": True} in engine.contexts


def test_a_new_look_or_a_stop_ends_the_one_pending() -> None:
    """The latest look wins; stopping Live vision ends a look without a picture."""
    feed = _feed(FakeRobot(), FakeEngine())
    feed.start()
    _wait(lambda: feed.status()["state"] == "running")
    first = feed.request_look()
    second = feed.request_look()
    assert first is not None and second is not None
    assert first.superseded and first.wait()
    feed.stop()
    assert second.wait() and not second.complete and second.line is None
