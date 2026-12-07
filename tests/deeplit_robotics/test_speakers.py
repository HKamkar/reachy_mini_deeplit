"""Which voice spoke each turn: the voice prints, the voices told apart in memory, and the turns of a session."""

import io
import wave
import asyncio
from types import SimpleNamespace
from typing import Any
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import numpy as np
import pytest
from realtime_fakes import VOICE_A, VOICE_B, FakePrints, event

from reachy_mini_deeplit import config as config_mod
from reachy_mini_deeplit.config import config, speakers_active, has_services_settings
from reachy_mini_deeplit.settings_store import AppSettings, read_settings, update_settings, apply_settings_to_runtime
from reachy_mini_deeplit.deeplit_robotics import speakers as speakers_mod
from reachy_mini_deeplit.deeplit_robotics.speakers import (
    Heard,
    MicRing,
    SpeakerTurns,
    SpeakerTracker,
    RecognitionError,
    RecognitionClient,
    wav_bytes,
    client_from_config,
)


@pytest.fixture(autouse=True)
def _restore_recognition_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SERVICES_URL", "SERVICES_API_KEY", "SPEAKERS_ENABLED"):
        monkeypatch.setattr(config, name, getattr(config, name))


# ---- microphone ring
def test_ring_cuts_a_turn_by_session_sample_position_across_frames() -> None:
    """Ring cuts a turn by session sample position across frames."""
    ring = MicRing(seconds=1.0)
    for value in range(5):
        ring.append(np.full(1600, value, np.int16))  # five 0.1 s frames

    turn = ring.cut(1500, 3300)

    assert ring.total == 8000
    assert turn.size == 1800
    assert (turn[0], turn[100], turn[-1]) == (0, 1, 2)


def test_ring_keeps_only_its_capacity_and_cuts_what_is_left() -> None:
    """Ring keeps only its capacity and cuts what is left."""
    ring = MicRing(seconds=0.5)  # 8000 samples
    for value in range(10):
        ring.append(np.full(1600, value, np.int16))

    assert ring.cut(0, 16000).size <= 9600
    assert ring.cut(14400, 16000)[0] == 9
    assert ring.cut(0, 100).size == 0


def test_ring_restarts_its_clock_for_a_new_session() -> None:
    """Ring restarts its clock for a new session."""
    ring = MicRing()
    ring.append(np.ones(320, np.int16))
    ring.reset()
    assert (ring.total, ring.cut(0, 320).size) == (0, 0)


def test_wav_bytes_is_16khz_mono_16bit() -> None:
    """Wav bytes is 16khz mono 16bit."""
    with wave.open(io.BytesIO(wav_bytes(np.arange(160, dtype=np.int16)))) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()) == (16000, 1, 2, 160)


