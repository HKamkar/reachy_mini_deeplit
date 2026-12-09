"""Which voice spoke each turn: the voice prints, the voices told apart in memory, and the turns of a session."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import numpy as np
import pytest
from realtime_fakes import VOICE_A, VOICE_B, FakePrints, event

from reachy_mini_deeplit.deeplit_robotics import speakers as speakers_mod
from reachy_mini_deeplit.deeplit_robotics.speakers import (
    Heard,
    SpeakerTurns,
    SpeakerTracker,
    RecognitionError,
    RecognitionClient,
)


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
async def test_a_refused_key_and_an_unreachable_service_are_plain_errors() -> None:
    """Both stop the voice print and say why."""
    with pytest.raises(RecognitionError, match="refused the API key"):
        await _client(lambda _r: httpx.Response(401, json={"detail": "x"})).check()

    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(RecognitionError, match="could not be reached"):
        await _client(down).voiceprint(b"RIFF")


# ---- telling voices apart
def _voice(angle_deg: float) -> np.ndarray:
    """Return a unit print at an angle in a plane: two prints' cosine is the cosine of their angle difference."""
    angle = np.radians(angle_deg)
    return np.array([np.cos(angle), np.sin(angle), 0.0], dtype=np.float32)


def test_in_between_is_not_sure_and_teaches_nothing() -> None:
    """Neither close nor far: no number, and the voices heard stay as they were."""
    tracker = SpeakerTracker()
    tracker.hear(_voice(0), now=0)
    centre = tracker.voices[0].centre.copy()
    unsure = tracker.hear(_voice(61), now=1)  # cosine 0.48: between NEW_VOICE and SAME_VOICE
    assert (unsure.number, unsure.reason) == (None, "unsure")
    assert unsure.label is None and unsure.note() is None
    assert np.allclose(tracker.voices[0].centre, centre) and len(tracker.voices) == 1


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
