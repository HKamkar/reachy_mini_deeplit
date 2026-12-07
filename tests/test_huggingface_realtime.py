import json
import time
import base64
import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call

import numpy as np
import pytest

import reachy_mini_deeplit.conversation_handler as conv_mod
import reachy_mini_deeplit.huggingface_realtime as hf_mod
from reachy_mini_deeplit.config import (
    DEEPLIT_AVAILABLE_VOICES,
    config,
    get_default_voice,
    refresh_runtime_config_from_env,
)
from reachy_mini_deeplit.streaming import AdditionalOutputs
from reachy_mini_deeplit.profile_voices import write_profile_voice_override
from reachy_mini_deeplit.tools.move_head import MoveHead
from reachy_mini_deeplit.tools.core_tools import ToolDependencies
from reachy_mini_deeplit.tools.go_to_sleep import GoToSleep
from reachy_mini_deeplit.conversation_store import (
    FOLD_AT,
    KEEP_TURNS,
    Turn,
    append_turn,
    saved_turns,
    read_summary,
    recent_turns,
)
from reachy_mini_deeplit.conversation_handler import VADStatus
from reachy_mini_deeplit.huggingface_realtime import HuggingFaceRealtimeHandler
from reachy_mini_deeplit.tools.background_tool_manager import ToolState, ToolNotification


@pytest.fixture(autouse=True)
def _restore_selected_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the profile selected by apply_personality from leaking into other tests."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", config.REACHY_MINI_CUSTOM_PROFILE)
    monkeypatch.delenv("REACHY_MINI_CUSTOM_PROFILE", raising=False)


HF_DEFAULT_VOICE = get_default_voice()


@pytest.mark.asyncio
@pytest.mark.parametrize("local_stops_first", [False, True])
@pytest.mark.parametrize(
    "stop_type",
    ["input_audio_buffer.speech_stopped", "conversation.item.input_audio_transcription.completed", "error"],
)
async def test_local_and_server_vad_keep_listening_until_both_stop(
    monkeypatch: pytest.MonkeyPatch, local_stops_first: bool, stop_type: str
) -> None:
    """Neither detector's stop event can release the other's active listening state."""
    movement_manager = MagicMock()
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=movement_manager))
    detector = MagicMock()
    detector.process.side_effect = [True, False]
    handler._local_vad = detector
    handler._clear_queue = AsyncMock()
    connection = MagicMock()
    connection.session.update = AsyncMock()
    connection.input_audio_buffer.append = AsyncMock()
    microphone = np.full((512, 2), [16384, 0], dtype=np.int16)

    async def event_stream():
        await handler.receive((16000, microphone))
        movement_manager.set_listening.assert_called_once_with(True)
        handler._clear_queue.assert_not_called()
        yield _FakeEvent("input_audio_buffer.speech_started")
        if local_stops_first:
            await handler.receive((16000, microphone))
            movement_manager.set_listening.assert_called_once_with(True)
        yield _FakeEvent(stop_type, transcript="", error=_FakeEvent("error", code="input_audio_buffer_commit_empty"))
        if not local_stops_first:
            movement_manager.set_listening.assert_called_once_with(True)
            await handler.receive((16000, microphone))
        assert movement_manager.set_listening.call_args_list == [call(True), call(False)]

    connection.__aiter__.side_effect = event_stream
    handler.client = MagicMock()
    handler.client.realtime.connect.return_value.__aenter__.return_value = connection
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])
    monkeypatch.setattr(handler, "_send_startup_greeting_prompt", AsyncMock())
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())

    await handler._run_realtime_session()

    assert movement_manager.set_listening.call_args_list == [call(True), call(False)]
    handler._clear_queue.assert_called_once()
    connection.input_audio_buffer.append.assert_has_awaits(
        [call(audio=base64.b64encode(microphone[:, 0].tobytes()).decode("utf-8"))] * 2
    )
    detector.reset.assert_called_once()
    assert handler.connection is None


@pytest.mark.asyncio
@pytest.mark.parametrize("server_speech", [False, True])
async def test_local_vad_timeout_preserves_server_vote(monkeypatch: pytest.MonkeyPatch, server_speech: bool) -> None:
    """Missing microphone frames expire only the local listening vote."""
    movement_manager = MagicMock()
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=movement_manager))
    detector = MagicMock()
    detector.process.return_value = True
    handler._local_vad = detector
    handler._set_listening(server=server_speech)
    await handler.receive((16000, np.zeros(512, dtype=np.int16)))
    assert handler._local_speech_timeout is not None
    await asyncio.sleep(0.55)
    assert movement_manager.set_listening.call_args == call(server_speech)
    detector.process.return_value = False
    handler._local_audio_at = time.monotonic() - 1.0
    await handler.receive((16000, np.zeros(512, dtype=np.int16)))
    detector.reset.assert_called_once()
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())
    await handler.shutdown()
    assert movement_manager.set_listening.call_args == call(False)


@pytest.mark.asyncio
async def test_local_vad_failure_keeps_sending_audio_and_server_listening(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Inference failure removes the local vote without breaking server audio or listening."""
    movement_manager = MagicMock()
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=movement_manager))
    handler.connection = AsyncMock()
    detector = MagicMock()
    detector.process.side_effect = [True, RuntimeError("model failure")]
    handler._local_vad = detector
    microphone = np.zeros(512, dtype=np.int16)
    await handler.receive((16000, microphone))
    handler._set_listening(server=True)
    await handler.receive((16000, microphone))
    await handler.receive((16000, microphone))
    movement_manager.set_listening.assert_called_once_with(True)
    assert handler.connection.input_audio_buffer.append.await_count == 3
    assert "Local VAD failed" in caplog.text
    assert handler._local_vad is None
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())
    await handler.shutdown()
    assert movement_manager.set_listening.call_args == call(False)


@pytest.mark.asyncio
async def test_receive_sends_audio_before_local_vad() -> None:
    """Server audio never waits for local inference."""
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.connection = AsyncMock()
    handler._local_vad = MagicMock()
    handler._local_vad.process.side_effect = lambda *_args, **_kwargs: (
        handler.connection.input_audio_buffer.append.await_count == 1
    )
    await handler.receive((16000, np.zeros(512, dtype=np.int16)))
    assert handler._local_speech
    handler._local_speech_timeout.cancel()


@pytest.mark.asyncio
async def test_stuck_audio_send_drops_the_dead_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """A send that cannot drain aborts the socket instead of hanging the mic loop."""
    monkeypatch.setattr(hf_mod, "AUDIO_SEND_TIMEOUT_S", 0.01)
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    async def never_drains(**_kwargs: Any) -> None:
        await asyncio.Event().wait()

    connection = MagicMock()
    connection.input_audio_buffer.append = never_drains
    handler.connection = connection

    # Bounded here too, so a regression fails instead of hanging the suite.
    await asyncio.wait_for(handler.receive((16000, np.zeros(512, dtype=np.int16))), timeout=2.0)

    connection._connection.transport.abort.assert_called_once()


@pytest.mark.asyncio
async def test_unavailable_local_vad_does_not_prevent_startup(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A model load failure leaves the server conversation available."""
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    monkeypatch.setattr(config, "LOCAL_VAD_ENABLED", True)
    monkeypatch.setattr(hf_mod, "SileroVAD", MagicMock(side_effect=OSError("missing model")))
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock())
    session = AsyncMock()
    monkeypatch.setattr(handler, "_run_realtime_session", session)
    await handler.start_up()
    session.assert_awaited_once()
    assert "Local VAD unavailable" in caplog.text


@pytest.mark.asyncio
async def test_server_session_exit_clears_active_listening(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disconnect releases both votes and cancels any microphone timeout."""
    movement_manager = MagicMock()
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=movement_manager))
    detector = MagicMock()
    detector.process.return_value = True
    handler._local_vad = detector
    await handler.receive((16000, np.zeros(512, dtype=np.int16)))
    timeout = handler._local_speech_timeout
    handler.client = _make_fake_realtime_client(events=(_FakeEvent("input_audio_buffer.speech_started"),))
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])
    monkeypatch.setattr(handler, "_send_startup_greeting_prompt", AsyncMock())
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())
    await handler._run_realtime_session()
    assert movement_manager.set_listening.call_args_list == [call(True), call(False)]
    detector.reset.assert_called_once()
    assert timeout is not None and timeout.cancelled()


@pytest.mark.asyncio
async def test_local_vad_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Server-only configuration does not load a local model."""
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    monkeypatch.setattr(config, "LOCAL_VAD_ENABLED", False)
    load_model = MagicMock()
    monkeypatch.setattr(hf_mod, "SileroVAD", load_model)
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock())
    monkeypatch.setattr(handler, "_run_realtime_session", AsyncMock())
    await handler.start_up()
    load_model.assert_not_called()


class _FakeEvent:
    """A minimal realtime event: a `type` plus arbitrary attributes."""

    def __init__(self, event_type: str, **fields: Any) -> None:
        """Store the event type and any extra attributes."""
        self.type = event_type
        if event_type in ("response.created", "response.done"):
            fields.setdefault("response", SimpleNamespace(id="response-1", metadata=None))
        if event_type.startswith("response.output_audio"):
            fields.setdefault("response_id", "response-1")
            fields.setdefault("item_id", "reply-item-1")
            fields.setdefault("content_index", 0)
        self.__dict__.update(fields)


def _make_fake_realtime_client(
    *,
    events: tuple[_FakeEvent, ...] = (),
    captured_update: dict[str, Any] | None = None,
    captured_connect: dict[str, Any] | None = None,
) -> Any:
    """Build a fake AsyncOpenAI-shaped client whose realtime session yields `events`.

    When given, `captured_update`/`captured_connect` record the kwargs passed to
    `session.update(...)` / `realtime.connect(...)`.
    """

    class FakeSession:
        async def update(self, **kwargs: Any) -> None:
            if captured_update is not None:
                captured_update.update(kwargs)

    class FakeNoop:
        async def append(self, **_kw: Any) -> None:
            pass

        async def create(self, **_kw: Any) -> None:
            pass

        async def cancel(self, **_kw: Any) -> None:
            pass

    class FakeConversation:
        item = FakeNoop()

    class FakeConn:
        session = FakeSession()
        input_audio_buffer = FakeNoop()
        conversation = FakeConversation()
        response = FakeNoop()

        def __init__(self) -> None:
            self._events = iter(events)

        async def __aenter__(self) -> "FakeConn":
            return self

        async def __aexit__(self, *_args: Any) -> bool:
            return False

        async def close(self) -> None:
            pass

        def __aiter__(self) -> "FakeConn":
            return self

        async def __anext__(self) -> _FakeEvent:
            try:
                return next(self._events)
            except StopIteration:
                raise StopAsyncIteration

    class FakeRealtime:
        def connect(self, **kwargs: Any) -> FakeConn:
            if captured_connect is not None:
                captured_connect.update(kwargs)
            return FakeConn()

    class FakeClient:
        realtime = FakeRealtime()

    return FakeClient()


def _fake_openai_client(captured_kwargs: dict[str, Any]) -> type:
    """Return a fake AsyncOpenAI class that records its constructor kwargs."""

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.update(kwargs)

    return FakeClient


def _fake_allocator(
    connect_url: str,
    posts: list[tuple[str, dict[str, str] | None, dict[str, str] | None]],
) -> type:
    """Return a fake httpx.AsyncClient that records allocator requests."""

    class FakeResponse:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, str]:
            return {"session_id": "session-123", "connect_url": connect_url}

    class FakeAsyncClient:
        def __init__(self, **_kw: Any) -> None:
            pass

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, *_a: Any) -> bool:
            return False

        async def post(
            self,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, str] | None = None,
        ) -> FakeResponse:
            posts.append((url, headers, json))
            return FakeResponse()

    return FakeAsyncClient


def _plain_handler() -> HuggingFaceRealtimeHandler:
    return HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))