# ---- the client
def _client(handler: Any) -> RecognitionClient:
    return RecognitionClient("https://rec.example/", "k" * 32, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_a_turn_goes_up_as_wav_with_the_key_and_a_print_comes_back() -> None:
    """The turn's WAV is the body; the answer's numbers become the print."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authorization"], request.content
        return httpx.Response(200, json={"embedding": [0.6, 0.8], "speech_seconds": 2.0})

    print_, seconds = await _client(handler).voiceprint(b"RIFFaudio")

    assert print_ is not None and print_.tolist() == pytest.approx([0.6, 0.8]) and seconds == 2.0
    assert (seen["url"], seen["auth"], seen["body"]) == (
        "https://rec.example/v1/voiceprint?min_seconds=0.6",
        f"Bearer {'k' * 32}",
        b"RIFFaudio",
    )


@pytest.mark.asyncio
async def test_too_little_speech_gives_no_print() -> None:
    """The service answers without numbers for a turn under a second of speech."""
    client = _client(lambda _r: httpx.Response(200, json={"embedding": None, "speech_seconds": 0.4}))
    assert await client.voiceprint(b"RIFF") == (None, 0.4)


@pytest.mark.asyncio
async def test_a_refused_key_and_an_unreachable_service_are_plain_errors() -> None:
    """Both stop the voice print and say why."""
    with pytest.raises(RecognitionError, match="refused the API key"):
        await _client(lambda _r: httpx.Response(401, json={"detail": "x"})).check()

    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(RecognitionError, match="could not be reached"):
        await _client(down).voiceprint(b"RIFF")


# ---- settings
def test_voices_are_told_apart_only_with_the_services_set_up_and_the_switch_on() -> None:
    """One address and key for all Deeplit services; the Speakers switch decides for this one."""
    config.SERVICES_URL, config.SERVICES_API_KEY, config.SPEAKERS_ENABLED = "https://r", "k" * 32, True
    assert has_services_settings() and speakers_active() and client_from_config() is not None
    config.SPEAKERS_ENABLED = False
    assert has_services_settings() and not speakers_active() and client_from_config() is None
    config.SPEAKERS_ENABLED, config.SERVICES_API_KEY = True, ""
    assert not has_services_settings() and not speakers_active()


def test_services_settings_are_saved_privately_and_applied(tmp_path: Path) -> None:
    """Saved like the Azure key: readable by the owner only."""
    update_settings(
        tmp_path,
        AppSettings(services_url="https://r.example", services_api_key="k" * 32, speakers_enabled=False),
    )
    apply_settings_to_runtime(read_settings(tmp_path))

    assert (tmp_path / "settings.json").stat().st_mode & 0o777 == 0o600
    assert (config.SERVICES_URL, config.SERVICES_API_KEY, config.SPEAKERS_ENABLED) == (
        "https://r.example",
        "k" * 32,
        False,
    )


def test_1_1_0_recognition_settings_carry_over(tmp_path: Path) -> None:
    """1.1.0 saved the address and key under recognition_*: they keep working, and the next save renames them."""
    import json

    (tmp_path / "settings.json").write_text(
        json.dumps({"version": 1, "recognition_url": "https://old.example", "recognition_api_key": "o" * 32})
    )
    assert (read_settings(tmp_path).services_url, read_settings(tmp_path).services_api_key) == (
        "https://old.example",
        "o" * 32,
    )
    update_settings(tmp_path, AppSettings(speakers_enabled=True))
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert (saved["services_url"], "recognition_url" in saved) == ("https://old.example", False)


def test_services_env_names_with_1_1_0_names_as_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """DEEPLIT_SERVICES_* first, then 1.1.0's DEEPLIT_RECOGNITION_*."""
    assert (config_mod.SERVICES_URL_ENV, config_mod.SERVICES_API_KEY_ENV) == (
        "DEEPLIT_SERVICES_URL",
        "DEEPLIT_SERVICES_API_KEY",
    )
    monkeypatch.delenv("DEEPLIT_SERVICES_URL", raising=False)
    monkeypatch.setenv("DEEPLIT_RECOGNITION_URL", "https://old.example")
    assert config_mod._env_first("DEEPLIT_SERVICES_URL", "DEEPLIT_RECOGNITION_URL") == "https://old.example"


# ---- telling voices apart
def _voice(angle_deg: float) -> np.ndarray:
    """Return a unit print at an angle in a plane: two prints' cosine is the cosine of their angle difference."""
    angle = np.radians(angle_deg)
    return np.array([np.cos(angle), np.sin(angle), 0.0], dtype=np.float32)


def test_the_first_voice_is_speaker_1_and_comes_back_as_speaker_1() -> None:
    """A first voice starts the numbering; the same voice later keeps its number."""
    tracker = SpeakerTracker()
    first = tracker.hear(_voice(0), now=0)
    again = tracker.hear(_voice(10), now=1)  # cosine 0.98
    assert (first.number, first.new, again.number, again.new) == (1, True, 1, False)


def test_a_clearly_different_voice_becomes_the_next_speaker() -> None:
    """Far from every voice heard: a new number."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    other = tracker.hear(_voice(80), now=1)  # cosine 0.17
    assert (other.number, other.new) == (2, True)
    assert tracker.hear(_voice(85), now=2).number == 2


def test_in_between_is_not_sure_and_teaches_nothing() -> None:
    """Neither close nor far: no number, and the voices heard stay as they were."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    centre = tracker.voices[0].centre.copy()
    unsure = tracker.hear(_voice(61), now=1)  # cosine 0.48: between NEW_VOICE and SAME_VOICE
    assert (unsure.number, unsure.reason) == (None, "unsure")
    assert unsure.label is None and unsure.note() is None
    assert np.allclose(tracker.voices[0].centre, centre) and len(tracker.voices) == 1


def test_a_voice_close_to_two_speakers_is_not_sure() -> None:
    """Without a clear lead over the second voice, no number is given."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    assert tracker.hear(_voice(45), now=2).number is None  # 0.71 to both


def test_at_most_four_speakers() -> None:
    """A fifth different voice is not sure, not Speaker 5."""
    tracker = SpeakerTracker()
    for index, angle in enumerate((0, 90, 180, 270)):
        assert tracker.hear(_voice(angle), now=index).new
    assert tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), now=5).number is None
    assert len(tracker.voices) == speakers_mod.MAX_SPEAKERS


def test_voices_are_forgotten_on_start_over_and_after_a_long_quiet_spell() -> None:
    """New people come in: numbering starts again."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    tracker.reset()
    assert tracker.hear(_voice(90), now=2).number == 1
    later = tracker.hear(_voice(0), now=2 + speakers_mod.FORGET_AFTER_S + 1)
    assert (later.number, later.new) == (1, True)


def test_labels_and_notes() -> None:
    """The Talk view shows "Speaker 2"; the model hears it is speaking, and when the voice is new."""
    assert Heard(2).label == "Speaker 2"
    assert Heard(2).note() == "Speaker 2 is speaking."
    assert Heard(3, new=True).note() == "Speaker 3 is speaking: a voice not heard before in this conversation."


def test_a_short_turn_joins_a_known_voice_only_when_clearly_close_and_ahead() -> None:
    """Under a second of speech: join, never start a new voice, never move a voice's average."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    tracker.hear(_voice(90), now=1)
    centre = tracker.voices[0].centre.copy()

    between = tracker.hear(_voice(45), speech_seconds=0.7, now=2)  # 0.71 to both: no lead
    joined = tracker.hear(_voice(10), speech_seconds=0.7, now=3)  # 0.98 vs 0.17: clearly Speaker 1
    stranger = tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), speech_seconds=0.7, now=4)

    assert (between.number, between.reason) == (None, "short_unsure")
    assert (joined.number, joined.new) == (1, False)
    assert (stranger.number, stranger.reason) == (None, "short_unsure")
    assert len(tracker.voices) == 2 and np.allclose(tracker.voices[0].centre, centre)


def test_with_one_voice_known_a_short_turn_must_be_as_close_as_a_full_one() -> None:
    """Nothing to lead with a single voice: a short turn joins only above SAME_VOICE."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    assert tracker.hear(_voice(62), speech_seconds=0.8, now=1).number is None  # 0.47
    assert tracker.hear(_voice(20), speech_seconds=0.8, now=2).number == 1  # 0.94


def test_full_and_unsure_turns_say_why() -> None:
    """In between: not sure; a fifth voice: four heard already."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    assert tracker.hear(_voice(61), now=1).reason == "unsure"
    for index, angle in enumerate((90, 180, 270)):
        tracker.hear(_voice(angle), now=2 + index)
    assert tracker.hear(np.array([0, 0, 1.0], dtype=np.float32), now=9).reason == "full"


# ---- the turns of a session
def _turns(
    monkeypatch: pytest.MonkeyPatch, *prints: np.ndarray | None, holds_replies: bool = False, delay: float = 0.0
) -> tuple[SpeakerTurns, FakePrints, Any]:
    service = FakePrints(*prints, delay=delay)
    monkeypatch.setattr(speakers_mod, "client_from_config", lambda: service)
    connection = MagicMock()
    connection.conversation.item.create = AsyncMock()
    turns = SpeakerTurns(lambda: connection, holds_replies=holds_replies)
    turns.start_session()
    return turns, service, connection


def _speak(turns: SpeakerTurns, seconds: float) -> None:
    """Feed the session's microphone audio, 20 ms a frame."""
    for _ in range(int(seconds * 50)):
        turns.hear(np.full(320, 1000, np.int16))


async def _turn(turns: SpeakerTurns, item_id: str, seconds: float = 2.0) -> Heard | None:
    turns.on_event(event("input_audio_buffer.speech_started", item_id=item_id))
    _speak(turns, seconds)
    turns.on_event(event("input_audio_buffer.speech_stopped", item_id=item_id))
    return await turns.speaker_for(item_id)


@pytest.mark.asyncio
async def test_the_turn_is_cut_by_when_its_events_arrive_and_sent_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Azure's audio_*_ms run 1.5x ahead of the audio sent, so the cut follows the events' arrival instead."""
    turns, service, _ = _turns(monkeypatch, VOICE_A)
    _speak(turns, 1.0)
    turns.on_event(event("input_audio_buffer.speech_started", audio_start_ms=999_999))
    _speak(turns, 2.0)
    turns.on_event(event("input_audio_buffer.speech_stopped", audio_end_ms=999_999))
    turns.on_event(event("input_audio_buffer.speech_stopped"))  # told twice: still one voice print

    heard = await turns.speaker_for("item-1")

    assert heard is not None and (heard.number, heard.new) == (1, True)
    assert len(service.sent) == 1
    samples = (len(service.sent[0]) - 44) // 2  # WAV header is 44 bytes
    expected = 2.0 + speakers_mod.TURN_START_LEAD_S - speakers_mod.TURN_END_TRAIL_S + speakers_mod.TURN_PREROLL_S
    assert samples == int(round(expected * 16000))


@pytest.mark.asyncio
async def test_two_voices_get_two_numbers_and_come_back_as_themselves(monkeypatch: pytest.MonkeyPatch) -> None:
    """A, B, A: Speaker 1, Speaker 2 (new), Speaker 1 again."""
    turns, _, _ = _turns(monkeypatch, VOICE_A, VOICE_B, VOICE_A)

    heard = [await _turn(turns, item) for item in ("t1", "t2", "t3")]

    assert [(h.label, h.new) for h in heard if h] == [("Speaker 1", True), ("Speaker 2", True), ("Speaker 1", False)]


@pytest.mark.asyncio
async def test_a_reply_that_waits_gets_the_note_right_after_the_users_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """Where the backend holds replies, the note follows the user's item, and only then may the reply start."""
    turns, _, connection = _turns(monkeypatch, VOICE_A, holds_replies=True, delay=0.05)
    assert turns.replies_wait
    turns.on_event(event("input_audio_buffer.speech_started"))
    _speak(turns, 2.0)
    turns.on_event(event("input_audio_buffer.speech_stopped"))

    assert await turns.note_before_reply("item-1") is True

    kwargs = connection.conversation.item.create.await_args.kwargs
    assert kwargs["previous_item_id"] == "item-1"
    assert kwargs["item"]["role"] == "system"
    assert kwargs["item"]["content"][0]["text"] == (
        "Speaker 1 is speaking: a voice not heard before in this conversation."
    )


@pytest.mark.asyncio
async def test_only_the_newest_turn_gets_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    """Someone spoke again while the voice print was on its way: that newer turn answers both."""
    turns, _, connection = _turns(monkeypatch, VOICE_A, holds_replies=True, delay=0.05)
    turns.on_event(event("input_audio_buffer.speech_started"))
    _speak(turns, 2.0)
    turns.on_event(event("input_audio_buffer.speech_stopped"))
    waiting = asyncio.create_task(turns.note_before_reply("item-1"))
    turns.on_event(event("input_audio_buffer.speech_started", item_id="item-2"))

    assert await waiting is False
    connection.conversation.item.create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("prints", "reason"), [((None,), "too little speech to tell"), ((), "unavailable")])
