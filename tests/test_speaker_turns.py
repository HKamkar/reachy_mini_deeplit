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
    for name in ("SERVICES_URL", "SERVICES_API_KEY", "SPEAKERS_ENABLED", "MEMORY_ENABLED"):
        monkeypatch.setattr(config, name, getattr(config, name))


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

    async def down(_audio: bytes) -> tuple[np.ndarray, float]:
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

    assert shown == [("user", "Salam Reachy", True, "Speaker 1", None)]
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
async def test_the_speakers_switch_restarts_the_conversation_only_when_it_changes_anything(tmp_path: Path) -> None:
    """On with the services set: the session reopens to wait for voices; on without them: nothing to restart."""
    config.SERVICES_URL, config.SERVICES_API_KEY, config.SPEAKERS_ENABLED = None, None, False
    methods, restart = _speaker_rpc(tmp_path)

    assert await methods["speakers.set_config"]({"enabled": True}) == {
        "enabled": True,
        "services_ready": False,
        "active": False,
    }
    restart.assert_not_awaited()

    config.SERVICES_URL, config.SERVICES_API_KEY = "https://rec.example", "k" * 32
    config.SPEAKERS_ENABLED = False
    result = await methods["speakers.set_config"]({"enabled": True})
    assert result["active"] is True
    restart.assert_awaited_once()
    with pytest.raises(routes_mod.JsonRpcError):
        await methods["speakers.set_config"]({"enabled": "yes"})


def _services_rpc(tmp_path: Path) -> Any:
    import reachy_mini_deeplit.services_routes as services_mod

    rpc = FakeRpc()
    restart = AsyncMock()
    services_mod.register_services_methods(rpc, instance_path=tmp_path, restart=restart)
    return rpc.methods, restart, services_mod


