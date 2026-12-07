"""Which voice spoke each user turn: "Speaker 1", "Speaker 2", without knowing who anyone is.

Deeplit's voice-print service (on Azure Container Apps, at the Deeplit services address) turns one turn's audio into
a voice print and keeps nothing. ``SpeakerTracker`` compares each print with the voices heard so far in this
conversation, in memory only: nothing is saved, and the voices are forgotten when the app restarts, on "Start over",
or after a long quiet spell. It works the same on every realtime backend.

``SpeakerTurns`` is what a handler uses:

- audio in: ``hear`` takes every microphone frame the session is sent, and ``on_event`` the session's speech
  events, which mark where each turn lies in that audio. At the end of a turn its audio goes to ``identify``, the one
  place where a turn's audio becomes a speaker.
- label out: ``speaker_for`` returns the ``Heard`` of a user turn. The Talk view's label, the note the model gets and
  the Speakers page's list all come from it.
"""

import io
import time
import wave
import asyncio
import logging
from typing import TYPE_CHECKING, Any
from collections import deque
from dataclasses import field, dataclass
from collections.abc import Callable

import httpx
import numpy as np
from numpy.typing import NDArray
from openai.types.realtime import RealtimeServerEvent, RealtimeConversationItemSystemMessageParam

from reachy_mini_deeplit.config import config, speakers_active


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection


logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# How long one voice print may take before the robot replies without knowing the voice.
IDENTIFY_TIMEOUT_S = 1.5
# The turn as the server cut it, plus a little before: voice detection starts a moment into the first word.
TURN_PREROLL_S = 0.15
# Prints are asked for from this much speech on; under a second they only join a voice already known well.
MIN_PRINT_SECONDS = 0.6
# A turn longer than this is identified from its last part: enough for a voice print, a small upload.
MAX_IDENTIFY_SECONDS = 15.0
# A turn is cut from the session's audio by when its speech events arrive, not by the server's audio_start_ms /
# audio_end_ms: Azure's ran 1.5 times ahead of the audio sent (it counts the 24 kHz input as 16 kHz; seen live
# 2026-12-06). Server VAD reports speech about 0.3 s into it (prefix padding) and its end after 0.5 s of silence;
# the extra margins cover the network.
TURN_START_LEAD_S = 0.5
TURN_END_TRAIL_S = 0.4
# Event ids of the "which voice is speaking" notes, so a server that refuses them is not shown as an error.
SPEAKER_NOTE_EVENT_PREFIX = "deeplit_speaker_"
# Voice prints kept per session, by user turn.
MAX_TURNS = 32

# Cosine thresholds for CAM++ prints (3D-Speaker, VoxCeleb), to be set from real recordings. Tuned on synthetic
# voices, also made quieter, noisier and shorter like the robot hears them (2026-12-06): with 2 voices no turn went
# to the wrong voice at any setting; with 3, these mixed up the fewest (about 1 turn in 8), at the cost of a person
# now and then getting a second number. Mixing people up defeats the purpose; an extra number is milder.
SAME_VOICE = 0.50
NEW_VOICE = 0.45
# The best voice must lead the second by this much to count as that voice.
LEAD = 0.05
MAX_SPEAKERS = 4
# A turn under this much speech gives a noisier print: it may only join a voice already heard, when clearly close
# and clearly ahead of the others, and never starts a new one or changes a voice. On synthetic voices (0.5-1 s of
# speech, quiet and noisy) this labelled half of the short turns and none wrongly.
FULL_TURN_S = 1.0
SHORT_SAME_VOICE = 0.45
SHORT_LEAD = 0.15
# A voice's average stops moving much after this many turns, so one odd turn cannot drag it away.
MAX_WEIGHT = 20
FORGET_AFTER_S = 30 * 60

# Why a turn has no number, as the Talk view and the Speakers page say it.
NO_NUMBER_REASONS = {
    "too_short": "too little speech to tell",
    "short_unsure": "too short to be sure",
    "unsure": "not sure who",
    "full": "4 voices heard already",
    "unavailable": "voice service unavailable",
    "slow": "voice service too slow",
}


class RecognitionError(RuntimeError):
    """The service refused a request or could not be reached; the message is the service's own."""


