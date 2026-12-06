"""Which voice spoke each turn, as the handler and the Speakers page see it.

The handler cuts the turn's audio, gets its voice print from the service, tells the voices apart in memory, and
on Azure waits for that before replying.
"""

import asyncio
from typing import Any
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

import reachy_mini_deeplit.speaker_routes as routes_mod
import reachy_mini_deeplit.huggingface_realtime as hf_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.tools.core_tools import ToolDependencies
from reachy_mini_deeplit.conversation_store import saved_turns
from reachy_mini_deeplit.huggingface_realtime import HuggingFaceRealtimeHandler


@pytest.fixture(autouse=True)
def _keep_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RECOGNITION_URL", "RECOGNITION_API_KEY", "RECOGNITION_ENABLED", "MEMORY_ENABLED"):
        monkeypatch.setattr(config, name, getattr(config, name))


class FakePrints:
    """Stands in for the voice-print service: hands out the given prints in order."""

    def __init__(self, *prints: np.ndarray | None, delay: float = 0.0) -> None:
        """Answer each call with the next print after ``delay`` seconds."""
        self.prints, self.delay = list(prints), delay
        self.sent: list[bytes] = []

    async def voiceprint(self, audio_wav: bytes) -> np.ndarray | None:
        """Record the turn's audio and answer."""
        self.sent.append(audio_wav)
        await asyncio.sleep(self.delay)
        return self.prints.pop(0)


VOICE_A = np.array([1.0, 0.0, 0.0], dtype=np.float32)
VOICE_B = np.array([0.0, 1.0, 0.0], dtype=np.float32)


def _handler(*, azure: bool, prints: FakePrints | None = None) -> Any:
    deps = ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock())
    handler = HuggingFaceRealtimeHandler(deps)
    handler._realtime_model = "gpt-realtime-2.1" if azure else None
    handler._recognition = prints or FakePrints(VOICE_A)
    handler._session_waits_for_name = azure
    handler.connection = MagicMock()
    handler.connection.conversation.item.create = AsyncMock()
    handler._safe_response_create = AsyncMock()  # type: ignore[method-assign]
    return handler


def _speak(handler: Any, seconds: float) -> None:
    """Feed the session's microphone ring as if the robot had sent this much audio."""
    for _ in range(int(seconds * 50)):
        handler._mic_ring.append(np.full(320, 1000, np.int16))


@pytest.mark.asyncio
async def test_the_turn_is_cut_by_when_its_events_arrive_and_sent_once() -> None:
    """Azure's audio_*_ms run 1.5x ahead of the audio sent, so the cut follows the events' arrival instead."""
    handler = _handler(azure=True)
    _speak(handler, 1.0)
    handler._mark_turn_start("item-1", 999_999)  # a server time far off the audio sent is ignored
    _speak(handler, 2.0)
    handler._mark_turn_end("item-1", 999_999)
    handler._start_identify("item-1")
    handler._start_identify("item-1")  # committed after speech_stopped: still one voice print

    heard = await handler._speaker_tasks["item-1"]

    assert len(handler._recognition.sent) == 1
    assert (heard.number, heard.new) == (1, True)
    samples = (len(handler._recognition.sent[0]) - 44) // 2  # WAV header is 44 bytes
    expected = 2.0 + hf_mod.TURN_START_LEAD_S - hf_mod.TURN_END_TRAIL_S + hf_mod.TURN_PREROLL_S
    assert samples == int(round(expected * 16000))


def test_azure_with_voices_turns_off_the_servers_own_replies() -> None:
    """The app starts each reply itself, once it knows which voice spoke."""
    handler = _handler(azure=True)
    assert handler._get_session_config([])["audio"]["input"]["turn_detection"]["create_response"] is False
    handler._session_waits_for_name = False
    assert "create_response" not in handler._get_session_config([])["audio"]["input"]["turn_detection"]