def _session_handler(monkeypatch: Any, events: tuple[_FakeEvent, ...]) -> HuggingFaceRealtimeHandler:
    """Build a handler wired to a fake realtime client yielding `events`, ready to run a session."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: default)
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])
    monkeypatch.setattr(hf_mod, "get_session_greeting_prompt", lambda: "")
    handler = _plain_handler()
    handler.client = _make_fake_realtime_client(events=events)
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())
    return handler


def _drain(handler: HuggingFaceRealtimeHandler) -> list[Any]:
    items: list[Any] = []
    while not handler.output_queue.empty():
        items.append(handler.output_queue.get_nowait())
    return items


def _messages(items: list[Any]) -> list[dict[str, Any]]:
    return [item.args[0] for item in items if isinstance(item, AdditionalOutputs)]


@pytest.mark.asyncio
async def test_partial_transcription_appends_incremental_deltas(monkeypatch: Any) -> None:
    """Partial transcription deltas for one item should accumulate in arrival order."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Aiden")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.client = _make_fake_realtime_client(
        events=(
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-1", delta="Hey how are"),
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-1", delta=" you"),
        )
    )
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())

    await handler._run_realtime_session()

    assert handler.input_transcript_chunks_by_item.item_id == "item-1"
    assert handler.input_transcript_chunks_by_item.deltas == ["Hey how are", " you"]
    assert "".join(handler.input_transcript_chunks_by_item.deltas) == "Hey how are you"


@pytest.mark.asyncio
async def test_partial_transcription_resets_on_new_item_id(monkeypatch: Any) -> None:
    """A new item_id should drop fragments from the previous item."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Aiden")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.client = _make_fake_realtime_client(
        events=(
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-1", delta="old"),
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-2", delta="new"),
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-2", delta=" fragment"),
        )
    )
    monkeypatch.setattr(type(handler.tool_manager), "start_up", MagicMock())
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())

    await handler._run_realtime_session()

    assert handler.input_transcript_chunks_by_item.item_id == "item-2"
    assert handler.input_transcript_chunks_by_item.deltas == ["new", " fragment"]


@pytest.mark.asyncio
async def test_emit_skips_idle_signal_while_response_active(monkeypatch: Any) -> None:
    """Idle tools should not trigger while a response is still active."""
    movement_manager = MagicMock()
    movement_manager.is_idle.return_value = True
    deps = ToolDependencies(reachy_mini=MagicMock(), movement_manager=movement_manager)
    handler = HuggingFaceRealtimeHandler(deps)
    handler.last_activity_time = time.monotonic() - (handler.IDLE_BEHAVIOR_THRESHOLD_S + 10.0)
    handler._response_done_event.clear()

    send_idle_signal = AsyncMock()
    monkeypatch.setattr(handler, "send_idle_signal", send_idle_signal)
    monkeypatch.setattr(conv_mod, "wait_for_item", AsyncMock(return_value=None))

    result = await handler.emit()

    assert result is None
    send_idle_signal.assert_not_awaited()


@pytest.mark.asyncio
async def test_parallel_tool_calls_trigger_single_response(monkeypatch: Any) -> None:
    """Parallel tool calls in one turn should yield one response, not one per completed tool."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Aiden")
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.connection = AsyncMock()
    handler.output_queue = asyncio.Queue()
    monkeypatch.setattr(handler, "_wait_for_response_done_before_tool_result", AsyncMock(return_value=True))
    create = AsyncMock()
    monkeypatch.setattr(handler, "_safe_response_create", create)

    handler._in_flight_tool_calls = {"call_a", "call_b"}

    def _completed(call_id: str) -> ToolNotification:
        return ToolNotification(
            id=call_id,
            tool_name="test__parallel_probe",
            is_idle_tool_call=False,
            status=ToolState.COMPLETED,
            result={"ok": True},
        )

    await handler._handle_tool_result(_completed("call_a"))
    assert create.await_count == 0

    await handler._handle_tool_result(_completed("call_b"))
    assert create.await_count == 1


def test_handler_ignores_unsupported_hf_profile_voice(monkeypatch: Any) -> None:
    """Unsupported profile voices should not be sent to the Hugging Face backend."""
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "cedar")

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    assert handler.get_current_voice() == HF_DEFAULT_VOICE
    session = handler._get_session_config([])
    assert session["audio"]["output"]["voice"] == HF_DEFAULT_VOICE


def test_handler_normalizes_hf_voice_case(monkeypatch: Any) -> None:
    """Lowercase Hugging Face speaker names should resolve to the curated UI value."""
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "serena")

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    assert handler.get_current_voice() == "Serena"


@pytest.mark.parametrize("raw_language", [None, "", " \t "])
@pytest.mark.asyncio
async def test_run_realtime_session_uses_default_voice_for_lb_allocated_sessions(
    monkeypatch: pytest.MonkeyPatch, raw_language: str | None
) -> None:
    """Use the backend default speaker when no profile voice is selected for the hf LB."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: default)
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])
    if raw_language is None:
        monkeypatch.delenv("REALTIME_TRANSCRIPTION_LANGUAGE", raising=False)
    else:
        monkeypatch.setenv("REALTIME_TRANSCRIPTION_LANGUAGE", raw_language)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "stale")
    refresh_runtime_config_from_env()
    monkeypatch.setattr(config, "HF_REALTIME_SESSION_URL", "https://lb.example.test/session")

    captured_update: dict[str, Any] = {}
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.client = _make_fake_realtime_client(captured_update=captured_update)

    await handler._run_realtime_session()

    session = captured_update["session"]
    # HF at 16 kHz passes None so the backend uses its optimal default (16 kHz).
    assert session["audio"]["input"]["format"]["rate"] is None
    assert session["audio"]["output"]["format"]["rate"] is None
    assert session["audio"]["input"]["transcription"]["language"] == "auto"
    assert session["audio"]["output"]["voice"] == HF_DEFAULT_VOICE


@pytest.mark.parametrize("language", ["auto", "en", "zh"])
def test_huggingface_session_uses_configured_transcription_language(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    """Hugging Face realtime sessions should forward the configured transcription language."""
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", language)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    session = handler._get_session_config([])

    assert session["audio"]["input"]["transcription"]["language"] == language


@pytest.mark.parametrize(
    "profile, expected_language, expected_rule",
    [
        ("mad_scientist_assistant", "fr", "Speak only French, starting with your first greeting"),
        ("sorry_bro", "en", "Speak only English, starting with your first greeting"),
        ("chess_coach", "auto", None),
    ],
)
def test_huggingface_session_speaks_the_language_saved_for_its_profile(
    monkeypatch: pytest.MonkeyPatch, profile: str, expected_language: str, expected_rule: str | None
) -> None:
    """The backend only forces speech in and out, so the instructions carry the language to the greeting."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", profile)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "en")
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {"mad_scientist_assistant": "fr", "chess_coach": "auto"})
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    session = handler._get_session_config([])

    assert session["audio"]["input"]["transcription"]["language"] == expected_language
    if expected_rule is None:
        assert "Speak only" not in session["instructions"]
    else:
        assert expected_rule in session["instructions"]


@pytest.mark.asyncio
async def test_run_realtime_session_passes_allocated_session_query(monkeypatch: Any) -> None:
    """Hugging Face sessions must forward the allocated session token to the websocket connect call."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: default)
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [])

    captured_connect: dict[str, Any] = {}
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.client = _make_fake_realtime_client(captured_connect=captured_connect)
    handler._realtime_connect_query = {"session_token": "abc123"}

    await handler._run_realtime_session()

    assert "model" not in captured_connect
    assert captured_connect["extra_query"] == {"session_token": "abc123"}


@pytest.mark.parametrize(("hf_token", "expected_api_key"), [(None, "DUMMY"), ("hf-secret", "hf-secret")])
@pytest.mark.asyncio
async def test_build_realtime_client_local_uses_explicit_hf_token_only(
    monkeypatch: Any,
    hf_token: str | None,
    expected_api_key: str,
) -> None:
    """Local websocket mode must never forward cached Hugging Face credentials."""
    client_kwargs: dict[str, Any] = {}

    def _no_allocator(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("session allocator should not be called in direct websocket mode")

    monkeypatch.setattr(hf_mod, "AsyncOpenAI", _fake_openai_client(client_kwargs))
    monkeypatch.setattr(hf_mod.httpx, "AsyncClient", _no_allocator)
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "local")
    monkeypatch.setattr(config, "HF_REALTIME_SESSION_URL", "https://lb.example.test/session")
    monkeypatch.setattr(config, "HF_TOKEN", hf_token)
    monkeypatch.setattr(hf_mod, "get_token", lambda: "hf-cached")
    monkeypatch.setattr(
        config,
        "HF_REALTIME_WS_URL",
        "ws://127.0.0.1:8765/v1/realtime?session_token=abc123&model=ignored-by-sdk",
    )

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    client = await handler._build_realtime_client()

    assert client is not None
    assert client_kwargs["api_key"] == expected_api_key
    assert client_kwargs["base_url"] == "http://127.0.0.1:8765/v1"
    assert client_kwargs["websocket_base_url"] == "ws://127.0.0.1:8765/v1"
    assert handler._realtime_connect_query == {"session_token": "abc123"}


@pytest.mark.parametrize(
    (
        "hf_token",
        "cached_token",
        "hardware_id",
        "status_error",
        "expected_header",
        "expected_api_key",
        "expected_payload",
    ),
    [
        (
            "hf-secret",
            "hf-cached",
            "0123456789abcdef",
            None,
            {
                "User-Agent": "reachy-mini-conversation-app",
                "X-Reachy-Mini-Authorization": "Bearer hf-secret",
            },
            "hf-secret",
            {"hardware_id": "0123456789abcdef"},
        ),
        (
            None,
            "hf-cached",
            None,
            None,
            {
                "User-Agent": "reachy-mini-conversation-app",
                "X-Reachy-Mini-Authorization": "Bearer hf-cached",
            },
            "hf-cached",
            {},
        ),
        (None, None, None, None, {"User-Agent": "reachy-mini-conversation-app"}, "DUMMY", {}),
        (
            None,
            None,
            None,
            TimeoutError("status unavailable"),
            {"User-Agent": "reachy-mini-conversation-app"},
            "DUMMY",
            {},
        ),
    ],
)
@pytest.mark.asyncio
async def test_build_realtime_client_deployed_resolves_hf_token(
    monkeypatch: Any,
    caplog: pytest.LogCaptureFixture,
    hf_token: str | None,
    cached_token: str | None,
    hardware_id: str | None,
    status_error: Exception | None,
    expected_header: dict[str, str],
    expected_api_key: str,
    expected_payload: dict[str, str],
) -> None:
    """Deployed allocation reports available credentials and robot identity."""
    client_kwargs: dict[str, Any] = {}
    posts: list[tuple[str, dict[str, str] | None, dict[str, str] | None]] = []
    connect_url = "wss://hf.example.test/v1/realtime?session_token=allocated"
    monkeypatch.setattr(hf_mod, "AsyncOpenAI", _fake_openai_client(client_kwargs))
    monkeypatch.setattr(hf_mod.httpx, "AsyncClient", _fake_allocator(connect_url, posts))
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    monkeypatch.setattr(config, "HF_REALTIME_SESSION_URL", "https://lb.example.test/session")
    # A stale local URL must be ignored in deployed mode.
    monkeypatch.setattr(config, "HF_REALTIME_WS_URL", "ws://127.0.0.1:8765/v1/realtime")
    monkeypatch.setattr(config, "HF_TOKEN", hf_token)
    monkeypatch.setattr(hf_mod, "get_token", lambda: cached_token)

    reachy_mini = MagicMock()
    reachy_mini.client.get_status.return_value.hardware_id = hardware_id
    if status_error:
        reachy_mini.client.get_status.side_effect = status_error
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=reachy_mini, movement_manager=MagicMock()))

    client = await handler._build_realtime_client()

    assert client is not None
    assert posts == [("https://lb.example.test/session", expected_header, expected_payload)]
    reachy_mini.client.get_status.assert_called_once_with(wait=False)
    if status_error:
        assert "Daemon status unavailable for realtime session allocation" in caplog.text
    assert client_kwargs["api_key"] == expected_api_key
    assert client_kwargs["base_url"] == "https://hf.example.test/v1"
    assert client_kwargs["websocket_base_url"] == "wss://hf.example.test/v1"
    assert handler._realtime_connect_query == {"session_token": "allocated"}


@pytest.mark.asyncio
async def test_apply_personality_uses_selected_voice_for_lb_allocated_sessions(monkeypatch: Any) -> None:
    """Live personality updates should honor the selected Qwen CustomVoice speaker."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "new instructions")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Serena")
    monkeypatch.setattr(config, "HF_REALTIME_SESSION_URL", "https://lb.example.test/session")

    captured_update: dict[str, Any] = {}

    class FakeSession:
        async def update(self, **kwargs: Any) -> None:
            captured_update.update(kwargs)

    class FakeConnection:
        session = FakeSession()

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.connection = FakeConnection()
    monkeypatch.setattr(handler, "_restart_session", AsyncMock(return_value=None))

    result = await handler.apply_personality("mars_rover")

    assert "restarted realtime session" in result.lower()
    session = captured_update["session"]
    assert session["instructions"] == "new instructions"
    assert session["audio"]["output"]["voice"] == "Serena"


