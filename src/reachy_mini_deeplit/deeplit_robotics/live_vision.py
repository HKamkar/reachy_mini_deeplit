"""Live vision: Deeplit Robotics vision on the robot's own board, in one low-priority thread of the app.

The thread takes the SDK's camera frames with the head pose read just before and just after each grab, and gives
them to the vision package on its schedule (faces once a second, a yolo26n frame every 5 s in conversation, slower
when idle). Nothing leaves the robot and no pixel is kept. The package is private: the release adds it to the
private Space only, so a source tree without it shows Live vision as not installed.
"""

import json
import math
import time
import logging
import datetime
import threading
from typing import Any, Protocol
from collections import deque
from dataclasses import dataclass
from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from reachy_mini import ReachyMini
from reachy_mini.vision.face_detector import FaceDetector
from reachy_mini_deeplit.deeplit_robotics.vision_scene import Look, set_scene_source


try:
    from deeplit_vision.vision import LiveVision, lower_priority
    from deeplit_vision.detector import Detector, default_model_path
    from deeplit_vision.geometry import Camera

    INSTALLED = True
except ImportError:  # only the private Space carries the package
    INSTALLED = False


logger = logging.getLogger(__name__)

# No word from either side for this long: the robot is idle and looks less often.
CONVERSATION_IDLE_AFTER_S = 60.0
TICK_S = 0.1
# The daemon's local feed brings a frame every 100 ms and get_frame() waits only 20 ms.
FRAME_WAIT_S = 0.5
PAUSE_S = 0.5
CPU_WINDOW_S = 60.0
# The debug log: about 30 minutes of conversation (one face frame a second, one yolo frame every 5 s).
LOG_FRAMES = 2200
STOP_WAIT_S = 3.0
# A scene older than this is not offered to the conversation (the camera stalled, or the thread is stuck).
SCENE_FRESH_S = 30.0

Frame = NDArray[np.uint8]


class VisionEngine(Protocol):
    """What the thread needs from the vision package's ``LiveVision``."""

    def due(self, now: float, context: Any = None) -> Any:
        """Say what the next frame is for."""
        ...

    def context(self, **values: object) -> Any:
        """Build the schedule's context."""
        ...

    def run(
        self,
        work: Any,
        frame: Frame,
        r_before: NDArray[np.float64],
        r_after: NDArray[np.float64],
        body_yaw: float,
        now: float,
        grab_seconds: float = 0.0,
    ) -> Any:
        """Run what is due on one frame."""
        ...


def build_engine(robot: ReachyMini) -> VisionEngine:
    """Load yolo26n and the SDK's YuNet for the robot's camera."""
    camera = robot.media.camera
    if camera is None or camera.K is None:
        raise RuntimeError("the camera has no calibration")
    width, height = camera.resolution
    matrix = camera.K
    distortion = tuple(float(value) for value in camera.D) if camera.D is not None else ()
    intrinsics = Camera(
        matrix[0, 0] / width, matrix[1, 1] / height, matrix[0, 2] / width, matrix[1, 2] / height, distortion
    )
    engine: VisionEngine = LiveVision(Detector(default_model_path()), FaceDetector(), intrinsics)
    return engine


@dataclass
class _Stats:
    """Counts and timings since the thread started."""

    started: float
    frames: int = 0
    yolo_frames: int = 0
    face_frames: int = 0
    missed_frames: int = 0
    last_frame_at: float | None = None