@pytest.mark.asyncio
async def test_azure_reply_waits_for_the_voice_and_the_note_follows_the_users_words() -> None:
    """The note goes right after the user's item, then the reply is asked for."""
    handler = _handler(azure=True, prints=FakePrints(VOICE_A, delay=0.05))
    _speak(handler, 2.0)
    handler._start_identify("item-1")

    await handler._reply_after_name("item-1")

    kwargs = handler.connection.conversation.item.create.await_args.kwargs
    assert kwargs["previous_item_id"] == "item-1"
    assert kwargs["item"]["role"] == "system"
    assert kwargs["item"]["content"][0]["text"].startswith("Speaker 1 is speaking")
    handler._safe_response_create.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_two_voices_get_two_numbers_and_come_back_as_themselves() -> None:
    """A, B, A: Speaker 1, Speaker 2 (new), Speaker 1 again."""
    handler = _handler(azure=True, prints=FakePrints(VOICE_A, VOICE_B, VOICE_A))
    labels = []
    for item in ("t1", "t2", "t3"):
        _speak(handler, 2.0)
        handler._start_identify(item)
        heard = await handler._speaker_tasks[item]
        labels.append((heard.label, heard.new))
    assert labels == [("Speaker 1", True), ("Speaker 2", True), ("Speaker 1", False)]


@pytest.mark.asyncio
async def test_too_little_speech_gives_no_note_but_the_robot_still_answers() -> None:
    """No print, no number: no note, and the reply goes ahead."""
    handler = _handler(azure=True, prints=FakePrints(None))
    _speak(handler, 2.0)
    handler._start_identify("item-1")

    await handler._reply_after_name("item-1")

    handler.connection.conversation.item.create.assert_not_awaited()
    handler._safe_response_create.assert_awaited_once()


@pytest.mark.asyncio
async def test_azure_only_the_newest_turn_gets_the_reply() -> None:
    """Someone spoke again while the voice print was on its way: that newer turn answers both."""
    handler = _handler(azure=True, prints=FakePrints(VOICE_A, delay=0.05))
    _speak(handler, 2.0)
    handler._mark_turn_start("item-1")
    handler._start_identify("item-1")
    waiting = asyncio.create_task(handler._reply_after_name("item-1"))
    handler._mark_turn_start("item-2")

    await waiting

    handler._safe_response_create.assert_not_awaited()


@pytest.mark.asyncio
async def test_azure_reply_goes_ahead_when_the_service_is_down() -> None:
    """A failed voice print costs the number, never the reply."""
    handler = _handler(azure=True)

    async def down(_audio: bytes) -> np.ndarray:
        raise hf_mod.RecognitionError("the voice-print service could not be reached")

    handler._recognition.voiceprint = down
    _speak(handler, 2.0)
    handler._start_identify("item-1")

    await handler._reply_after_name("item-1")

    handler._safe_response_create.assert_awaited_once()