@pytest.mark.asyncio
async def test_apply_personality_rearms_the_greeting_for_the_new_personality(monkeypatch: Any) -> None:
    """An accessory swaps personality on a live handler, and the new one introduces itself."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "new instructions")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Serena")

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    monkeypatch.setattr(handler, "_restart_session", AsyncMock(return_value=None))
    handler._startup_greeting_sent = True

    await handler.apply_personality("mars_rover")

    assert handler._startup_greeting_sent is False


@pytest.mark.asyncio
async def test_apply_personality_leaves_the_greeting_alone_when_it_fails(monkeypatch: Any) -> None:
    """A personality that could not be resolved must not make the current one greet again."""
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "new instructions")

    def fail_tool_reload(*, force: bool = False) -> None:
        raise RuntimeError("tool reload failed")

    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", fail_tool_reload)
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler._startup_greeting_sent = True

    await handler.apply_personality("broken")

    assert handler._startup_greeting_sent is True


@pytest.mark.asyncio
async def test_apply_personality_restores_profile_when_tools_fail(monkeypatch: Any) -> None:
    """A failed tool reload should leave the previous profile selected."""
    selected_profiles: list[str | None] = []

    def select_profile(profile: str | None) -> None:
        selected_profiles.append(profile)
        config.REACHY_MINI_CUSTOM_PROFILE = profile

    def fail_tool_reload(*, force: bool = False) -> None:
        raise RuntimeError("tool reload failed")

    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "default")
    monkeypatch.setattr(hf_mod, "set_custom_profile", select_profile)
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "new instructions")
    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", fail_tool_reload)
    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))

    result = await handler.apply_personality("broken")

    assert result == "Failed to apply personality: tool reload failed"
    assert config.REACHY_MINI_CUSTOM_PROFILE == "default"
    assert selected_profiles == ["broken", "default"]


@pytest.mark.asyncio
async def test_change_voice_updates_live_hf_session_without_restart(monkeypatch: Any) -> None:
    """Changing Hugging Face voice should update the active session in place."""
    captured_update: dict[str, Any] = {}

    class FakeSession:
        async def update(self, **kwargs: Any) -> None:
            captured_update.update(kwargs)

    class FakeConnection:
        session = FakeSession()

    handler = HuggingFaceRealtimeHandler(ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock()))
    handler.connection = FakeConnection()
    restart = AsyncMock(return_value=None)
    monkeypatch.setattr(handler, "_restart_session", restart)

    result = await handler.change_voice("Serena")

    assert result == "Voice changed to Serena."
    assert handler.get_current_voice() == "Serena"
    restart.assert_not_awaited()
    session = captured_update["session"]
    assert session["audio"]["output"]["voice"] == "Serena"


@pytest.mark.asyncio
async def test_run_session_decodes_audio_delta(monkeypatch: Any) -> None:
    """An audio delta is base64-decoded and enqueued as an (rate, int16) frame."""
    pcm = np.array([1, 2, 3, 4], dtype=np.int16)
    delta = base64.b64encode(pcm.tobytes()).decode("utf-8")
    handler = _session_handler(monkeypatch, (_FakeEvent("response.output_audio.delta", delta=delta),))

    await handler._run_realtime_session()

    frames = [item for item in _drain(handler) if isinstance(item, tuple)]
    assert len(frames) == 1
    rate, array = frames[0]
    assert rate == handler.SAMPLE_RATE
    np.testing.assert_array_equal(array.reshape(-1), pcm)


@pytest.mark.asyncio
async def test_run_session_emits_completed_transcript(monkeypatch: Any) -> None:
    """A non-empty completed transcript is enqueued as a user message and stops listening."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started"),
            _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="Hello there"),
        ),
    )

    await handler._run_realtime_session()

    assert {"role": "user", "content": "Hello there"} in _messages(_drain(handler))
    handler.deps.movement_manager.set_listening.assert_any_call(False)


@pytest.mark.asyncio
async def test_run_session_observes_user_partial_transcript(monkeypatch: Any) -> None:
    """The debounced user partial reaches the transcript observer as a non-final transcript."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-1", delta="Hey how"),
            _FakeEvent("conversation.item.input_audio_transcription.delta", item_id="item-1", delta=" are you"),
        ),
    )
    handler.partial_debounce_delay = 0
    transcripts: list[tuple[str, str, bool]] = []
    handler.set_transcript_observer(lambda role, text, final: transcripts.append((role, text, final)))

    await handler._run_realtime_session()
    assert handler.partial_transcript_task is not None
    await handler.partial_transcript_task

    assert transcripts == [("user", "Hey how are you", False)]


@pytest.mark.asyncio
async def test_run_session_observes_server_turn_latency(monkeypatch: Any) -> None:
    """response.done turn-latency metadata reaches the latency observer in ms; absent or malformed metadata is skipped."""
    turn_latency = json.dumps(
        {
            "version": 2,
            "vad_decision_s": 0.0302,
            "smart_status": "complete",
            "stt_s": 0.2104,
            "llm_s": 0.48,
            "tts_ttfa_s": 0.1,
            "e2e_s": None,
            "hold_s": None,
            "status": "cancelled",
        }
    )

    def response_done(metadata: dict[str, str] | None) -> _FakeEvent:
        return _FakeEvent("response.done", response=SimpleNamespace(id="response-1", metadata=metadata))

    handler = _session_handler(
        monkeypatch,
        (
            response_done({"speech_to_speech.turn_latency": turn_latency}),
            response_done(None),
            response_done({"speech_to_speech.turn_latency": "not json"}),
            response_done({"speech_to_speech.turn_latency": '{"stt_s": NaN, "status": "completed"}'}),
        ),
    )
    latencies: list[dict[str, int | str | None]] = []
    handler.set_latency_observer(latencies.append)

    await handler._run_realtime_session()

    missing_stages = dict.fromkeys(["vad_decision_ms", "stt_ms", "llm_ms", "tts_ttfa_ms", "e2e_ms", "hold_ms"])
    assert latencies == [
        {
            "vad_decision_ms": 30,
            "stt_ms": 210,
            "llm_ms": 480,
            "tts_ttfa_ms": 100,
            "e2e_ms": None,
            "hold_ms": None,
            "smart_status": "complete",
            "status": "cancelled",
        },
        {**missing_stages, "smart_status": None, "status": "completed"},
    ]


@pytest.mark.asyncio
async def test_run_session_skips_empty_completed_transcript(monkeypatch: Any) -> None:
    """An empty completed transcript is ignored but still stops listening."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started"),
            _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="   "),
        ),
    )

    await handler._run_realtime_session()

    assert [msg for msg in _messages(_drain(handler)) if msg.get("role") == "user"] == []
    handler.deps.movement_manager.set_listening.assert_any_call(False)


@pytest.mark.asyncio
async def test_run_session_generic_error_is_surfaced(monkeypatch: Any) -> None:
    """A generic realtime error is forwarded to the UI as an assistant message."""
    handler = _session_handler(
        monkeypatch,
        (_FakeEvent("error", error=SimpleNamespace(message="bad", code="server_error")),),
    )

    await handler._run_realtime_session()

    assert {"role": "assistant", "content": "[error] bad"} in _messages(_drain(handler))