def wav_bytes(samples: NDArray[np.int16], rate: int = SAMPLE_RATE) -> bytes:
    """Return 16-bit mono WAV bytes for the samples."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(np.asarray(samples, dtype="<i2").tobytes())
    return buffer.getvalue()


class MicRing:
    """The last few seconds of microphone audio sent to the session, addressable by sample position.

    Position 0 is the first sample the session received, so a turn can be cut out by where it started and ended.
    """

    def __init__(self, seconds: float = 30.0) -> None:
        """Keep up to ``seconds`` of audio."""
        self._capacity = int(seconds * SAMPLE_RATE)
        self._chunks: deque[NDArray[np.int16]] = deque()
        self._kept = 0
        self.total = 0  # samples received since the session started

    def reset(self) -> None:
        """Start the clock again for a new session."""
        self._chunks.clear()
        self._kept = 0
        self.total = 0

    def append(self, samples: NDArray[np.int16]) -> None:
        """Add one microphone frame."""
        if samples.size == 0:
            return
        self._chunks.append(samples.copy())
        self._kept += samples.size
        self.total += samples.size
        while self._kept - self._chunks[0].size >= self._capacity:
            self._kept -= self._chunks.popleft().size

    def cut(self, start: int, end: int) -> NDArray[np.int16]:
        """Return samples [start, end) of the session's audio, as much of it as is still kept."""
        first = self.total - self._kept
        start, end = max(start, first), min(end, self.total)
        if end <= start:
            return np.zeros(0, np.int16)
        kept = np.concatenate(list(self._chunks)) if len(self._chunks) > 1 else self._chunks[0]
        return kept[start - first : end - first]


class RecognitionClient:
    """Calls the voice-print service over HTTPS with its API key."""

    def __init__(self, url: str, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """Remember where the service is."""
        self._url = url.strip().rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}
        self._transport = transport

    async def _post(
        self, path: str, body: bytes, timeout: float, params: dict[str, str] | None = None
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                base_url=self._url, headers=self._headers, timeout=timeout, transport=self._transport
            ) as client:
                response = await client.post(path, content=body, headers={"Content-Type": "audio/wav"}, params=params)
        except httpx.HTTPError as exc:
            raise RecognitionError(f"the voice-print service could not be reached: {exc}") from exc
        if response.status_code == 401:
            raise RecognitionError("the voice-print service refused the API key")
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail") or response.text
            except ValueError:
                detail = response.text
            raise RecognitionError(str(detail))
        return response

    async def voiceprint(
        self, audio_wav: bytes, timeout: float = IDENTIFY_TIMEOUT_S
    ) -> tuple[NDArray[np.float32] | None, float]:
        """Return a turn's voice print (None with too little speech) and how many seconds of speech it held."""
        params = {"min_seconds": str(MIN_PRINT_SECONDS)}
        answer = (await self._post("/v1/voiceprint", audio_wav, timeout, params)).json()
        embedding = answer.get("embedding")
        print_ = None if embedding is None else np.asarray(embedding, dtype=np.float32)
        return print_, float(answer.get("speech_seconds") or 0.0)

    async def check(self) -> None:
        """Raise RecognitionError unless the service answers with this key (a second of silence: no print)."""
        await self._post("/v1/voiceprint", wav_bytes(np.zeros(SAMPLE_RATE, np.int16)), 10.0)


def services_client() -> RecognitionClient | None:
    """Return a client for Deeplit's services (one address and key for all), or None when they are not set up."""
    url, key = (config.SERVICES_URL or "").strip(), (config.SERVICES_API_KEY or "").strip()
    return RecognitionClient(url, key) if url and key else None


def client_from_config() -> RecognitionClient | None:
    """Return the client the conversation uses to tell voices apart, or None when that is off."""
    return services_client() if speakers_active() else None


@dataclass
class Voice:
    """One voice heard in this conversation: its number and the running average of its prints."""

    number: int
    centre: NDArray[np.float32]
    turns: int = 1


@dataclass(frozen=True)
class Heard:
    """Which voice spoke a turn, how close it came, and why there is no number when there is none."""

    number: int | None  # None: not sure
    new: bool = False
    score: float = 0.0
    second: float = -1.0
    speech_seconds: float | None = None
    reason: str | None = None  # a NO_NUMBER_REASONS key when number is None

    def to_json(self) -> dict[str, object]:
        """Return the turn for the Speakers page (numbers only, no audio and no words)."""
        return {
            "label": self.label,
            "new": self.new,
            "reason": NO_NUMBER_REASONS.get(self.reason or "") if self.number is None else None,
            "score": round(self.score, 2) if self.score > -1 else None,
            "lead": round(self.score - self.second, 2) if self.second > -1 and self.score > -1 else None,
            "speech_seconds": None if self.speech_seconds is None else round(self.speech_seconds, 1),
        }

    @property
    def label(self) -> str | None:
        """Return what the Talk view shows, or None when not sure."""
        return f"Speaker {self.number}" if self.number is not None else None

    def transcript_fields(self) -> dict[str, str]:
        """Return what the Talk view shows beside the user's line: the speaker, or why there is none."""
        if self.label is not None:
            return {"speaker": self.label}
        reason = NO_NUMBER_REASONS.get(self.reason or "")
        return {"speaker_reason": reason} if reason else {}

    def note(self) -> str | None:
        """Return the note the model gets after the user's words, or None when not sure."""
        if self.number is None:
            return None
        if self.new:
            return f"Speaker {self.number} is speaking: a voice not heard before in this conversation."
        return f"Speaker {self.number} is speaking."