@pytest.mark.asyncio
async def test_hugging_face_gets_the_voice_after_its_reply_and_refusals_stop_the_notes() -> None:
    """No waiting on Pollen's servers; a note they refuse is not shown as an error, and no more are sent."""
    handler = _handler(azure=False, prints=FakePrints(VOICE_A, VOICE_A))
    _speak(handler, 2.0)

    await handler._identify("item-1", handler._mic_ring.cut(0, 32000), handler._recognition)

    kwargs = handler.connection.conversation.item.create.await_args.kwargs
    assert "previous_item_id" not in kwargs
    assert "Speaker 1" in kwargs["item"]["content"][0]["text"]
    assert kwargs["event_id"].startswith(hf_mod.SPEAKER_NOTE_EVENT_PREFIX)

    handler._speaker_notes_ok = False
    handler.connection.conversation.item.create.reset_mock()
    await handler._identify("item-2", handler._mic_ring.cut(0, 32000), handler._recognition)
    handler.connection.conversation.item.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_users_line_shows_the_voice_but_the_saved_turn_does_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """Numbers only hold in this conversation: the Talk view gets them, the saved conversation does not."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    handler = _handler(azure=True)
    handler._session_scope = "default"
    shown: list[tuple[Any, ...]] = []
    handler.set_transcript_observer(lambda *args: shown.append(args))
    _speak(handler, 2.0)
    handler._start_identify("item-1")

    await handler._queue_user_turn("item-1", "Salam Reachy", 1)
    await asyncio.gather(*handler._background_tasks)

    assert shown == [("user", "Salam Reachy", True, "Speaker 1")]
    assert [turn.text for turn in saved_turns(None, "default")] == ["Salam Reachy"]


def test_start_over_forgets_the_voices() -> None:
    """After Start over the next voice is Speaker 1 again."""
    handler = _handler(azure=True)
    handler._voices.hear(VOICE_A, now=0)
    handler._voices.hear(VOICE_B, now=1)
    handler.reset_voices()
    assert handler._voices.hear(VOICE_B, now=2).number == 1


# ---- the Speakers page's methods
class FakeRpc:
    """Collects registered methods."""

    def __init__(self) -> None:
        """Start empty."""
        self.methods: dict[str, Any] = {}

    def register(self, name: str, method: Any) -> None:
        """Keep the method by name."""
        self.methods[name] = method


def _speaker_rpc(tmp_path: Path, handler: Any = None) -> Any:
    rpc = FakeRpc()
    restart = AsyncMock()
    routes_mod.register_speaker_methods(rpc, instance_path=tmp_path, get_handler=lambda: handler, restart=restart)
    return rpc.methods, restart


@pytest.mark.asyncio
async def test_saving_the_service_settings_persists_them_and_restarts_the_conversation(tmp_path: Path) -> None:
    """The reply timing depends on it, so the session reopens; the key is never sent back to the page."""
    methods, restart = _speaker_rpc(tmp_path)

    result = await methods["speakers.set_config"](
        {"url": "https://rec.example/", "api_key": "k" * 32, "enabled": True}
    )

    assert result == {"url": "https://rec.example", "has_api_key": True, "enabled": True, "active": True}
    restart.assert_awaited_once()
    assert '"recognition_api_key"' in (tmp_path / "settings.json").read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"url": "http://plain"}, {"api_key": "short"}, {"enabled": "yes"}])
async def test_bad_service_settings_are_refused(tmp_path: Path, params: dict[str, Any]) -> None:
    """Only https addresses, real keys and true/false."""
    methods, _ = _speaker_rpc(tmp_path)
    with pytest.raises(routes_mod.JsonRpcError):
        await methods["speakers.set_config"](params)


@pytest.mark.asyncio
async def test_check_needs_the_service_set_up(tmp_path: Path) -> None:
    """Without an address and key the page says what to do."""
    config.RECOGNITION_URL, config.RECOGNITION_API_KEY = None, None
    methods, _ = _speaker_rpc(tmp_path)
    with pytest.raises(routes_mod.JsonRpcError, match="Set the service"):
        await methods["speakers.check"]({})


@pytest.mark.asyncio
async def test_start_over_from_the_page_reaches_the_handler(tmp_path: Path) -> None:
    """The page's Start over button forgets the voices in the running conversation."""
    handler = MagicMock()
    methods, _ = _speaker_rpc(tmp_path, handler)
    assert await methods["speakers.reset"]({}) == {"reset": True}
    handler.reset_voices.assert_called_once_with()


@pytest.mark.asyncio
async def test_every_microphone_frame_reaches_the_turn_audio_even_when_the_resampler_holds_it_back() -> None:
    """Azure's 24 kHz resampler returns nothing for some 20 ms frames; the turn audio must still have them all."""
    handler = _handler(azure=True)
    handler.connection.input_audio_buffer.append = AsyncMock()
    handler._mic_resampler = MagicMock()
    handler._mic_resampler.resample_chunk.side_effect = [np.zeros(0, np.int16), np.zeros(960, np.int16)]

    await handler.receive((16000, np.full(320, 5, np.int16)))
    await handler.receive((16000, np.full(320, 6, np.int16)))

    assert handler._mic_ring.total == 640
    assert handler.connection.input_audio_buffer.append.await_count == 1