@pytest.mark.asyncio
async def test_run_session_commit_empty_error_is_internal(monkeypatch: Any) -> None:
    """A commit-empty error stops listening and is not surfaced to the UI."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started"),
            _FakeEvent("error", error=SimpleNamespace(message="empty", code="input_audio_buffer_commit_empty")),
        ),
    )

    await handler._run_realtime_session()

    assert _messages(_drain(handler)) == []
    handler.deps.movement_manager.set_listening.assert_any_call(False)


@pytest.mark.asyncio
async def test_run_session_active_response_error_flags_rejection(monkeypatch: Any) -> None:
    """A duplicate-response error is recorded for the sender worker, not surfaced."""
    handler = _session_handler(
        monkeypatch,
        (_FakeEvent("error", error=SimpleNamespace(message="x", code="conversation_already_has_active_response")),),
    )

    await handler._run_realtime_session()

    assert handler._last_response_rejected is True
    assert _messages(_drain(handler)) == []


@pytest.mark.asyncio
async def test_run_session_dispatches_valid_tool_call(monkeypatch: Any) -> None:
    """A valid function call starts a background tool and announces it."""
    handler = _session_handler(
        monkeypatch,
        (_FakeEvent("response.function_call_arguments.done", name="dance", arguments="{}", call_id="c1"),),
    )
    start_tool = AsyncMock(return_value=SimpleNamespace(tool_id="dance-1"))
    monkeypatch.setattr(type(handler.tool_manager), "start_tool", start_tool)

    await handler._run_realtime_session()

    start_tool.assert_awaited_once()
    assert any("Used tool dance" in msg["content"] for msg in _messages(_drain(handler)))


@pytest.mark.asyncio
async def test_run_session_ignores_invalid_tool_call(monkeypatch: Any) -> None:
    """A function call with a non-string name is ignored."""
    handler = _session_handler(
        monkeypatch,
        (_FakeEvent("response.function_call_arguments.done", name=None, arguments="{}", call_id="c1"),),
    )
    start_tool = AsyncMock()
    monkeypatch.setattr(type(handler.tool_manager), "start_tool", start_tool)

    await handler._run_realtime_session()

    start_tool.assert_not_awaited()
    assert not any("Used tool" in msg["content"] for msg in _messages(_drain(handler)))


def test_sanitize_tool_result_strips_camera_image() -> None:
    """Camera results drop the raw image bytes and flag that an image was attached."""
    sanitized = HuggingFaceRealtimeHandler._sanitize_tool_result_for_model("camera", {"b64_im": "x", "seen": "cat"})
    assert sanitized == {"seen": "cat", "image_attached": True}


def test_sanitize_tool_result_passthrough_for_non_camera() -> None:
    """Non-camera results are returned unchanged."""
    result = {"status": "ok"}
    assert HuggingFaceRealtimeHandler._sanitize_tool_result_for_model("dance", result) == result


class _FakeConnection:
    def __init__(self) -> None:
        self.conversation = SimpleNamespace(item=SimpleNamespace(create=AsyncMock()))


@pytest.mark.asyncio
async def test_handle_tool_result_error_is_reported_and_prompts_response() -> None:
    """A failed tool reports its error to the UI and requests a spoken follow-up."""
    handler = _plain_handler()
    handler.connection = _FakeConnection()
    note = ToolNotification(id="c1", tool_name="dance", is_idle_tool_call=False, status=ToolState.FAILED, error="boom")

    await handler._handle_tool_result(note)

    assert {"role": "assistant", "content": json.dumps({"error": "boom"})} in _messages(_drain(handler))
    assert not handler._pending_responses.empty()
    handler.connection.conversation.item.create.assert_awaited()


@pytest.mark.asyncio
async def test_handle_tool_result_no_connection_is_dropped() -> None:
    """With no connection the tool result is dropped without enqueuing anything."""
    handler = _plain_handler()
    handler.connection = None
    note = ToolNotification(
        id="c1", tool_name="dance", is_idle_tool_call=False, status=ToolState.COMPLETED, result={"ok": 1}
    )

    await handler._handle_tool_result(note)

    assert handler.output_queue.empty()


@pytest.mark.asyncio
async def test_handle_tool_result_missing_result_reports_error() -> None:
    """A tool that returns neither result nor error is reported as a failure."""
    handler = _plain_handler()
    handler.connection = _FakeConnection()
    note = ToolNotification(id="c1", tool_name="dance", is_idle_tool_call=False, status=ToolState.COMPLETED)

    await handler._handle_tool_result(note)

    expected = json.dumps({"error": "No result returned from tool execution"})
    assert {"role": "assistant", "content": expected} in _messages(_drain(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "robot_spoke", "follow_ups"),
    [("move_head", False, 1), ("move_head", True, 0), ("go_to_sleep", False, 0)],
)
async def test_move_made_without_a_word_gets_one_spoken_follow_up(
    monkeypatch: Any, tool_name: str, robot_spoke: bool, follow_ups: int
) -> None:
    """A move the model made without a word is answered once a turn; sleep stays silent, as do turns with words."""
    monkeypatch.setattr(hf_mod.core_tools, "get_tools", lambda: {"move_head": MoveHead(), "go_to_sleep": GoToSleep()})
    handler = _plain_handler()
    handler.connection = _FakeConnection()
    handler._response_done_event.set()
    handler._turn_user_done_at = time.perf_counter()
    handler._turn_first_audio_at = time.perf_counter() if robot_spoke else None

    for call_id in ("c1", "c2"):
        await handler._handle_tool_result(
            ToolNotification(
                id=call_id, tool_name=tool_name, is_idle_tool_call=False, status=ToolState.COMPLETED, result={"ok": 1}
            )
        )

    assert handler._pending_responses.qsize() == follow_ups


@pytest.mark.asyncio
async def test_wait_for_response_done_returns_true_when_set() -> None:
    """The tool-result gate passes immediately when no response is active."""
    handler = _plain_handler()
    handler._response_done_event.set()
    assert await handler._wait_for_response_done_before_tool_result() is True


@pytest.mark.asyncio
async def test_wait_for_response_done_times_out(monkeypatch: Any) -> None:
    """The tool-result gate fails when the active response never finishes."""
    monkeypatch.setattr(hf_mod, "_RESPONSE_DONE_TIMEOUT", 0.01)
    handler = _plain_handler()
    handler._response_done_event.clear()
    assert await handler._wait_for_response_done_before_tool_result() is False


@pytest.mark.asyncio
async def test_emit_debounced_partial_emits_current_snapshot() -> None:
    """A partial transcript is emitted when it is still the latest fragment sequence."""
    handler = _plain_handler()
    handler.partial_debounce_delay = 0
    handler.input_transcript_chunks_by_item.item_id = "item-1"
    handler.input_transcript_chunks_by_item.deltas = ["hi"]

    await handler._emit_debounced_partial("hi", "item-1", 0)

    assert {"role": "user_partial", "content": "hi"} in _messages(_drain(handler))


@pytest.mark.asyncio
async def test_emit_debounced_partial_skips_stale_snapshot() -> None:
    """A partial transcript is dropped once a newer delta has arrived."""
    handler = _plain_handler()
    handler.partial_debounce_delay = 0
    handler.input_transcript_chunks_by_item.item_id = "item-1"
    handler.input_transcript_chunks_by_item.deltas = ["hi", "hi there"]

    await handler._emit_debounced_partial("hi", "item-1", 0)

    assert handler.output_queue.empty()


@pytest.mark.asyncio
async def test_emit_runs_idle_behavior_when_due(monkeypatch: Any) -> None:
    """Emit runs the idle behavior once the idle thresholds are exceeded and the robot is idle."""
    handler = _plain_handler()
    handler.last_activity_time = time.monotonic() - (handler.IDLE_BEHAVIOR_THRESHOLD_S + 10.0)
    handler.last_idle_behavior_time = handler.last_activity_time
    handler.deps.movement_manager.is_idle.return_value = True
    handler._response_done_event.set()
    send_idle_signal = AsyncMock()
    monkeypatch.setattr(handler, "send_idle_signal", send_idle_signal)
    monkeypatch.setattr(conv_mod, "wait_for_item", AsyncMock(return_value=None))

    before = time.monotonic()
    await handler.emit()

    send_idle_signal.assert_awaited_once()
    assert handler.last_idle_behavior_time >= before


@pytest.mark.asyncio
async def test_emit_keeps_idle_timer_when_idle_behavior_fails(monkeypatch: Any) -> None:
    """A failing idle behavior returns None and does not advance the idle-behavior timer."""
    handler = _plain_handler()
    handler.last_activity_time = time.monotonic() - (handler.IDLE_BEHAVIOR_THRESHOLD_S + 10.0)
    handler.last_idle_behavior_time = handler.last_activity_time
    handler.deps.movement_manager.is_idle.return_value = True
    handler._response_done_event.set()
    monkeypatch.setattr(handler, "send_idle_signal", AsyncMock(side_effect=RuntimeError("closed")))

    previous = handler.last_idle_behavior_time
    result = await handler.emit()

    assert result is None
    assert handler.last_idle_behavior_time == previous


def test_mark_activity_swallows_observer_errors() -> None:
    """The activity observer is notified, and a raising observer is ignored."""
    handler = _plain_handler()
    seen: list[str] = []
    handler.set_activity_observer(seen.append)
    handler._mark_activity("user_speech_started")
    assert seen == ["user_speech_started"]

    def _raise(_reason: str) -> None:
        raise RuntimeError("observer boom")

    handler.set_activity_observer(_raise)
    handler._mark_activity("later")  # must not raise


@pytest.mark.asyncio
async def test_send_idle_signal_noop_without_connection(monkeypatch: Any) -> None:
    """No idle tool runs when there is no active connection."""
    handler = _plain_handler()
    handler.connection = None
    start_idle = AsyncMock()
    monkeypatch.setattr(conv_mod, "start_idle_tool_call", start_idle)

    await handler.send_idle_signal(200.0)

    start_idle.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_idle_signal_dispatches_idle_tool(monkeypatch: Any) -> None:
    """With an active connection the locally selected idle tool is dispatched."""
    handler = _plain_handler()
    handler.connection = _FakeConnection()
    monkeypatch.setattr(conv_mod, "get_tool_specs", lambda: [{"name": "dance"}])
    start_idle = AsyncMock()
    monkeypatch.setattr(conv_mod, "start_idle_tool_call", start_idle)

    await handler.send_idle_signal(200.0)

    start_idle.assert_awaited_once()


@pytest.mark.asyncio
async def test_receive_without_connection_is_dropped() -> None:
    """A frame received before the connection opens is dropped."""
    handler = _plain_handler()
    handler.connection = None
    await handler.receive((16000, np.zeros(4, dtype=np.int16)))  # must not raise


@pytest.mark.asyncio
async def test_receive_ignores_empty_frame() -> None:
    """An empty audio frame is not forwarded to the realtime buffer."""
    handler = _plain_handler()
    append = AsyncMock()
    handler.connection = SimpleNamespace(input_audio_buffer=SimpleNamespace(append=append))
    await handler.receive((16000, np.array([], dtype=np.int16)))
    append.assert_not_awaited()


@pytest.mark.asyncio
async def test_receive_downmixes_stereo_and_forwards() -> None:
    """A stereo frame is reduced to mono and appended to the realtime buffer."""
    handler = _plain_handler()
    append = AsyncMock()
    handler.connection = SimpleNamespace(input_audio_buffer=SimpleNamespace(append=append))
    stereo = np.array([[1, 10], [2, 20], [3, 30], [4, 40]], dtype=np.int16)
    await handler.receive((16000, stereo))
    append.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_session_speech_started_clears_queue_and_listens(monkeypatch: Any) -> None:
    """User speech start clears the playback queue and enters listening mode."""
    handler = _session_handler(monkeypatch, (_FakeEvent("input_audio_buffer.speech_started"),))
    clear_queue = AsyncMock()
    handler._clear_queue = clear_queue

    await handler._run_realtime_session()

    clear_queue.assert_called_once()
    handler.deps.movement_manager.set_listening.assert_any_call(True)


@pytest.mark.asyncio
async def test_run_session_response_lifecycle_toggles_done_event(monkeypatch: Any) -> None:
    """response.created clears the done gate and response.done sets it again."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.done", response=SimpleNamespace(id="response-1", metadata=None)),
        ),
    )

    await handler._run_realtime_session()

    assert handler._response_done_event.is_set()
    handler.deps.movement_manager.set_speaking.assert_any_call(True)
    handler.deps.movement_manager.set_speaking.assert_any_call(False)


@pytest.mark.asyncio
async def test_applying_a_personality_drops_the_manual_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """A voice picked from Settings must not follow you into the next personality."""
    handler = _plain_handler()
    monkeypatch.setattr(hf_mod, "get_session_instructions", lambda _instance_path=None: "test")
    monkeypatch.setattr(hf_mod, "get_session_voice", lambda default=HF_DEFAULT_VOICE: "Serena")
    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", lambda **_kwargs: None)
    handler._voice_override = "Dylan"

    await handler.apply_personality("sorry_bro")

    assert handler._voice_override is None
    assert handler.get_current_voice() == "Serena"


@pytest.mark.asyncio
async def test_swapping_personality_and_back_restores_the_picked_voice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Taking an accessory off must bring back the voice its personality was given."""
    monkeypatch.setattr(config, "INSTANCE_PATH", tmp_path)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "hype_bot")
    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", lambda **_kwargs: None)
    write_profile_voice_override("hype_bot", "Serena", tmp_path)
    handler = _plain_handler()

    await handler.apply_personality("captain_circuit")
    assert handler.get_current_voice() == "Eric"

    await handler.apply_personality("hype_bot")
    assert handler.get_current_voice() == "Serena"


@pytest.mark.asyncio
async def test_a_failed_personality_apply_keeps_the_manual_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing changed, so the voice the user picked is still in effect."""
    handler = _plain_handler()

    def _boom(_instance_path: Any = None) -> str:
        raise RuntimeError("profile unreadable")

    monkeypatch.setattr(hf_mod, "get_session_instructions", _boom)
    handler._voice_override = "Dylan"

    status = await handler.apply_personality("sorry_bro")

    assert "Failed to apply personality" in status
    assert handler._voice_override == "Dylan"


@pytest.mark.asyncio
async def test_local_barge_in_only_ducks_until_server_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sustained local speech ducks playback reversibly, never cancels on its own, and only ducks while playing."""
    monkeypatch.setattr(config, "LOCAL_BARGE_IN_ENABLED", True)
    handler = _plain_handler()
    detector = MagicMock()
    detector.process.return_value = True
    detector.barge_in_candidate = True
    handler._local_vad = detector
    handler._audio_response_id = handler._active_response_id = "response"
    handler.playback_until = time.monotonic() + 10
    handler._clear_queue = AsyncMock()
    connection = MagicMock()
    connection.response.cancel = AsyncMock()
    connection.input_audio_buffer.append = AsyncMock()
    handler.connection = connection
    microphone = np.zeros(512, dtype=np.int16)
    for _ in range(30):
        await handler.receive((16000, microphone))
    assert handler.playback_gain == 0.25
    detector.barge_in_candidate = False
    await handler.receive((16000, microphone))
    assert handler.playback_gain == 1.0
    connection.response.cancel.assert_not_awaited()
    handler._clear_queue.assert_not_awaited()
    assert connection.input_audio_buffer.append.await_count == 31

    detector.barge_in_candidate = True
    handler.paced_playback = False  # barge-in disabled
    await handler.receive((16000, microphone))
    assert handler.playback_gain == 1.0
    handler.paced_playback = True
    handler.playback_until = 0.0  # nothing left to play
    await handler.receive((16000, microphone))
    assert handler.playback_gain == 1.0
    await handler.shutdown()


@pytest.mark.asyncio
async def test_server_interrupt_discards_late_audio_but_allows_next_response(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audio arriving after interruption cannot restart the old response."""
    delta = base64.b64encode(np.ones(512, dtype=np.int16).tobytes()).decode()
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio.delta", delta=delta),
            _FakeEvent("input_audio_buffer.speech_started"),
            _FakeEvent("response.output_audio.delta", delta=delta),
            _FakeEvent("response.done"),
            _FakeEvent("response.created", response=SimpleNamespace(id="response-2")),
            _FakeEvent("response.output_audio.delta", response_id="response-2", delta=delta),
            _FakeEvent("response.output_audio.delta", response_id="response-1", delta=delta),
            _FakeEvent("response.output_audio.done", response_id="response-1"),
            _FakeEvent("response.output_audio_transcript.done", response_id="response-1", transcript="stale"),
            _FakeEvent("response.done", response=SimpleNamespace(id="response-1")),
        ),
    )
    handler._clear_queue = AsyncMock()
    await handler._run_realtime_session()
    outputs = _drain(handler)
    frames = [item for item in outputs if isinstance(item, tuple)]
    assert len(frames) == 2
    assert not _messages(outputs)
    handler._clear_queue.assert_awaited_once()
    assert not handler._response_done_event.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_fails", [False, True])