@dataclass
class SpeakerTracker:
    """The voices heard so far, in memory."""

    voices: list[Voice] = field(default_factory=list)
    last_heard: float = 0.0

    def reset(self) -> None:
        """Forget every voice: the next one is Speaker 1 again."""
        self.voices.clear()

    def hear(
        self, print_: NDArray[np.floating], speech_seconds: float | None = None, now: float | None = None
    ) -> Heard:
        """Return which voice spoke a turn, and learn from it when sure."""
        now = time.monotonic() if now is None else now
        if self.voices and now - self.last_heard > FORGET_AFTER_S:
            self.reset()
        self.last_heard = now
        vector = _unit(np.asarray(print_, dtype=np.float32))
        scores = sorted(((float(vector @ voice.centre), voice) for voice in self.voices), key=lambda x: -x[0])
        best, voice = scores[0] if scores else (-1.0, None)
        second = scores[1][0] if len(scores) > 1 else -1.0
        heard: dict[str, Any] = {"score": best, "second": second, "speech_seconds": speech_seconds}

        if speech_seconds is not None and speech_seconds < FULL_TURN_S:
            # With one voice known there is nothing to lead: a short turn must then be as close as a full one.
            close = SHORT_SAME_VOICE if len(self.voices) > 1 else SAME_VOICE
            if voice is not None and best >= close and best - second >= SHORT_LEAD:
                return Heard(voice.number, **heard)
            return Heard(None, reason="short_unsure", **heard)
        if voice is not None and best >= SAME_VOICE and best - second >= LEAD:
            weight = min(voice.turns, MAX_WEIGHT)
            voice.centre = _unit(voice.centre * weight + vector)
            voice.turns += 1
            return Heard(voice.number, **heard)
        if best < NEW_VOICE:
            if len(self.voices) < MAX_SPEAKERS:
                number = len(self.voices) + 1
                self.voices.append(Voice(number=number, centre=vector))
                return Heard(number, new=True, **heard)
            return Heard(None, reason="full", **heard)
        return Heard(None, reason="unsure", **heard)

    def summary(self) -> list[dict[str, int]]:
        """Return each voice heard and how many turns it was sure of."""
        return [{"number": voice.number, "turns": voice.turns} for voice in self.voices]


def _unit(vector: NDArray[np.float32]) -> NDArray[np.float32]:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