@pytest.mark.asyncio
async def test_one_address_and_key_for_all_services_saved_from_settings(tmp_path: Path) -> None:
    """Saved privately; the key never goes back to the page; the conversation reopens when voices are on."""
    config.SPEAKERS_ENABLED = True
    methods, restart, _ = _services_rpc(tmp_path)

    result = await methods["services.set_config"]({"url": "https://svc.example/", "api_key": "k" * 32})

    assert result == {"url": "https://svc.example", "has_api_key": True, "ready": True}
    restart.assert_awaited_once()
    saved = (tmp_path / "settings.json").read_text()
    assert '"services_api_key"' in saved and (tmp_path / "settings.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"url": "http://plain"}, {"api_key": "short"}])
async def test_bad_services_settings_are_refused(tmp_path: Path, params: dict[str, Any]) -> None:
    """Only https addresses and real keys."""
    methods, _, services_mod = _services_rpc(tmp_path)
    with pytest.raises(services_mod.JsonRpcError):
        await methods["services.set_config"](params)


@pytest.mark.asyncio
async def test_check_needs_the_services_set_up(tmp_path: Path) -> None:
    """Without an address and key Settings says what to do."""
    config.SERVICES_URL, config.SERVICES_API_KEY = None, None
    methods, _, services_mod = _services_rpc(tmp_path)
    with pytest.raises(services_mod.JsonRpcError, match="Set the services"):
        await methods["services.check"]({})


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


# ---- the page's status on Azure
def _recording_activity(handler: Any) -> list[str]:
    seen: list[str] = []
    handler.set_activity_observer(seen.append)
    return seen


def test_status_says_listening_for_as_long_as_someone_speaks(monkeypatch: pytest.MonkeyPatch) -> None:
    """No partial transcripts on Azure: the app repeats "user_speaking" while speech lasts, at most every 0.5 s."""
    handler = _handler(azure=True)
    seen = _recording_activity(handler)
    clock = iter([10.0, 10.2, 10.6, 11.2])
    monkeypatch.setattr(hf_mod.time, "monotonic", lambda: next(clock))
    handler._server_speech = True

    for _ in range(4):
        handler._beat_status()

    assert seen == ["user_speaking", "user_speaking", "user_speaking"]


def test_status_says_speaking_until_the_reply_has_played_not_when_azure_finished_writing_it() -> None:
    """The robot's own voice on its microphone is not someone speaking."""
    handler = _handler(azure=True)
    seen = _recording_activity(handler)
    handler._reply_audio_ends_at = hf_mod.time.monotonic() + 5.0
    handler._local_speech = True  # its own voice, heard by the local detector

    handler._beat_status()

    assert seen == ["assistant_speaking"]


@pytest.mark.asyncio
async def test_reply_done_waits_for_the_audio_and_an_interruption_cancels_it() -> None:
    """Send "done" once the audio has played: earlier, the page would show Ready while the robot still talks."""
    handler = _handler(azure=True)
    seen = _recording_activity(handler)
    handler._reply_audio_ends_at = hf_mod.time.monotonic() + 0.05
    handler._mark_reply_done_when_played()
    assert seen == []
    await asyncio.sleep(0.1)
    assert seen == ["assistant_transcript_done"]

    seen.clear()
    handler._reply_audio_ends_at = hf_mod.time.monotonic() + 0.05
    handler._mark_reply_done_when_played()
    await handler._interrupt_playback()
    await asyncio.sleep(0.1)
    assert "assistant_transcript_done" not in seen


@pytest.mark.asyncio
async def test_the_users_late_words_do_not_put_the_page_back_on_thinking() -> None:
    """Azure's written-down words arrive about a second late, often while the robot already answers."""
    handler = _handler(azure=True)
    seen = _recording_activity(handler)

    await handler._take_user_text("item-1", "Salam")

    assert "user_transcription_completed" not in seen and "user_text_received" in seen


@pytest.mark.asyncio
async def test_a_line_without_a_number_says_why() -> None:
    """Too little speech: the Talk view shows the reason instead of a speaker, and the page's list keeps it."""
    handler = _handler(azure=True, prints=FakePrints(None))
    shown: list[tuple[Any, ...]] = []
    handler.set_transcript_observer(lambda *args: shown.append(args))
    _speak(handler, 2.0)
    handler._start_identify("item-1")

    await handler._queue_user_turn("item-1", "Bale", 1)
    await asyncio.gather(*handler._background_tasks)

    assert shown == [("user", "Bale", True, None, "too little speech to tell")]
    turn = handler.voices_report()["turns"][0]
    assert (turn["label"], turn["reason"], turn["speech_seconds"]) == (None, "too little speech to tell", 0.3)


@pytest.mark.asyncio
async def test_recent_turns_keep_numbers_only_newest_first_and_start_over_clears_them() -> None:
    """The Speakers page's list: label, closeness, lead and speech length; no words, no sound."""
    handler = _handler(azure=True, prints=FakePrints(VOICE_A, VOICE_B))
    for item in ("t1", "t2"):
        _speak(handler, 2.0)
        handler._start_identify(item)
        await handler._speaker_tasks[item]

    report = handler.voices_report()

    assert [voice["number"] for voice in report["voices"]] == [1, 2]
    assert [turn["label"] for turn in report["turns"]] == ["Speaker 2", "Speaker 1"]
    assert set(report["turns"][0]) == {"at", "label", "new", "reason", "score", "lead", "speech_seconds"}
    handler.reset_voices()
    assert handler.voices_report() == {"voices": [], "turns": []}


@pytest.mark.asyncio
async def test_the_speakers_page_reads_the_recent_turns(tmp_path: Path) -> None:
    """speakers.recent hands over the handler's report, or an empty one with no conversation running."""
    handler = MagicMock()
    handler.voices_report.return_value = {"voices": [{"number": 1, "turns": 3}], "turns": []}
    methods, _ = _speaker_rpc(tmp_path, handler)
    assert await methods["speakers.recent"]({}) == {"voices": [{"number": 1, "turns": 3}], "turns": []}
    methods, _ = _speaker_rpc(tmp_path, None)
    assert await methods["speakers.recent"]({}) == {"voices": [], "turns": []}


# ---- the conversation panel follows the personality
@pytest.mark.asyncio
async def test_saved_turns_are_shown_as_the_console_decides() -> None:
    """The console says whether the panel needs the personality's saved turns (yes after a switch, no on a reconnect)."""
    from reachy_mini_deeplit.conversation_store import append_turn

    config.MEMORY_ENABLED = True
    append_turn(None, "default", "user", "From before", at=1)
    handler = _handler(azure=True)
    handler._session_scope = "default"
    shown: list[tuple[Any, ...]] = []
    handler.set_transcript_observer(lambda *args: shown.append(args))
    conn = MagicMock()
    conn.conversation.item.create = AsyncMock()

    await handler._replay_conversation(conn, show=False)
    assert shown == []
    await handler._replay_conversation(conn, show=True)
    assert shown == [("user", "From before", True)]