async def test_interrupt_cancels_response_and_always_flushes(
    caplog: pytest.LogCaptureFixture, cancel_fails: bool
) -> None:
    """The stop RPC cancels generation and discards its audio; a lost cancel still stops playback."""
    handler = _plain_handler()
    handler._audio_response_id = handler._active_response_id = "response-1"
    handler._clear_queue = AsyncMock()
    handler.connection = MagicMock()
    handler.connection.response.cancel = AsyncMock(side_effect=OSError("disconnected") if cancel_fails else None)
    await handler.interrupt()
    handler.connection.response.cancel.assert_awaited_once_with(response_id="response-1")
    handler._clear_queue.assert_awaited_once()
    assert "response-1" in handler._discarded_response_ids
    assert ("Failed to cancel" in caplog.text) is cancel_fails


@pytest.mark.asyncio
async def test_debug_vad_reports_probability_and_barge_in_without_extra_inference(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Debug reports are throttled without delaying state transitions or adding inference."""
    monkeypatch.setattr(config, "LOCAL_BARGE_IN_ENABLED", True)
    handler = _plain_handler()
    detector = MagicMock()
    detector.process.return_value = True
    detector.speech_probability = 0.8
    detector.barge_in_candidate = False
    handler._local_vad = detector
    handler._audio_response_id = "response"
    handler.playback_until = 1000.0
    handler._clear_queue = AsyncMock()
    statuses: list[VADStatus] = []
    handler.set_vad_observer(statuses.append)
    clock = [100.0]
    monkeypatch.setattr(hf_mod, "time", SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 123.0))
    caplog.set_level(logging.DEBUG, logger=hf_mod.__name__)
    previous_activity = handler.last_activity_time
    frame = (16000, np.zeros(512, dtype=np.int16))

    await handler.receive(frame)
    assert statuses[-1]["probability"] == 0.8
    assert statuses[-1]["local_speech"] and statuses[-1]["listening"]
    assert not statuses[-1]["server_speech"]
    assert statuses[-1]["timestamp"] == 123.0
    assert len(statuses) == 1
    await handler.receive(frame)
    assert len(statuses) == 1
    clock[0] += 0.2
    await handler.receive(frame)
    assert len(statuses) == 2
    handler._set_listening(server=True)
    assert statuses[-1]["server_speech"]
    assert handler.last_activity_time == previous_activity

    detector.barge_in_candidate = True
    await handler.receive(frame)
    assert statuses[-1]["barge_in_candidate"]
    assert statuses[-1]["playback_gain"] == 0.25
    detector.barge_in_candidate = False
    await handler.receive(frame)
    assert not statuses[-1]["barge_in_candidate"]
    assert statuses[-1]["playback_gain"] == 1.0
    assert detector.process.call_count == 5

    caplog.set_level(logging.WARNING, logger=hf_mod.__name__)
    previous_reports = len(statuses)
    handler._set_listening(server=False)
    assert len(statuses) == previous_reports
    handler._reset_listening()


@pytest.mark.asyncio
async def test_finish_speaking_waits_for_the_response_and_its_audio_and_ignores_interruptions() -> None:
    """A pending sleep lets the goodbye be generated and played, whatever the microphone hears."""
    handler = _plain_handler()
    handler._clear_queue = AsyncMock()
    connection = MagicMock()
    connection.response.cancel = AsyncMock()
    connection.input_audio_buffer.append = AsyncMock()
    handler.connection = connection
    handler._audio_response_id = handler._active_response_id = "response"
    handler._response_done_event.clear()  # the response calling go_to_sleep is still streaming
    handler.playback_pending_frames = 1

    waiting = asyncio.create_task(handler.finish_speaking(timeout=2))
    await asyncio.sleep(0.02)
    assert not waiting.done()

    await handler.receive((16000, np.zeros(512, dtype=np.int16)))
    connection.input_audio_buffer.append.assert_not_awaited()
    await handler.interrupt()
    connection.response.cancel.assert_not_awaited()
    handler._clear_queue.assert_not_awaited()

    handler._response_done_event.set()
    await asyncio.sleep(0.1)
    assert not waiting.done()  # generated, but the last frame is still queued

    handler.playback_pending_frames = 0
    handler.playback_until = time.monotonic() + 0.15
    await asyncio.sleep(0.07)
    assert not waiting.done()  # submitted, but still coming out of the speaker
    await asyncio.wait_for(waiting, timeout=1)
    assert time.monotonic() >= handler.playback_until
    await handler.shutdown()


@pytest.mark.asyncio
async def test_finish_speaking_gives_up_after_the_timeout() -> None:
    """A response that never completes must not keep the robot awake forever."""
    handler = _plain_handler()
    handler._response_done_event.clear()
    await asyncio.wait_for(handler.finish_speaking(timeout=0.05), timeout=1)
    handler._response_done_event.set()
    handler.playback_pending_frames = 1
    await asyncio.wait_for(handler.finish_speaking(timeout=0.1), timeout=1)
    await handler.shutdown()


async def _settle_gestures(handler: HuggingFaceRealtimeHandler) -> None:
    """Let gesture matches finish and their due timers fire; a fixed short sleep is flaky on Windows' coarse clock."""
    if handler._gesture_task is not None:
        await asyncio.wait([handler._gesture_task], timeout=1.0)
    await asyncio.sleep(0.05)


def _gesture_handler(monkeypatch: Any, events: Any) -> tuple[HuggingFaceRealtimeHandler, SimpleNamespace]:
    """Build a session handler whose gesture library matches every sentence to one two-second move."""
    monkeypatch.setattr(hf_mod.config, "GESTURES_ENABLED", True)
    monkeypatch.setattr(hf_mod.config, "GESTURES_LEVEL", "when_sure")
    handler = _session_handler(monkeypatch, events)
    handler._clear_queue = AsyncMock()
    move = SimpleNamespace(duration=2.0, emotion_name="success1")
    handler._gestures = MagicMock()
    handler._gestures.match.return_value = move
    return handler, move


@pytest.mark.asyncio
async def test_reply_sentence_plays_one_gesture_at_a_time(monkeypatch: Any) -> None:
    """A reply sentence starts its gesture at once; the next sentence does not stack another on top."""
    handler, move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.delta", delta="We did it!"),
            _FakeEvent("response.output_audio_transcript.delta", delta="That's amazing."),
        ),
    )

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.match.assert_called_once_with("We did it!", "say")
    handler.deps.movement_manager.play_gesture.assert_called_once_with(move)


@pytest.mark.asyncio
async def test_gestures_switched_off_in_the_settings_stop_at_once(monkeypatch: Any) -> None:
    """The settings switch is read for every sentence, so a loaded model plays nothing once it is turned off."""
    handler, _move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.delta", delta="We did it!"),
        ),
    )
    monkeypatch.setattr(hf_mod.config, "GESTURES_ENABLED", False)

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.match.assert_not_called()
    handler.deps.movement_manager.play_gesture.assert_not_called()


@pytest.mark.asyncio
async def test_reply_gesture_waits_for_queued_audio_and_is_dropped_on_interrupt(monkeypatch: Any) -> None:
    """A sentence's gesture is held until the audio ahead of it has played, and never plays once interrupted."""
    one_second_of_audio = base64.b64encode(np.zeros(HuggingFaceRealtimeHandler.SAMPLE_RATE, dtype=np.int16).tobytes())
    handler, _move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio.delta", delta=one_second_of_audio.decode()),
            _FakeEvent("response.output_audio_transcript.delta", delta="We did it!"),
        ),
    )

    await handler._run_realtime_session()
    await _settle_gestures(handler)
    delay = handler._pending_gesture.when() - asyncio.get_running_loop().time()
    assert delay == pytest.approx(1.0, abs=0.2)

    await handler.interrupt()
    await asyncio.sleep(0.01)

    assert handler._pending_gesture.cancelled()
    handler.deps.movement_manager.cancel_gesture.assert_called_once()
    handler.deps.movement_manager.play_gesture.assert_not_called()


@pytest.mark.asyncio
async def test_reply_that_calls_a_tool_gets_no_gesture(monkeypatch: Any) -> None:
    """A tool call stops the reply's gesture and keeps its later sentences from starting another."""
    handler, _move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.delta", delta="Sure, watch this!"),
            _FakeEvent(
                "response.function_call_arguments.done",
                name="dance",
                arguments="{}",
                call_id="call-1",
                response_id="response-1",
            ),
            _FakeEvent("response.output_audio_transcript.delta", delta="Here we go!"),
        ),
    )
    monkeypatch.setattr(type(handler.tool_manager), "start_tool", AsyncMock())

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.match.assert_not_called()
    handler.deps.movement_manager.cancel_gesture.assert_called_once()
    handler.deps.movement_manager.play_gesture.assert_not_called()


@pytest.mark.asyncio
async def test_user_transcript_plays_a_reaction(monkeypatch: Any) -> None:
    """The finished user transcript is matched against reactions and its move is queued."""
    handler, move = _gesture_handler(
        monkeypatch,
        (_FakeEvent("conversation.item.input_audio_transcription.completed", transcript="My dog died yesterday."),),
    )

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.match.assert_called_once_with("My dog died yesterday.", "react")
    handler.deps.movement_manager.play_gesture.assert_called_once_with(move)


@pytest.mark.asyncio
async def test_reply_sentence_waits_for_the_users_sentence_to_be_matched(monkeypatch: Any) -> None:
    """The reply's text arrives while the user's sentence is still being matched; it is matched next, not dropped."""
    handler, move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="I'm playing chess."),
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.delta", delta="Good luck, I hope you win!"),
        ),
    )
    handler._gestures.match.side_effect = lambda _text, kind: None if kind == "react" else move

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    assert handler._gestures.match.call_args_list == [
        call("I'm playing chess.", "react"),
        call("Good luck, I hope you win!", "say"),
    ]
    handler.deps.movement_manager.play_gesture.assert_called_once_with(move)


def _user_turn_then_reply() -> tuple[_FakeEvent, ...]:
    return (
        _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="I won my chess game!"),
        _FakeEvent("response.created"),
        _FakeEvent("response.output_audio_transcript.delta", delta="Congratulations, that's wonderful!"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("level, reply_follows", [("when_sure", False), ("every_sentence", True)])
async def test_confident_reply_gesture_follows_the_reaction_only_at_every_sentence(
    monkeypatch: Any, level: str, reply_follows: bool
) -> None:
    """When both the user's turn and the reply call for a gesture, "every_sentence" plays both, one after the other."""
    handler, reaction = _gesture_handler(monkeypatch, _user_turn_then_reply())
    monkeypatch.setattr(hf_mod.config, "GESTURES_LEVEL", level)
    reply_move = SimpleNamespace(duration=2.0, emotion_name="success2")
    handler._gestures.match.side_effect = lambda _text, kind: reaction if kind == "react" else reply_move

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler.deps.movement_manager.play_gesture.assert_called_once_with(reaction)
    assert handler._gestures.match.call_count == (2 if reply_follows else 1)
    pending_in = handler._pending_gesture.when() - asyncio.get_running_loop().time()
    if reply_follows:
        assert pending_in == pytest.approx(reaction.duration + hf_mod._GESTURE_GAP_S, abs=0.2)
    else:
        assert pending_in <= 0
    handler._gestures.calm_move.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("user_got_a_reaction", [False, True])
async def test_every_sentence_fills_plain_sentences_with_a_calm_move_unless_the_user_got_one(
    monkeypatch: Any, user_got_a_reaction: bool
) -> None:
    """A reply sentence the model gives no gesture gets a calm move, but not when the user's turn already got one."""
    handler, reaction = _gesture_handler(monkeypatch, _user_turn_then_reply())
    monkeypatch.setattr(hf_mod.config, "GESTURES_LEVEL", "every_sentence")
    calm = SimpleNamespace(duration=2.0, emotion_name="understanding2")
    handler._gestures.calm_move.return_value = calm
    handler._gestures.match.side_effect = lambda _text, kind: (
        reaction if kind == "react" and user_got_a_reaction else None
    )

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    played = [args.args[0] for args in handler.deps.movement_manager.play_gesture.call_args_list]
    assert played == ([reaction] if user_got_a_reaction else [calm])


@pytest.mark.asyncio
async def test_user_turns_never_get_a_calm_move(monkeypatch: Any) -> None:
    """Calm moves are for the robot's own sentences; a plain user turn still gets nothing."""
    handler, _move = _gesture_handler(
        monkeypatch,
        (_FakeEvent("conversation.item.input_audio_transcription.completed", transcript="What time is it?"),),
    )
    monkeypatch.setattr(hf_mod.config, "GESTURES_LEVEL", "every_sentence")
    handler._gestures.match.return_value = None

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.calm_move.assert_not_called()
    handler.deps.movement_manager.play_gesture.assert_not_called()


@pytest.mark.asyncio
async def test_gestures_resume_after_a_tool_call_cancels_one(monkeypatch: Any) -> None:
    """A tool call drops the gesture being matched, and the next user sentence still gets its reaction."""
    handler, move = _gesture_handler(
        monkeypatch,
        (
            _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="Show me a dance."),
            _FakeEvent(
                "response.function_call_arguments.done",
                name="dance",
                arguments="{}",
                call_id="call-1",
                response_id="response-1",
            ),
            _FakeEvent("conversation.item.input_audio_transcription.completed", transcript="My dog died yesterday."),
        ),
    )
    monkeypatch.setattr(type(handler.tool_manager), "start_tool", AsyncMock())

    await handler._run_realtime_session()
    await _settle_gestures(handler)

    handler._gestures.match.assert_called_with("My dog died yesterday.", "react")
    handler.deps.movement_manager.play_gesture.assert_called_once_with(move)