class VisionFeed:
    """The thread that feeds the robot's camera to the vision; started and stopped with the page's switch."""

    def __init__(
        self,
        robot: ReachyMini,
        *,
        camera_enabled: Callable[[], bool],
        seconds_since_activity: Callable[[], float],
        app_stopping: Callable[[], bool],
        engine_factory: Callable[[ReachyMini], VisionEngine] = build_engine,
        on_update: Callable[[Any], None] | None = None,
    ) -> None:
        """Ready to start; nothing runs until ``start``. ``on_update`` hears every frame's result (the glances)."""
        self._robot = robot
        self._camera_enabled = camera_enabled
        self._seconds_since_activity = seconds_since_activity
        self._app_stopping = app_stopping
        self._engine_factory = engine_factory
        self._on_update = on_update
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "off" if INSTALLED else "not_installed"
        self._error: str | None = None
        self._latest: Any = None
        self._stats: _Stats | None = None
        self._cpu: deque[tuple[float, float]] = deque()
        self._timings: dict[str, deque[float]] = {}
        self._log: deque[dict[str, object]] = deque(maxlen=LOG_FRAMES)
        self._look: Look | None = None

    def start(self) -> None:
        """Start the thread, unless it runs already or the package is missing; it becomes the conversation's eyes."""
        if not INSTALLED:
            self._set_state("not_installed")
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="deeplit-live-vision")
            self._state, self._error = "starting", None
            self._thread.start()
        set_scene_source(self.scene, self.request_look)

    def stop(self) -> None:
        """Stop the thread and drop what it saw (the models go with it)."""
        set_scene_source(None)
        self._stop.set()
        with self._lock:
            look, self._look = self._look, None
        if look is not None:
            look.finish(None)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(STOP_WAIT_S)
            if thread.is_alive():
                logger.warning("Live vision did not stop within %.0f s; it stops after its current frame", STOP_WAIT_S)
        with self._lock:
            self._thread = None
            self._latest = None
            if INSTALLED:
                self._state = "off"

    def scene(self) -> str | None:
        """Return what the robot sees now as one line, or None when it is not looking or has seen nothing lately."""
        with self._lock:
            stats, latest = self._stats, self._latest
            if self._state != "running" or latest is None or stats is None or stats.last_frame_at is None:
                return None
            if time.monotonic() - stats.last_frame_at > SCENE_FRESH_S:
                return None
            line: str = latest.line
            return line

    def request_look(self) -> Look | None:
        """Start a look at the head's next pose (the latest one wins); None unless the thread is running."""
        with self._lock:
            if self._state != "running":
                return None
            earlier, self._look = self._look, Look()
            look = self._look
        if earlier is not None:
            earlier.finish(None, superseded=True)
        return look

    def _set_state(self, state: str, error: str | None = None) -> None:
        with self._lock:
            self._state, self._error = state, error

    def _stopping(self) -> bool:
        return self._stop.is_set() or self._app_stopping()

    def _run(self) -> None:
        lower_priority()
        try:
            engine = self._engine_factory(self._robot)
        except Exception as exc:  # a missing model or camera must not touch the conversation
            logger.exception("Live vision could not start")
            self._set_state("error", f"{type(exc).__name__}: {exc}")
            return
        with self._lock:
            self._stats = _Stats(started=time.monotonic())
            self._cpu.clear()
            self._timings.clear()
        logger.info("Live vision started")
        while not self._stopping():
            try:
                if not self._camera_enabled():
                    self._set_state("camera_off")
                    self._stop.wait(PAUSE_S)
                    continue
                self._step(engine)
            except Exception as exc:
                logger.exception("Live vision frame failed")
                self._set_state("error", f"{type(exc).__name__}: {exc}")
                self._stop.wait(PAUSE_S)
        logger.info("Live vision stopped")

    def _step(self, engine: VisionEngine) -> None:
        now = time.monotonic()
        self._cpu.append((now, time.thread_time()))
        while self._cpu and now - self._cpu[0][0] > CPU_WINDOW_S:
            self._cpu.popleft()
        conversation = self._seconds_since_activity() < CONVERSATION_IDLE_AFTER_S
        look = self._look
        looking = look is not None and look.due(now)
        work = engine.due(now, engine.context(conversation=conversation, look=looking))
        if not work.any:
            self._stop.wait(TICK_S)
            return
        r_before = self._camera_orientation()
        grabbed_at = time.monotonic()
        frame = self._grab()
        grab_seconds = time.monotonic() - grabbed_at
        r_after = self._camera_orientation()
        stats = self._stats
        if frame is None:
            if stats is not None:
                stats.missed_frames += 1
            self._set_state("no_camera")
            self._stop.wait(PAUSE_S)
            return
        body_yaw = math.degrees(self._robot.get_current_joint_positions()[0][0])
        update = engine.run(work, frame, r_before, r_after, body_yaw, time.monotonic(), grab_seconds=grab_seconds)
        self._record(update, grab_seconds)
        # Still frames only count: a frame grabbed while the head turned has no yolo result.
        if looking and look is not None and update.yolo_size is not None and look.seen(grabbed_at, update.line):
            with self._lock:
                if self._look is look:
                    self._look = None
        if self._on_update is not None:
            self._on_update(update)

    def _camera_orientation(self) -> NDArray[np.float64]:
        pose = self._robot.get_current_head_pose() @ self._robot.T_head_cam
        return np.asarray(pose[:3, :3], dtype=np.float64)

    def _grab(self) -> Frame | None:
        deadline = time.monotonic() + FRAME_WAIT_S
        while not self._stopping():
            frame: Frame | None = self._robot.media.get_frame()
            if frame is not None:
                return frame
            if time.monotonic() >= deadline:
                return None
        return None

    def _record(self, update: Any, grab_seconds: float) -> None:
        with self._lock:
            self._state, self._error = "running", None
            self._latest = update
            stats = self._stats
            if stats is not None:
                stats.frames += 1
                stats.yolo_frames += update.yolo_size is not None
                stats.face_frames += update.faces is not None
                stats.last_frame_at = time.monotonic()
            timings = {"grab": round(grab_seconds * 1000, 1), **update.timings_ms}
            if update.yolo_size is not None:
                timings[f"yolo_{update.yolo_size}"] = timings.pop("yolo", 0.0)
            for name, value in timings.items():
                self._timings.setdefault(name, deque(maxlen=50)).append(value)
            self._log.append(
                {
                    "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
                    "yolo_size": update.yolo_size,
                    "faces": update.faces,
                    "view": update.view,
                    "body_yaw": update.body_yaw,
                    "found": update.found,
                    "events": update.events,
                    "ms": timings,
                }
            )
        for event in update.events:
            logger.info("Live vision: %s %s (%s)", event["label"], event["kind"], event["where"])

    def status(self) -> dict[str, object]:
        """Say what the thread is doing and what it sees, for the page."""
        with self._lock:
            latest, stats = self._latest, self._stats
            cpu = self._cpu
            share = None
            if len(cpu) >= 2 and cpu[-1][0] > cpu[0][0]:
                share = round(100 * (cpu[-1][1] - cpu[0][1]) / (cpu[-1][0] - cpu[0][0]), 1)
            return {
                "installed": INSTALLED,
                "state": self._state,
                "error": self._error,
                "line": latest.line if latest is not None else None,
                "tracks": latest.tracks if latest is not None else [],
                "frames": stats.frames if stats else 0,
                "yolo_frames": stats.yolo_frames if stats else 0,
                "face_frames": stats.face_frames if stats else 0,
                "missed_frames": stats.missed_frames if stats else 0,
                "running_s": round(time.monotonic() - stats.started) if stats else 0,
                "cpu_percent": share,
                "median_ms": {name: round(float(np.median(values)), 1) for name, values in self._timings.items()},
                "log_frames": len(self._log),
                "view": _view_from_body(latest),
            }

    def debug_log(self) -> str:
        """Return the debug log as JSON lines: what was found each frame, as directions; no pixels."""
        with self._lock:
            return "".join(f"{json.dumps(entry)}\n" for entry in self._log)


def _view_from_body(update: Any) -> dict[str, float] | None:
    """Where the camera looked in the latest frame, seen from the robot's body (yaw: plus is left), for the map."""
    view = getattr(update, "view", None) if update is not None else None
    if not view:
        return None
    body = float(getattr(update, "body_yaw", 0.0))
    yaw = -((body - float(view["yaw"]) + 180.0) % 360.0 - 180.0)
    return {"yaw": round(yaw, 1), "pitch": float(view["pitch"]), "width": float(view["width"])}
