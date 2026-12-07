"""A scripted realtime server for the Deeplit Robotics handlers' tests, independent of Pollen's test helpers."""

import base64
import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from collections.abc import Callable, Iterable, Awaitable

import numpy as np
import pytest

import reachy_mini_deeplit.huggingface_realtime as hf_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.tools.core_tools import ToolDependencies


def event(event_type: str, **fields: Any) -> SimpleNamespace:
    """Return a server event with the fields the handlers read, defaulted to one user turn and one reply."""
    if event_type in ("response.created", "response.done"):
        fields.setdefault("response", response())
    if event_type.startswith("response.output_"):
        fields.setdefault("response_id", "reply-1")
        fields.setdefault("item_id", "reply-item-1")
        fields.setdefault("content_index", 0)
    if event_type.startswith("input_audio_buffer.") or event_type.startswith("conversation.item.input_audio"):
        fields.setdefault("item_id", "item-1")
    if event_type == "error":
        fields.setdefault("error", SimpleNamespace(code="", type="", message="refused", event_id=None))
    return SimpleNamespace(type=event_type, **fields)


def response(response_id: str = "reply-1", metadata: dict[str, str] | None = None) -> SimpleNamespace:
    """Return a response as response.created and response.done carry it."""
    return SimpleNamespace(id=response_id, metadata=metadata, status="completed")


def audio_delta(samples: np.ndarray, **fields: Any) -> SimpleNamespace:
    """Return a reply audio delta carrying ``samples``."""
    return event("response.output_audio.delta", delta=base64.b64encode(samples.tobytes()).decode(), **fields)


def tone(count: int, rate: int) -> np.ndarray:
    """Return ``count`` samples of a 440 Hz tone at ``rate``."""
    return (np.sin(np.arange(count) * 2 * np.pi * 440 / rate) * 8000).astype(np.int16)


Step = SimpleNamespace | Callable[[], Awaitable[None]]


class FakeConnection:
    """A realtime connection that plays a script: events, and steps run between them (microphone frames, ...)."""

    def __init__(self, script: Iterable[Step] = ()) -> None:
        """Record every call the handler makes."""
        self.script = list(script)
        self.session = SimpleNamespace(update=AsyncMock())
        self.conversation = SimpleNamespace(item=SimpleNamespace(create=AsyncMock(), truncate=AsyncMock()))
        self.response = SimpleNamespace(create=AsyncMock(), cancel=AsyncMock())
        self.input_audio_buffer = SimpleNamespace(append=AsyncMock())
        self.close = AsyncMock()

    async def __aenter__(self) -> "FakeConnection":
        """Open the connection."""
        return self

    async def __aexit__(self, *_args: Any) -> bool:
        """Close the connection."""
        return False

    def __aiter__(self) -> Any:
        """Play the script."""
        return self._play()

    async def _play(self) -> Any:
        for step in self.script:
            await asyncio.sleep(0)  # lets the handler's own tasks run, as a real socket does
            if callable(step):
                await step()
            else:
                yield step

    def sent_audio(self) -> bytes:
        """Return the microphone audio the handler sent."""
        return b"".join(
            base64.b64decode(call.kwargs["audio"]) for call in self.input_audio_buffer.append.await_args_list
        )


class FakeClient:
    """An AsyncOpenAI stand-in whose realtime.connect opens ``connection``."""

    def __init__(self, connection: FakeConnection) -> None:
        """Record the connect arguments."""
        self.connection = connection
        self.connect_kwargs: dict[str, Any] = {}
        self.realtime = SimpleNamespace(connect=self._connect)

    def _connect(self, **kwargs: Any) -> FakeConnection:
        self.connect_kwargs = kwargs
        return self.connection


def deps() -> ToolDependencies:
    """Return tool dependencies with a mocked robot."""
    return ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock())


def quiet_session(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    """Keep a session to the script: fixed instructions, no tools, no greeting, no local voice detector."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "Be brief.")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])
    monkeypatch.setattr(hf_mod, "get_session_greeting_prompt", lambda: "")
    monkeypatch.setattr(config, "LOCAL_VAD_ENABLED", False)
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())


def drain(handler: Any) -> list[Any]:
    """Return everything the handler queued for playback and the log, emptying the queue."""
    items = []
    while not handler.output_queue.empty():
        items.append(handler.output_queue.get_nowait())
    return items


class FakePrints:
    """Stands in for the voice-print service: hands out the given prints in order."""

    def __init__(self, *prints: np.ndarray | None, delay: float = 0.0, seconds: float = 2.0) -> None:
        """Answer each call with the next print (and ``seconds`` of speech) after ``delay`` seconds."""
        self.prints, self.delay, self.seconds = list(prints), delay, seconds
        self.sent: list[bytes] = []

    async def voiceprint(self, audio_wav: bytes) -> tuple[np.ndarray | None, float]:
        """Record the turn's audio and answer."""
        self.sent.append(audio_wav)
        await asyncio.sleep(self.delay)
        print_ = self.prints.pop(0)
        return print_, self.seconds if print_ is not None else 0.3


VOICE_A = np.array([1.0, 0.0, 0.0], dtype=np.float32)
VOICE_B = np.array([0.0, 1.0, 0.0], dtype=np.float32)


def fake_openai(connection: FakeConnection) -> tuple[Callable[..., FakeClient], list[dict[str, Any]]]:
    """Return an AsyncOpenAI stand-in opening ``connection``, and the keyword arguments of each client made."""
    made: list[dict[str, Any]] = []

    def build(**kwargs: Any) -> FakeClient:
        made.append(kwargs)
        return FakeClient(connection)

    return build, made


def transcripts(handler: Any) -> list[tuple[str, str, dict[str, str]]]:
    """Record the transcripts the handler shows: role, text and the extra fields (the speaker)."""
    shown: list[tuple[str, str, dict[str, str]]] = []
    handler.set_transcript_observer(lambda role, text, final, **extra: shown.append((role, text, extra)))
    return shown


def microphone(handler: Any, seconds: float) -> Callable[[], Awaitable[None]]:
    """Return a script step that sends ``seconds`` of 16 kHz microphone audio, 20 ms a frame."""

    async def send() -> None:
        for _ in range(int(seconds * 50)):
            await handler.receive((16000, tone(320, 16000)))

    return send


def pause(seconds: float = 0.02) -> Callable[[], Awaitable[None]]:
    """Return a script step that lets background work (a voice print, a save) finish."""

    async def wait() -> None:
        await asyncio.sleep(seconds)

    return wait