@pytest.mark.asyncio
async def test_gesture_model_loads_after_the_first_reply_has_played(monkeypatch: Any) -> None:
    """Loading waits until the greeting's audio has played, so its pause in Python threads cannot cut that audio."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.done", response=SimpleNamespace(id="response-1", metadata=None)),
        ),
    )
    handler._clear_queue = AsyncMock()
    monkeypatch.setattr(hf_mod.config, "GESTURES_ENABLED", True)
    monkeypatch.setattr(hf_mod, "_GESTURE_LOAD_POLL_S", 0.01)
    monkeypatch.setattr(hf_mod, "_GESTURE_LOAD_MARGIN_S", 0.0)
    loaded = MagicMock()
    monkeypatch.setattr(hf_mod, "GestureLibrary", loaded)
    handler.playback_pending_frames = 1  # the greeting is still queued for the speaker

    await handler._run_realtime_session()
    await asyncio.sleep(0.05)
    loaded.assert_not_called()

    handler.playback_pending_frames = 0
    await asyncio.wait_for(handler._gestures_loading, 1.0)

    loaded.assert_called_once_with()
    assert handler._gestures is loaded.return_value


@pytest.mark.asyncio
async def test_unavailable_gesture_model_leaves_the_conversation_without_gestures(
    monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A model that cannot be downloaded or loaded is reported once; the conversation carries on with no gestures."""
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created"),
            _FakeEvent("response.done", response=SimpleNamespace(id="response-1", metadata=None)),
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.delta", delta="We did it!"),
        ),
    )
    handler._clear_queue = AsyncMock()
    monkeypatch.setattr(hf_mod.config, "GESTURES_ENABLED", True)
    monkeypatch.setattr(hf_mod, "_GESTURE_LOAD_MARGIN_S", 0.0)
    monkeypatch.setattr(hf_mod, "GestureLibrary", MagicMock(side_effect=OSError("offline and not cached")))
    caplog.set_level(logging.WARNING, logger=hf_mod.__name__)

    await handler._run_realtime_session()
    await asyncio.wait_for(handler._gestures_loading, 1.0)
    await _settle_gestures(handler)

    assert "Gestures unavailable: offline and not cached" in caplog.text
    assert handler._gestures is None
    handler.deps.movement_manager.play_gesture.assert_not_called()


@pytest.mark.asyncio
async def test_a_restarted_session_is_reopened_by_start_up_alone(monkeypatch: Any) -> None:
    """A personality switch closes the session; start_up reopens it, so only one ever runs."""
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    runs: list[int] = []

    async def run_session() -> None:
        runs.append(len(runs))
        if len(runs) == 1:
            handler._session_restart_requested = True

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    await handler.start_up()

    assert runs == [0, 1]
    assert handler._session_restart_requested is False


@pytest.mark.asyncio
async def test_restart_session_opens_no_session_of_its_own(monkeypatch: Any) -> None:
    """Opening one here as well is what ran two sessions side by side."""
    handler = _plain_handler()
    connection = MagicMock()
    connection.close = AsyncMock()
    connection.response.cancel = AsyncMock()
    handler.connection = connection
    handler._clear_queue = AsyncMock()
    run = AsyncMock()
    monkeypatch.setattr(handler, "_run_realtime_session", run)
    handler._connected_event = MagicMock(wait=AsyncMock())

    await handler._restart_session()

    connection.close.assert_awaited_once()
    run.assert_not_called()
    assert handler._session_restart_requested is True


@pytest.mark.asyncio
async def test_a_second_tag_write_restarts_the_transition_watchdog(monkeypatch: Any) -> None:
    """The first write's watchdog would otherwise cut the second pause short."""
    handler = _plain_handler()
    handler.connection = MagicMock()
    monkeypatch.setattr(handler, "_cancel_responses", AsyncMock())
    monkeypatch.setattr(handler, "_inject_system_event", AsyncMock())

    await handler.inject_nfc_write_result(True)
    first = handler._nfc_watchdog_task
    await handler.inject_nfc_write_result(True)
    await asyncio.sleep(0)

    assert first is not None and first.cancelled()
    assert handler._nfc_watchdog_task is not first
    handler._nfc_watchdog_task.cancel()


@pytest.mark.asyncio
async def test_refresh_tools_pushes_the_current_tool_list_to_the_live_session(monkeypatch: Any) -> None:
    """A reader plugged in after the session opened must reach the model as a new tool."""
    spec = {"type": "function", "name": "create_accessory_personality", "description": "d", "parameters": {}}
    monkeypatch.setattr(hf_mod, "get_tool_specs", lambda: [spec])
    handler = _plain_handler()
    assert await handler.refresh_tools() is False

    handler.connection = MagicMock()
    handler.connection.session.update = AsyncMock()
    assert await handler.refresh_tools() is True

    session = handler.connection.session.update.await_args.kwargs["session"]
    assert [tool["name"] for tool in session["tools"]] == ["create_accessory_personality"]
    assert "instructions" not in session


def _azure_settings(monkeypatch: Any) -> None:
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "azure")
    monkeypatch.setattr(config, "AZURE_OPENAI_ENDPOINT", "https://robot.openai.azure.com/")
    monkeypatch.setattr(config, "AZURE_OPENAI_API_KEY", "azure-secret")
    monkeypatch.setattr(config, "AZURE_OPENAI_REALTIME_DEPLOYMENT", "gpt-realtime-2.1")