async def test_no_number_means_no_note_but_the_reply_goes_ahead(
    monkeypatch: pytest.MonkeyPatch, prints: tuple[None, ...], reason: str
) -> None:
    """Too little speech, or the service down: the turn says why, and the robot still answers."""
    turns, service, connection = _turns(monkeypatch, *prints, holds_replies=True)
    if not prints:

        async def down(_audio: bytes) -> tuple[np.ndarray, float]:
            raise RecognitionError("the voice-print service could not be reached")

        service.voiceprint = down
    heard = await _turn(turns, "item-1")

    assert await turns.note_before_reply("item-1") is True
    connection.conversation.item.create.assert_not_awaited()
    assert heard is not None and heard.number is None
    assert reason.split()[0] in str(heard.transcript_fields().get("speaker_reason"))


@pytest.mark.asyncio
async def test_without_waiting_the_note_follows_the_reply_and_a_refusal_stops_the_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No waiting on Pollen's servers; a note they refuse is no error to show, and no more are sent."""
    turns, _, connection = _turns(monkeypatch, VOICE_A, VOICE_A)
    assert not turns.replies_wait

    await _turn(turns, "item-1")

    kwargs = connection.conversation.item.create.await_args.kwargs
    assert "previous_item_id" not in kwargs
    assert kwargs["item"]["content"][0]["text"].startswith(
        "The user's last words before this were spoken by Speaker 1"
    )
    refusal = event("error", error=SimpleNamespace(code="x", message="no", event_id=kwargs["event_id"]))
    assert turns.on_event(refusal) is True
    connection.conversation.item.create.reset_mock()
    await _turn(turns, "item-2")
    connection.conversation.item.create.assert_not_awaited()
    assert turns.on_event(event("error")) is False  # other errors are the handler's to show