class SpeakerTurns:
    """Which voice spoke each user turn of a handler's realtime sessions (see the module docstring)."""

    def __init__(
        self, connection: Callable[[], "AsyncRealtimeConnection | None"], *, holds_replies: bool = False
    ) -> None:
        """Send the model's notes over ``connection()``; ``holds_replies``: the backend can wait for the speaker."""
        self._connection = connection
        self._holds_replies = holds_replies
        self._client: RecognitionClient | None = None
        # Set for a session whose replies the handler starts itself, once the turn's speaker is known.
        self.replies_wait = False
        self._ring = MicRing()
        self._turn_starts: dict[str, int] = {}
        self._turns: dict[str, asyncio.Task[Heard | None]] = {}
        self._newest_turn: str | None = None
        self._notes_ok = True
        # The voices heard so far are kept across sessions; the last turns' results feed the Speakers page.
        self._tracker = SpeakerTracker()
        self._recent: deque[dict[str, object]] = deque(maxlen=20)

    def start_session(self) -> None:
        """Take up the current settings for a new session and forget the last session's turns."""
        self._client = client_from_config()
        self.replies_wait = self._holds_replies and self._client is not None
        self._ring.reset()
        self._turn_starts.clear()
        for task in self._turns.values():
            task.cancel()
        self._turns.clear()
        self._newest_turn = None
        self._notes_ok = True

    def hear(self, frame: NDArray[np.int16]) -> None:
        """Keep one mono 16 kHz microphone frame the session is sent."""
        if self._client is not None:
            self._ring.append(frame)

    def on_event(self, event: RealtimeServerEvent) -> bool:
        """Follow the session's turns; return True for a refused speaker note, which is no error to show."""
        if event.type == "input_audio_buffer.speech_started":
            self._newest_turn = event.item_id
            if self._client is not None:
                self._turn_starts[event.item_id] = max(0, self._ring.total - int(TURN_START_LEAD_S * SAMPLE_RATE))
        elif event.type == "input_audio_buffer.speech_stopped":
            self._turn_ended(event.item_id)
        elif event.type == "error" and (event.error.event_id or "").startswith(SPEAKER_NOTE_EVENT_PREFIX):
            if self._notes_ok:
                logger.info("The realtime server refused a speaker note (%s); not sending more", event.error.message)
            self._notes_ok = False
            return True
        return False

    def _turn_ended(self, item_id: str) -> None:
        client = self._client
        if client is None or item_id in self._turns:
            return
        longest = int(MAX_IDENTIFY_SECONDS * SAMPLE_RATE)
        end = self._ring.total - int(TURN_END_TRAIL_S * SAMPLE_RATE)
        start = self._turn_starts.pop(item_id, end - longest)
        end = max(end, start)
        start = max(start - int(TURN_PREROLL_S * SAMPLE_RATE), end - longest)
        audio = self._ring.cut(start, end)
        logger.debug(
            "Voice print for %s: %.2f-%.2f s of the session, %d samples",
            item_id,
            start / SAMPLE_RATE,
            end / SAMPLE_RATE,
            audio.size,
        )
        self._turns[item_id] = asyncio.create_task(self.identify(item_id, audio, client))
        while len(self._turns) > MAX_TURNS:
            self._turns.pop(next(iter(self._turns)))

    async def identify(self, item_id: str, audio: NDArray[np.int16], client: RecognitionClient) -> Heard | None:
        """Tell which voice spoke a turn's audio; without a number, say why."""
        if not audio.size:
            return None
        try:
            print_, speech = await client.voiceprint(wav_bytes(audio))
        except Exception as exc:
            # The turn only goes without a number: the conversation carries on.
            logger.warning("Voice print failed: %s", exc)
            heard = Heard(None, reason="unavailable")
        else:
            if print_ is None:
                heard = Heard(None, reason="too_short", speech_seconds=speech)
            else:
                heard = self._tracker.hear(print_, speech)
                logger.info(
                    "Voice of the turn: %s (score %.2f, lead %.2f, %.1f s%s)",
                    heard.label or heard.reason,
                    heard.score,
                    heard.score - heard.second,
                    speech,
                    ", new" if heard.new else "",
                )
        self._recent.append({"at": int(time.time() * 1000), **heard.to_json()})
        if not self.replies_wait:
            # The reply is already on its way: tell the model for the turns that follow.
            await self._tell_model(item_id, heard, after_reply=True)
        return heard

    def pending(self, item_id: str) -> bool:
        """Return whether the turn's voice print is still on its way."""
        task = self._turns.get(item_id)
        return task is not None and not task.done()

    async def speaker_for(self, item_id: str) -> Heard | None:
        """Return which voice spoke a user turn, waiting for its voice print; None with voices off."""
        task = self._turns.get(item_id)
        if task is None:
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(task), IDENTIFY_TIMEOUT_S + 0.5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return Heard(None, reason="slow")

    async def note_before_reply(self, item_id: str) -> bool:
        """Tell the model who spoke, right after the user's words; return False when a newer turn takes the reply."""
        speaker = await self.speaker_for(item_id)
        if self._newest_turn not in (None, item_id):
            return False
        await self._tell_model(item_id, speaker, after_reply=False)
        return True

    async def _tell_model(self, item_id: str, speaker: Heard | None, *, after_reply: bool) -> None:
        note = speaker.note() if speaker is not None else None
        connection = self._connection()
        if speaker is None or note is None or connection is None or not self._notes_ok:
            return
        event_id = f"{SPEAKER_NOTE_EVENT_PREFIX}{item_id}"[:64]
        try:
            if after_reply:
                note = f"The user's last words before this were spoken by {speaker.label}."
                if speaker.new:
                    note += " That voice had not been heard before in this conversation."
                await connection.conversation.item.create(item=_system_note(note), event_id=event_id)
            else:
                await connection.conversation.item.create(
                    item=_system_note(note), event_id=event_id, previous_item_id=item_id
                )
        except Exception as exc:
            logger.debug("Could not add the speaker note: %s", exc)

    def report(self) -> dict[str, object]:
        """Return the voices heard so far and the last turns' results, newest first (numbers only)."""
        return {"voices": self._tracker.summary(), "turns": list(reversed(self._recent))}

    def reset(self) -> None:
        """Forget the voices heard so far: the next one is Speaker 1 again."""
        self._tracker.reset()
        self._recent.clear()
        logger.info("Voices forgotten; the next one is Speaker 1")


def _system_note(text: str) -> RealtimeConversationItemSystemMessageParam:
    return {"type": "message", "role": "system", "content": [{"type": "input_text", "text": text}]}