@pytest.mark.asyncio
async def test_build_realtime_client_azure_connects_to_the_deployment(monkeypatch: Any) -> None:
    """Azure mode talks to the resource's v1 API with its own key, never to the Hugging Face allocator."""
    client_kwargs: dict[str, Any] = {}

    def _no_allocator(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("session allocator should not be called in Azure mode")

    monkeypatch.setattr(hf_mod, "AsyncOpenAI", _fake_openai_client(client_kwargs))
    monkeypatch.setattr(hf_mod.httpx, "AsyncClient", _no_allocator)
    monkeypatch.setattr(hf_mod, "get_token", lambda: "hf-cached")
    _azure_settings(monkeypatch)
    handler = _plain_handler()

    await handler._build_realtime_client()

    assert client_kwargs == {
        "api_key": "azure-secret",
        "base_url": "https://robot.openai.azure.com/openai/v1",
        "websocket_base_url": "wss://robot.openai.azure.com/openai/v1",
    }
    assert handler._realtime_model == "gpt-realtime-2.1"
    assert handler._realtime_connect_query == {}


@pytest.mark.asyncio
async def test_build_realtime_client_azure_requires_its_settings(monkeypatch: Any) -> None:
    """A missing key stops the connection with a message naming the settings, instead of a failed handshake."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "AZURE_OPENAI_API_KEY", "")

    with pytest.raises(RuntimeError, match="AZURE_OPENAI_API_KEY"):
        await _plain_handler()._build_realtime_client()


@pytest.mark.parametrize("language", ["auto", "nl"])
def test_azure_session_uses_24khz_pcm_an_openai_voice_and_no_transcription_model(
    monkeypatch: Any, language: str
) -> None:
    """Azure sessions use 24 kHz PCM and OpenAI's default voice; the realtime model writes the user's words."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", language)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1"

    audio = handler._get_session_config([])["audio"]

    assert audio["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert audio["output"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert audio["output"]["voice"] == "cedar"
    assert "transcription" not in audio["input"]
    assert audio["input"]["turn_detection"]["type"] == "server_vad"


def _deeplit_settings(monkeypatch: Any) -> None:
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    monkeypatch.setattr(config, "SERVICES_URL", "https://services.example.net")
    monkeypatch.setattr(config, "SERVICES_API_KEY", "services-secret")
    monkeypatch.setattr(config, "DEEPLIT_VOICE_WS_URL", None)


@pytest.mark.asyncio
async def test_build_realtime_client_deeplit_voice_uses_the_services_address_and_key(monkeypatch: Any) -> None:
    """Deeplit voice connects to /v1/realtime on the services address with the services key, no allocator."""
    client_kwargs: dict[str, Any] = {}

    def _no_allocator(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("session allocator should not be called in Deeplit voice mode")

    monkeypatch.setattr(hf_mod, "AsyncOpenAI", _fake_openai_client(client_kwargs))
    monkeypatch.setattr(hf_mod.httpx, "AsyncClient", _no_allocator)
    _deeplit_settings(monkeypatch)
    handler = _plain_handler()

    await handler._build_realtime_client()

    assert client_kwargs["api_key"] == "services-secret"
    assert client_kwargs["websocket_base_url"] == "wss://services.example.net/v1"
    assert handler._realtime_model is None


@pytest.mark.asyncio
async def test_build_realtime_client_deeplit_voice_requires_the_services_address(monkeypatch: Any) -> None:
    """Without the services address the connection stops with a message naming the setting."""
    _deeplit_settings(monkeypatch)
    monkeypatch.setattr(config, "SERVICES_URL", "")

    with pytest.raises(RuntimeError, match="Deeplit services address"):
        await _plain_handler()._build_realtime_client()


@pytest.mark.parametrize("language", ["auto", "fa"])
def test_deeplit_voice_session_sends_no_language_and_a_tts_voice(monkeypatch: Any, language: str) -> None:
    """The voice server sets its own expected languages and refuses another; the voice is a tts one."""
    _deeplit_settings(monkeypatch)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", language)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    handler = _plain_handler()

    audio = handler._get_session_config([])["audio"]

    assert "language" not in audio["input"]["transcription"]
    assert audio["output"]["voice"] in DEEPLIT_AVAILABLE_VOICES


@pytest.mark.asyncio
async def test_run_realtime_session_azure_names_the_deployment(monkeypatch: Any) -> None:
    """The deployment goes to the websocket connect call as the model."""
    _azure_settings(monkeypatch)
    captured_connect: dict[str, Any] = {}
    handler = _session_handler(monkeypatch, ())
    handler.client = _make_fake_realtime_client(captured_connect=captured_connect)
    handler._realtime_model = "gpt-realtime-2.1"

    await handler._run_realtime_session()

    assert captured_connect["model"] == "gpt-realtime-2.1"


@pytest.mark.asyncio
async def test_azure_microphone_audio_is_sent_at_24khz(monkeypatch: Any) -> None:
    """The robot's 16 kHz microphone reaches Azure at 24 kHz, while local VAD still hears 16 kHz."""
    handler = _plain_handler()
    handler.connection = AsyncMock()
    handler._local_vad = MagicMock()
    handler._local_vad.process.return_value = False
    handler._mic_resampler = hf_mod.soxr.ResampleStream(16000, 24000, 1, dtype="int16")
    frame = (np.sin(np.arange(320) * 2 * np.pi * 440 / 16000) * 8000).astype(np.int16)

    for _ in range(50):  # one second of 20 ms frames
        await handler.receive((16000, frame))

    sent = sum(
        len(base64.b64decode(c.kwargs["audio"])) // 2
        for c in handler.connection.input_audio_buffer.append.await_args_list
    )
    assert 24000 - 600 <= sent <= 24000  # less only by the converter's ~16 ms of look-ahead
    assert {c.args[0].size for c in handler._local_vad.process.call_args_list} == {320}
    assert {c.args[1] for c in handler._local_vad.process.call_args_list} == {16000}
    if handler._local_speech_timeout is not None:
        handler._local_speech_timeout.cancel()


@pytest.mark.asyncio
async def test_azure_reply_audio_plays_at_16khz_without_losing_the_tail(monkeypatch: Any) -> None:
    """Azure's 24 kHz reply is converted to the robot's 16 kHz, and the end of the reply is flushed out."""
    _azure_settings(monkeypatch)
    pcm = (np.sin(np.arange(480) * 2 * np.pi * 440 / 24000) * 8000).astype(np.int16)  # 20 ms at 24 kHz
    delta = base64.b64encode(pcm.tobytes()).decode("utf-8")
    events = (
        *(_FakeEvent("response.output_audio.delta", delta=delta) for _ in range(5)),
        _FakeEvent("response.output_audio.done"),
    )
    handler = _session_handler(monkeypatch, events)
    handler._realtime_model = "gpt-realtime-2.1"

    await handler._run_realtime_session()

    frames = [item for item in _drain(handler) if isinstance(item, tuple)]
    assert {rate for rate, _ in frames} == {16000}
    assert sum(array.size for _, array in frames) == 5 * 320
    assert handler._reply_resampler is None


def test_azure_session_in_farsi_tells_the_model(monkeypatch: Any) -> None:
    """A Farsi conversation tells the model to speak Persian."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "fa")
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1-mini"

    session = handler._get_session_config([])

    assert "Speak only Persian, starting with your first greeting" in session["instructions"]


@pytest.mark.parametrize("profile_dir", sorted(p for p in Path(config.PROFILES_DIRECTORY).iterdir() if p.is_dir()))
def test_azure_gives_every_built_in_personality_a_voice_of_its_gender(monkeypatch: Any, profile_dir: Path) -> None:
    """Queen Antennette and the other women keep a woman's voice on Azure instead of the default man's."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", profile_dir.name)
    authored = next(
        (
            line.split("=", 1)[1].strip().strip('"')
            for line in (profile_dir / "profile.md").read_text().splitlines()
            if line.startswith("voice =")
        ),
        "Aiden",
    )

    voice = _plain_handler().get_current_voice()

    assert voice in hf_mod.get_available_voices()
    assert (voice in {"marin", "coral", "shimmer", "sage"}) == (authored in {"Serena", "Vivian", "Ono_Anna", "Sohee"})


@pytest.mark.asyncio
async def test_azure_voice_change_restarts_the_session(monkeypatch: Any) -> None:
    """OpenAI refuses a new voice once the model has spoken, so Azure takes it with a new session."""
    _azure_settings(monkeypatch)
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1-mini"
    handler.connection = MagicMock()
    handler.connection.session.update = AsyncMock()
    restart = AsyncMock(return_value=None)
    monkeypatch.setattr(handler, "_restart_session", restart)

    result = await handler.change_voice("coral")

    assert result == "Voice changed to coral."
    assert handler.get_current_voice() == "coral"
    restart.assert_awaited_once()
    handler.connection.session.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_azure_personality_switch_restarts_without_a_live_voice_update(monkeypatch: Any) -> None:
    """A personality switch on Azure goes straight to a new session, which carries the new voice."""
    _azure_settings(monkeypatch)
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1-mini"
    handler.connection = MagicMock()
    handler.connection.session.update = AsyncMock()
    restart = AsyncMock(return_value=None)
    monkeypatch.setattr(handler, "_restart_session", restart)
    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", lambda **_kwargs: None)

    result = await handler.apply_personality("queen_antennette")

    assert result == "Applied personality and restarted realtime session."
    assert handler.get_current_voice() == "marin"
    restart.assert_awaited_once()
    handler.connection.session.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_azure_session_saves_each_finished_turn_in_spoken_order(monkeypatch: Any) -> None:
    """A user transcript that trails the reply is still saved before it."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    clock = iter(range(1_000, 2_000, 100))
    monkeypatch.setattr(hf_mod, "_now_ms", lambda: next(clock))
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started", item_id="item-1"),
            _FakeEvent("input_audio_buffer.committed", item_id="item-1"),
            _FakeEvent("response.created"),
            _user_text_created("item-1"),
            _FakeEvent("response.output_audio_transcript.done", transcript="Hello, human."),
            _FakeEvent("response.output_text.done", response_id="user-text-1", text="Hi robot"),
            _FakeEvent("response.done", response=SimpleNamespace(id="user-text-1", status="completed")),
        ),
    )
    handler._realtime_model = "gpt-realtime-2.1-mini"

    await handler._run_realtime_session()

    turns = recent_turns(None, "default")
    assert [(turn.role, turn.text) for turn in turns] == [("user", "Hi robot"), ("assistant", "Hello, human.")]


def _user_text_created(item_id: str, response_id: str = "user-text-1") -> _FakeEvent:
    """Return the server's response.created for the side request that writes down the user's words."""
    metadata = {"reachy_mini_deeplit": hf_mod.USER_TEXT_KIND, "item_id": item_id}
    return _FakeEvent("response.created", response=SimpleNamespace(id=response_id, metadata=metadata))


@pytest.mark.asyncio
@pytest.mark.parametrize(("language", "hint"), [("auto", None), ("fa", "They speak Persian.")])
async def test_azure_asks_the_realtime_model_for_the_user_words_beside_its_reply(
    monkeypatch: Any, language: str, hint: str | None
) -> None:
    """A finished user turn gets a text-only side request over its own audio, outside the conversation."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", language)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1"
    handler.connection = MagicMock()
    handler.connection.response.create = AsyncMock()
    handler._tool_batch_needs_response = True

    await handler._request_user_text("item-7")

    request = handler.connection.response.create.await_args.kwargs["response"]
    assert request["conversation"] == "none"
    assert request["output_modalities"] == ["text"]
    assert request["input"][0] == {"type": "item_reference", "id": "item-7"}
    ask = request["input"][1]
    assert (ask["role"], ask["content"][0]["type"]) == ("user", "input_text")
    assert ask["content"][0]["text"].startswith(hf_mod.USER_TEXT_REQUEST)
    assert ("Persian script" in ask["content"][0]["text"]) is (hint is not None)
    assert request["tool_choice"] == "none"
    assert request["metadata"] == {"reachy_mini_deeplit": "user_text", "item_id": "item-7"}
    assert request["instructions"].startswith(hf_mod.USER_TEXT_INSTRUCTIONS)
    assert request["instructions"].endswith(hint or hf_mod.USER_TEXT_INSTRUCTIONS)
    assert handler._turn_user_done_at is not None
    assert handler._tool_batch_needs_response is False


@pytest.mark.asyncio
async def test_azure_user_words_request_that_fails_leaves_the_session_running(monkeypatch: Any) -> None:
    """A refused side request costs the user's text for that turn, nothing more."""
    _azure_settings(monkeypatch)
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1"
    handler.connection = MagicMock()
    handler.connection.response.create = AsyncMock(side_effect=RuntimeError("socket closed"))

    await handler._request_user_text("item-1")  # no exception


@pytest.mark.asyncio
async def test_azure_user_words_show_once_and_leave_the_spoken_reply_alone(monkeypatch: Any) -> None:
    """The side request's text is the user's line; its start and end do not touch the reply in progress."""
    _azure_settings(monkeypatch)
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started", item_id="item-1"),
            _FakeEvent("input_audio_buffer.committed", item_id="item-1"),
            _FakeEvent("response.created"),
            _user_text_created("item-1"),
            _FakeEvent("response.output_text.delta", response_id="user-text-1", delta="Hi"),
            _FakeEvent("response.output_text.done", response_id="user-text-1", text="  Hi robot \n"),
            _FakeEvent("response.done", response=SimpleNamespace(id="user-text-1", status="completed")),
        ),
    )
    handler._realtime_model = "gpt-realtime-2.1"
    shown: list[tuple[str, str, bool]] = []
    handler.set_transcript_observer(lambda role, text, final: shown.append((role, text, final)))
    seen_active: list[str | None] = []
    original = handler._take_user_text

    async def _spy(item_id: str, text: str) -> None:
        seen_active.append(handler._active_response_id)
        await original(item_id, text)

    monkeypatch.setattr(handler, "_take_user_text", _spy)

    await handler._run_realtime_session()

    assert {"role": "user", "content": "Hi robot"} in _messages(_drain(handler))
    assert ("user", "Hi robot", True) in shown
    assert seen_active == ["response-1"]
    assert handler._user_text_requests == {}
    assert handler._user_item_started_at == {}


@pytest.mark.asyncio
async def test_azure_user_words_request_that_hears_nothing_shows_nothing(monkeypatch: Any) -> None:
    """Silence or noise comes back as empty text, which is neither shown nor saved."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("input_audio_buffer.speech_started", item_id="item-1"),
            _FakeEvent("input_audio_buffer.committed", item_id="item-1"),
            _user_text_created("item-1"),
            _FakeEvent("response.output_text.done", response_id="user-text-1", text="   "),
            _FakeEvent("response.done", response=SimpleNamespace(id="user-text-1", status="completed")),
        ),
    )
    handler._realtime_model = "gpt-realtime-2.1"

    await handler._run_realtime_session()

    assert not [m for m in _messages(_drain(handler)) if m.get("role") == "user"]
    assert saved_turns(None, "default") == []


@pytest.mark.asyncio
async def test_hugging_face_session_sends_no_user_words_request(monkeypatch: Any) -> None:
    """The Hugging Face servers transcribe on their own; a committed turn asks them for nothing extra."""
    handler = _session_handler(monkeypatch, (_FakeEvent("input_audio_buffer.committed", item_id="item-1"),))
    requested: list[str] = []

    async def _record(item_id: str) -> None:
        requested.append(item_id)

    monkeypatch.setattr(handler, "_request_user_text", _record)

    await handler._run_realtime_session()

    assert requested == []


@pytest.mark.asyncio
async def test_hugging_face_session_saves_its_conversation_but_not_the_greeting(monkeypatch: Any) -> None:
    """Pollen's server took replayed turns and used them, so its conversations are kept too (not its greetings)."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    greeting = SimpleNamespace(id="greeting-1", metadata=dict(hf_mod.GREETING_METADATA))
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created", response=greeting),
            _FakeEvent("response.output_audio_transcript.done", response_id="greeting-1", transcript="Hi there!"),
            _FakeEvent("response.done", response=greeting),
            _FakeEvent("response.created"),
            _FakeEvent("response.output_audio_transcript.done", transcript="Hello, human."),
        ),
    )

    await handler._run_realtime_session()

    assert [turn.text for turn in saved_turns(None, "default")] == ["Hello, human."]


@pytest.mark.asyncio
async def test_the_greeting_is_tagged_on_both_backends(monkeypatch: Any) -> None:
    """Both backends echo the tag in response.created, which is how the greeting is left out of the saved turns."""
    handler = _plain_handler()
    handler.connection = MagicMock()
    handler.connection.conversation.item.create = AsyncMock()
    monkeypatch.setattr(hf_mod, "get_session_greeting_prompt", lambda: "Say hello.")
    queued = AsyncMock()
    monkeypatch.setattr(handler, "_safe_response_create", queued)

    await handler._send_startup_greeting_prompt()

    queued.assert_awaited_once_with(response={"metadata": hf_mod.GREETING_METADATA})


@pytest.mark.asyncio
async def test_a_late_transcript_after_a_switch_stays_with_its_own_personality(monkeypatch: Any) -> None:
    """Switching to Captain Circuit before Queen Antennette's last words arrive must not hand them to him."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    handler = _plain_handler()
    handler._session_scope = "queen_antennette"
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "captain_circuit")

    await handler._save_turn("assistant", "Farewell, loyal subject.", 1)

    assert [turn.text for turn in saved_turns(None, "queen_antennette")] == ["Farewell, loyal subject."]
    assert saved_turns(None, "captain_circuit") == []


@pytest.mark.asyncio
async def test_new_session_replays_the_personality_conversation_and_shows_it_once(monkeypatch: Any) -> None:
    """Queen Antennette's last turns go into each new session; the Talk view gets them only the first time."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    append_turn(None, "queen_antennette", "user", "Tell me a story", at=1)
    append_turn(None, "queen_antennette", "assistant", "Once upon a time...", at=2)
    append_turn(None, "default", "user", "Not for the queen", at=3)
    handler = _plain_handler()
    handler._session_scope = "queen_antennette"
    shown: list[tuple[str, str, bool]] = []
    handler.set_transcript_observer(lambda role, text, final: shown.append((role, text, final)))
    conn = MagicMock()
    conn.conversation.item.create = AsyncMock()

    await handler._replay_conversation(conn)
    await handler._replay_conversation(conn)  # a reconnect

    items = [c.kwargs["item"] for c in conn.conversation.item.create.await_args_list]
    assert [(item["role"], item["content"][0]["type"], item["content"][0]["text"]) for item in items[:2]] == [
        ("user", "input_text", "Tell me a story"),
        ("assistant", "output_text", "Once upon a time..."),
    ]
    assert len(items) == 4
    assert shown == [("user", "Tell me a story", True), ("assistant", "Once upon a time...", True)]