@pytest.mark.asyncio
async def test_with_voices_off_nothing_is_kept_or_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """No client: no audio kept, no turn identified, no speaker for the Talk view."""
    monkeypatch.setattr(speakers_mod, "client_from_config", lambda: None)
    turns = SpeakerTurns(lambda: None, holds_replies=True)
    turns.start_session()

    assert not turns.replies_wait
    assert await _turn(turns, "item-1") is None
    assert not turns.pending("item-1")


@pytest.mark.asyncio
async def test_recent_turns_keep_numbers_only_newest_first_and_start_over_clears_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Speakers page's list: label, closeness, lead and speech length; no words, no sound."""
    turns, _, _ = _turns(monkeypatch, VOICE_A, VOICE_B, None)
    for item in ("t1", "t2", "t3"):
        await _turn(turns, item)

    report = turns.report()

    assert [voice["number"] for voice in report["voices"]] == [1, 2]
    recent = report["turns"]
    assert [turn["label"] for turn in recent] == [None, "Speaker 2", "Speaker 1"]
    assert (recent[0]["reason"], recent[0]["speech_seconds"]) == ("too little speech to tell", 0.3)
    assert set(recent[0]) == {"at", "label", "new", "reason", "score", "lead", "speech_seconds"}
    turns.reset()
    assert turns.report() == {"voices": [], "turns": []}