@pytest.mark.asyncio
async def test_memory_off_means_nothing_saved_and_nothing_replayed(monkeypatch: Any) -> None:
    """With long-term memory off, conversations are neither kept nor brought back."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", False)
    append_turn(None, "default", "user", "From before", at=1)
    handler = _plain_handler()
    handler._session_scope = "default"
    conn = MagicMock()
    conn.conversation.item.create = AsyncMock()

    await handler._save_turn("user", "Secret", None)
    await handler._replay_conversation(conn)

    conn.conversation.item.create.assert_not_awaited()
    assert [turn.text for turn in recent_turns(None, "default")] == ["From before"]


@pytest.mark.asyncio
async def test_azure_folds_older_turns_into_the_summary_in_the_background(monkeypatch: Any) -> None:
    """Older turns become the summary, which the prompt then carries; the live session is refreshed."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    for index in range(FOLD_AT):
        append_turn(None, "default", "user" if index % 2 == 0 else "assistant", f"turn {index}", at=index)
    folded: list[int] = []

    async def fake_summarize(_client: Any, model: str, previous: str, turns: list[Any]) -> str:
        folded.append(len(turns))
        assert (model, previous) == ("gpt-realtime-2.1-mini", "")
        return "They counted turns together."

    monkeypatch.setattr(hf_mod, "summarize_conversation", fake_summarize)
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1-mini"
    handler._session_scope = "default"
    handler.client = MagicMock()
    handler.connection = MagicMock()
    refreshed = AsyncMock(return_value=True)
    monkeypatch.setattr(handler, "refresh_instructions", refreshed)

    handler._start_conversation_fold()
    assert handler._conversation_fold_task is not None
    await handler._conversation_fold_task

    assert folded == [FOLD_AT - KEEP_TURNS]
    assert read_summary(None, "default") == "They counted turns together."
    assert len(saved_turns(None, "default")) == KEEP_TURNS
    assert "They counted turns together." in hf_mod.get_session_instructions(None)
    refreshed.assert_awaited_once()


@pytest.mark.asyncio
async def test_forgetting_the_live_conversation_stops_saving_before_deleting(monkeypatch: Any) -> None:
    """A summary in progress is cancelled and the session starts over without the forgotten turns."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    append_turn(None, "default", "user", "Forget me", at=1)
    handler = _plain_handler()
    handler._session_scope = "default"
    handler.connection = MagicMock()
    restart = AsyncMock(return_value=None)
    monkeypatch.setattr(handler, "_restart_session", restart)
    never = asyncio.get_running_loop().create_future()
    handler._conversation_fold_task = asyncio.ensure_future(never)
    deleted: list[bool] = []

    def delete() -> None:
        assert handler._session_scope is None  # nothing can be saved back any more
        deleted.append(True)

    assert await handler.forget_live_conversation("default", delete) is True
    await asyncio.sleep(0)
    assert never.cancelled() and deleted == [True]
    restart.assert_awaited_once()
    assert await handler.forget_live_conversation("queen_antennette", delete) is False


@pytest.mark.asyncio
async def test_the_opening_greeting_is_not_saved(monkeypatch: Any) -> None:
    """The greeting's response carries a tag; replies without it are saved."""
    _azure_settings(monkeypatch)
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    handler = _session_handler(
        monkeypatch,
        (
            _FakeEvent("response.created", response=SimpleNamespace(id="greeting", metadata=hf_mod.GREETING_METADATA)),
            _FakeEvent("response.output_audio_transcript.done", response_id="greeting", transcript="Hello there!"),
            _FakeEvent("response.created", response=SimpleNamespace(id="reply", metadata=None)),
            _FakeEvent("response.output_audio_transcript.done", response_id="reply", transcript="Sure, a picnic."),
        ),
    )
    handler._realtime_model = "gpt-realtime-2.1-mini"

    await handler._run_realtime_session()

    assert [turn.text for turn in recent_turns(None, "default")] == ["Sure, a picnic."]


@pytest.mark.asyncio
async def test_summarize_conversation_asks_for_a_short_text_summary(monkeypatch: Any) -> None:
    """The side request is text only, capped, and fails loudly instead of saving nothing."""
    captured: dict[str, Any] = {}
    sent: list[Any] = []
    client = _make_fake_realtime_client(
        events=(
            _FakeEvent("response.output_text.done", text="  They planned a picnic.  "),
            _FakeEvent("response.done"),
        ),
        captured_update=captured,
    )
    monkeypatch.setattr(
        type(client.realtime.connect().conversation.item),
        "create",
        AsyncMock(side_effect=lambda **kw: sent.append(kw)),
    )

    summary = await hf_mod.summarize_conversation(
        client, "gpt-realtime-2.1-mini", "", [Turn("user", "Picnic on Saturday?", 1)]
    )

    assert summary == "They planned a picnic."
    assert captured["session"]["output_modalities"] == ["text"]
    assert captured["session"]["max_output_tokens"] == 600
    assert "User: Picnic on Saturday?" in sent[0]["item"]["content"][0]["text"]
    failing = _make_fake_realtime_client(events=(_FakeEvent("response.done"),))
    with pytest.raises(RuntimeError):
        await hf_mod.summarize_conversation(failing, "gpt-realtime-2.1-mini", "", [Turn("user", "hi", 1)])


@pytest.mark.asyncio
async def test_a_session_the_server_ends_is_reopened(monkeypatch: Any) -> None:
    """Azure ends every session after 60 minutes; the robot must not stop listening when it does."""
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(hf_mod, "SESSION_HEALTHY_S", 0.0)
    runs: list[int] = []

    async def run_session() -> None:
        runs.append(len(runs))
        handler._session_ended_by_server = len(runs) < 3

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    await handler.start_up()

    assert runs == [0, 1, 2]


@pytest.mark.asyncio
async def test_a_server_that_closes_every_new_session_at_once_is_given_up_on(monkeypatch: Any) -> None:
    """Sessions that end as soon as they open are retried with a pause, three times, then reported."""
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    pauses = AsyncMock()
    monkeypatch.setattr(hf_mod.asyncio, "sleep", pauses)
    runs: list[int] = []

    async def run_session() -> None:
        runs.append(len(runs))
        handler._session_ended_by_server = True

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    with pytest.raises(RuntimeError, match="keeps closing"):
        await handler.start_up()

    assert len(runs) == 3
    assert pauses.await_count == 2


@pytest.mark.asyncio
async def test_dropped_connections_hours_apart_never_add_up_to_giving_up(monkeypatch: Any) -> None:
    """Each drop after a healthy session starts the count afresh, so a day of WiFi hiccups is survived."""
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(hf_mod, "SESSION_HEALTHY_S", 0.0)
    monkeypatch.setattr(hf_mod.asyncio, "sleep", AsyncMock())
    runs: list[int] = []

    async def run_session() -> None:
        runs.append(len(runs))
        if len(runs) <= 5:
            raise hf_mod.ConnectionClosedError(None, None)

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    await handler.start_up()

    assert len(runs) == 6


@pytest.mark.asyncio
async def test_deeplit_voice_waits_about_two_minutes_for_its_server_to_come_back(monkeypatch: Any) -> None:
    """A deploy restarts the Deeplit voice server: refused connections and 1013 closes are retried for ~2 minutes."""
    from websockets.frames import Close

    _deeplit_settings(monkeypatch)
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    pauses = AsyncMock()
    monkeypatch.setattr(hf_mod.asyncio, "sleep", pauses)
    monkeypatch.setattr(hf_mod.random, "uniform", lambda *_: 0.0)
    runs: list[int] = []

    async def run_session() -> None:
        runs.append(len(runs))
        if len(runs) < 11:  # ten failures, alternately refused and closed with "try again shortly"
            if len(runs) % 2:
                raise ConnectionRefusedError("server restarting")
            raise hf_mod.ConnectionClosedError(Close(1013, "try again shortly"), None)

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    await handler.start_up()

    assert len(runs) == 11
    waited = sum(call.args[0] for call in pauses.await_args_list)
    assert 90 <= waited <= 130
    assert max(call.args[0] for call in pauses.await_args_list) == hf_mod.RETRY_DELAY_CAP_S


@pytest.mark.asyncio
async def test_deeplit_voice_stops_when_another_app_takes_the_session_over(monkeypatch: Any) -> None:
    """Two apps with one key must not take the session from each other forever."""
    from websockets.frames import Close

    _deeplit_settings(monkeypatch)
    handler = _plain_handler()
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(hf_mod.asyncio, "sleep", AsyncMock())

    async def run_session() -> None:
        raise hf_mod.ConnectionClosedError(Close(4000, "a newer session with this key took over"), None)

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    with pytest.raises(RuntimeError, match="took over"):
        await handler.start_up()


@pytest.mark.asyncio
async def test_hugging_face_does_not_retry_a_refused_connection(monkeypatch: Any) -> None:
    """Only Deeplit voice, whose server restarts with deploys, retries a refused connection."""
    handler = _plain_handler()
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))

    async def run_session() -> None:
        raise ConnectionRefusedError("down")

    monkeypatch.setattr(handler, "_run_realtime_session", run_session)

    with pytest.raises(ConnectionRefusedError):
        await handler.start_up()


@pytest.mark.asyncio
@pytest.mark.parametrize(("stopping", "ended_by_server"), [(False, True), (True, False)])
async def test_a_clean_end_of_the_event_stream_is_the_server_unless_the_app_is_stopping(
    monkeypatch: Any, stopping: bool, ended_by_server: bool
) -> None:
    """The stream ends cleanly both when the server closes it and when shutdown does; only the first reopens."""
    handler = _session_handler(monkeypatch, ())
    handler._stopping = stopping

    await handler._run_realtime_session()

    assert handler._session_ended_by_server is ended_by_server


def _azure_reply_playing(monkeypatch: Any, *, queued_ms: float, still_to_play_s: float) -> HuggingFaceRealtimeHandler:
    _azure_settings(monkeypatch)
    handler = _plain_handler()
    handler._realtime_model = "gpt-realtime-2.1"
    handler.connection = MagicMock()
    handler.connection.conversation.item.truncate = AsyncMock()
    handler.connection.response.cancel = AsyncMock()
    handler._reply_audio_item = ("reply-item-9", 0)
    handler._reply_audio_item_ms = queued_ms
    handler._reply_audio_ends_at = time.monotonic() + still_to_play_s
    return handler


@pytest.mark.asyncio
async def test_azure_interruption_cuts_the_reply_down_to_what_was_heard(monkeypatch: Any) -> None:
    """Three seconds written, one second heard: the model keeps only that second of its reply."""
    handler = _azure_reply_playing(monkeypatch, queued_ms=3000, still_to_play_s=2.0)

    await handler._interrupt_playback()

    kwargs = handler.connection.conversation.item.truncate.await_args.kwargs
    assert (kwargs["item_id"], kwargs["content_index"]) == ("reply-item-9", 0)
    # 1 s heard, plus however long the test itself took to get here (a loaded machine can take a while).
    assert 990 <= kwargs["audio_end_ms"] <= 1500


@pytest.mark.asyncio
async def test_azure_interruption_after_the_reply_was_fully_heard_cuts_nothing(monkeypatch: Any) -> None:
    """Speaking up after the robot finished is a new turn, not an interruption of the last reply."""
    handler = _azure_reply_playing(monkeypatch, queued_ms=3000, still_to_play_s=-1.0)

    await handler._interrupt_playback()

    handler.connection.conversation.item.truncate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hugging_face_interruption_cuts_nothing(monkeypatch: Any) -> None:
    """The Hugging Face servers stop writing when interrupted, so their replies need no cutting."""
    handler = _azure_reply_playing(monkeypatch, queued_ms=3000, still_to_play_s=2.0)
    handler._realtime_model = None

    await handler._interrupt_playback()

    handler.connection.conversation.item.truncate.assert_not_awaited()
