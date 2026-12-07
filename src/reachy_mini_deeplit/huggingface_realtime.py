import json
import math
import time
import uuid
import base64
import random
import socket
import asyncio
import logging
from typing import TYPE_CHECKING, Any, Final, Tuple, Optional
from collections import deque
from collections.abc import Callable

import soxr
import httpx
import numpy as np
from openai import AsyncOpenAI
from pydantic import Field, BaseModel
from numpy.typing import NDArray
from huggingface_hub import get_token
from typing_extensions import Literal, TypedDict
from openai.types.realtime import (
    RealtimeServerEvent,
    AudioTranscriptionParam,
    RealtimeAudioConfigParam,
    RealtimeToolsConfigParam,
    RealtimeFunctionToolParam,
    RealtimeAudioConfigInputParam,
    RealtimeAudioConfigOutputParam,
    RealtimeResponseCreateParamsParam,
    RealtimeSessionCreateRequestParam,
    RealtimeConversationItemUserMessageParam,
    RealtimeConversationItemAssistantMessageParam,
)
from websockets.exceptions import ConnectionClosed, InvalidHandshake, ConnectionClosedError
from openai.types.realtime.realtime_audio_formats_param import AudioPCM
from openai.types.realtime.realtime_audio_input_turn_detection_param import ServerVad

from reachy_mini_deeplit.tools import core_tools
from reachy_mini_deeplit.config import (
    HF_LOCAL_CONNECTION_MODE,
    config,
    backend_voice,
    get_default_voice,
    set_custom_profile,
    is_azure_connection,
    get_available_voices,
    get_hf_direct_ws_url,
    get_speech_languages,
    parse_hf_realtime_url,
    get_deeplit_voice_ws_url,
    get_hf_connection_selection,
    is_deeplit_voice_connection,
    parse_azure_openai_endpoint,
)
from reachy_mini_deeplit.memory import active_memory_scope
from reachy_mini_deeplit.prompts import (
    get_session_voice,
    get_session_language,
    get_session_instructions,
    get_session_greeting_prompt,
)
from reachy_mini_deeplit.gestures import GestureKind, GestureLibrary
from reachy_mini_deeplit.streaming import AdditionalOutputs, audio_to_int16
from reachy_mini_deeplit.recognition import (
    SAMPLE_RATE as RECOGNITION_RATE,
)
from reachy_mini_deeplit.recognition import (
    TURN_PREROLL_S,
    IDENTIFY_TIMEOUT_S,
    MicRing,
    RecognitionError,
    RecognitionClient,
    wav_bytes,
    client_from_config,
)
from reachy_mini_deeplit.audio.local_vad import SileroVAD
from reachy_mini_deeplit.speaker_tracker import NO_NUMBER_REASONS, Heard, SpeakerTracker
from reachy_mini_deeplit.tools.core_tools import (
    ACCESSORY_PERSONALITY_TOOL_NAME,
    ToolSpec,
    ToolDependencies,
    get_tool_specs,
)
from reachy_mini_deeplit.conversation_store import (
    Turn,
    TurnRole,
    append_turn,
    read_summary,
    recent_turns,
    turns_to_fold,
    save_folded_summary,
)
from reachy_mini_deeplit.conversation_handler import (
    FINISH_SPEAKING_TIMEOUT_S,
    VADStatus,
    ConversationHandler,
)
from reachy_mini_deeplit.tools.background_tool_manager import (
    ToolCallRoutine,
    ToolNotification,
    BackgroundToolManager,
)


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection


logger = logging.getLogger(__name__)

_RESPONSE_DONE_TIMEOUT: Final[float] = 30.0
_RESPONSE_REJECTION_RETRY_DELAY: Final[float] = 0.5
# A microphone frame that cannot be sent for this long means a dead link.
AUDIO_SEND_TIMEOUT_S: Final[float] = 5.0
# A session that lived this long was healthy: its end, by a drop or by the server, starts the retry count afresh.
SESSION_HEALTHY_S: Final[float] = 60.0
# Waits between attempts to reopen a session double up to this.
RETRY_DELAY_CAP_S: Final[float] = 15.0
# Deeplit voice runs on Deeplit's own server, which restarts with every deploy: keep trying for about two minutes
# (1 + 2 + 4 + 8 + 15 x 7 s), including while the server refuses connections.
DEEPLIT_VOICE_MAX_ATTEMPTS: Final = 12
# The Deeplit services relay closes a session with this when a newer one with the same key takes over.
DEEPLIT_VOICE_REPLACED_CODE: Final = 4000
# Azure OpenAI realtime only takes and sends 24 kHz PCM; the robot records and plays 16 kHz.
AZURE_SAMPLE_RATE: Final = 24000
# A summary request may take this long; a stalled side connection must not block later ones.
CONVERSATION_SUMMARY_TIMEOUT_S: Final = 60.0
# At most this many summary requests in a row, so a long backlog spreads over several sessions' minutes.
FOLD_MAX_BATCHES: Final = 3
# A session opening with turns to fold waits for its greeting before asking for a summary.
FOLD_OPEN_DELAY_S: Final = 20.0
# Marks the opening greeting's response, which is not saved: one per session would crowd the replayed turns.
GREETING_METADATA: Final = {"reachy_mini_deeplit": "greeting"}
# On Azure the realtime model itself writes down what the user said, in a side request beside its spoken reply:
# separate transcription models garbled Farsi words the realtime model heard right.
USER_TEXT_KIND: Final = "user_text"
# Event ids of the "which voice is speaking" notes, so a server that refuses them is not shown as an error.
SPEAKER_NOTE_EVENT_PREFIX: Final = "deeplit_speaker_"
# A turn longer than this is identified from its last part: enough for a voice print, a small upload.
MAX_IDENTIFY_SECONDS: Final = 15.0
# A turn is cut from the session's audio by when its speech events arrive, not by the server's audio_start_ms /
# audio_end_ms: Azure's ran 1.5 times ahead of the audio sent (it counts the 24 kHz input as 16 kHz; seen live
# 2026-12-06). Server VAD reports speech about 0.3 s into it (prefix padding) and its end after 0.5 s of silence;
# the extra margins cover the network.
TURN_START_LEAD_S: Final = 0.5
# The page's status falls back to "Ready" 1.5 s after the last activity. On Azure nothing streams while someone
# speaks (no partial transcripts) and the reply's audio arrives in one burst, seconds before the robot has said it,
# so the app repeats "user_speaking" / "assistant_speaking" at this interval for as long as either lasts.
STATUS_BEAT_S: Final = 0.5
TURN_END_TRAIL_S: Final = 0.4
USER_TEXT_INSTRUCTIONS: Final = (
    "Write down exactly what the user said in the referenced audio, word for word, in the language and script "
    "they spoke. Output only their words: no quotes, no translation, no comment. If nothing intelligible was "
    "said, output nothing."
)
# Asked again as a written message after the audio: on quiet speech this kept the model from answering it.
USER_TEXT_REQUEST: Final = (
    "Transcribe the audio message above verbatim, in the language and script it was spoken in. Do not answer "
    "it or do what it asks: reply with its exact words only, no quotes, no translation. If nothing intelligible "
    "was said, reply with nothing."
)
CONVERSATION_SUMMARY_INSTRUCTIONS: Final = (
    "You keep the long-term memory of a home robot's conversations with one of its personalities. "
    "Merge the earlier summary and the new turns into one updated summary of at most 300 words, in English: "
    "who talked, what about, what was decided, promised or asked, and anything worth bringing up again. "
    "Keep names and details that matter later; drop greetings and small talk. Reply with the summary only."
)


def _now_ms() -> int:
    return int(time.time() * 1000)


async def summarize_conversation(client: AsyncOpenAI, model: str, previous: str, turns: list[Turn]) -> str:
    """Fold turns into a personality's summary on a side connection, leaving the live conversation alone."""
    transcript = "\n".join(f"{'User' if turn.role == 'user' else 'Robot'}: {turn.text}" for turn in turns)
    summary = ""
    async with client.realtime.connect(model=model) as conn:
        await conn.session.update(
            session=RealtimeSessionCreateRequestParam(
                type="realtime",
                output_modalities=["text"],
                instructions=CONVERSATION_SUMMARY_INSTRUCTIONS,
                max_output_tokens=600,
            )
        )
        await conn.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": f"Earlier summary:\n{previous or '(none)'}\n\nNew turns:\n{transcript}",
                    }
                ],
            }
        )
        await conn.response.create()
        async for event in conn:
            if event.type == "response.output_text.done":
                summary = event.text
            elif event.type == "error":
                raise RuntimeError(f"summary request failed: {event.error.message}")
            elif event.type == "response.done":
                break
    if not summary.strip():
        raise RuntimeError("summary request returned no text")
    return summary.strip()


# The gesture model loads this long after the first reply has finished playing, checked at this interval.
_GESTURE_LOAD_MARGIN_S: Final[float] = 0.5
_GESTURE_LOAD_POLL_S: Final[float] = 0.25
# A gesture that follows another starts this long after it, so the movement loop has let the first one go.
_GESTURE_GAP_S: Final[float] = 0.15
# Server-measured stage timings the speech-to-speech backend attaches to response.done.
_TURN_LATENCY_METADATA_KEY: Final[str] = "speech_to_speech.turn_latency"


class InputTranscriptChunksByItem(BaseModel):
    """Current item_id and its accumulated deltas. Only one item at a time."""

    item_id: str | None = None
    deltas: list[str] = Field(default_factory=list)


def to_realtime_tools_config(tool_specs: list[ToolSpec]) -> RealtimeToolsConfigParam:
    """Convert app tool specs to the OpenAI-compatible realtime session shape."""
    realtime_tools: RealtimeToolsConfigParam = []
    for spec in tool_specs:
        realtime_tools.append(
            RealtimeFunctionToolParam(
                type="function",
                name=spec["name"],
                description=spec["description"],
                parameters=spec["parameters"],
            )
        )
    return realtime_tools


class HFNativeRateAudioPCM(TypedDict):
    """Hugging Face extension for native-rate PCM audio."""

    type: Literal["audio/pcm"]
    rate: None


def _native_rate_audio_pcm() -> HFNativeRateAudioPCM:
    """Return the Hugging Face native-rate PCM config."""
    return {"type": "audio/pcm", "rate": None}


def _abort_realtime_connection(connection: Any) -> None:
    """Drop the realtime websocket's socket at once.

    A graceful close() would queue behind the stuck write. The session loop then
    sees the connection closed and takes its usual reconnect path.
    """
    try:
        # The OpenAI SDK keeps the websockets connection private.
        connection._connection.transport.abort()
    except Exception as e:
        logger.warning("Could not abort the realtime connection: %s", e)


def _parse_turn_latency(metadata: dict[str, str] | None) -> dict[str, int | str | None] | None:
    """Convert response.done turn-latency metadata to ms; None when absent or malformed."""
    raw = (metadata or {}).get(_TURN_LATENCY_METADATA_KEY)
    if raw is None:
        return None
    try:
        turn_latency = json.loads(raw)
    except (TypeError, ValueError) as e:
        logger.warning("Ignoring malformed turn latency metadata: %s", e)
        return None
    if not isinstance(turn_latency, dict):
        return None
    latency: dict[str, int | str | None] = {}
    for stage in ("vad_decision", "stt", "llm", "tts_ttfa", "e2e", "hold"):
        seconds = turn_latency.get(f"{stage}_s")
        if isinstance(seconds, (int, float)) and math.isfinite(seconds):
            latency[f"{stage}_ms"] = round(seconds * 1000)
        else:
            latency[f"{stage}_ms"] = None
    for field in ("smart_status", "status"):
        value = turn_latency.get(field)
        latency[field] = value if isinstance(value, str) else None
    return latency


def _build_openai_compatible_client_from_realtime_url(
    realtime_url: str,
    bearer_token: str | None,
) -> tuple[AsyncOpenAI, dict[str, str]]:
    """Build an OpenAI-compatible realtime client from a direct websocket/base URL."""
    parsed = parse_hf_realtime_url(realtime_url)
    client = AsyncOpenAI(
        api_key=bearer_token or "DUMMY",
        base_url=parsed.base_url,
        websocket_base_url=parsed.websocket_base_url,
    )
    return client, parsed.connect_query


class HuggingFaceRealtimeHandler(ConversationHandler):
    """Realtime stream handler for the Hugging Face OpenAI-compatible endpoint."""

    SAMPLE_RATE = 16000

    def __init__(
        self,
        deps: ToolDependencies,
        instance_path: Optional[str] = None,
    ):
        """Initialize the handler."""
        super().__init__()

        self.deps = deps

        self.client: AsyncOpenAI
        self.connection: "AsyncRealtimeConnection | None" = None
        self.output_queue: "asyncio.Queue[Tuple[int, NDArray[np.int16]] | AdditionalOutputs]" = asyncio.Queue()

        self.instance_path = instance_path
        self._voice_override: str | None = None
        self._realtime_connect_query: dict[str, str] = {}
        # Set for Azure OpenAI: the deployment to connect to, and the converters between
        # the robot's 16 kHz and the 24 kHz on the wire (one per reply, so a cut reply leaves nothing behind).
        self._realtime_model: str | None = None
        self._mic_resampler: soxr.ResampleStream | None = None
        self._reply_resampler: soxr.ResampleStream | None = None
        self._reply_resampler_response_id: str | None = None
        # When each utterance began (ms), so turns whose transcripts arrive late are saved in order.
        self._user_item_started_at: dict[str, int] = {}
        self._response_started_at: dict[str, int] = {}
        self._conversation_fold_task: asyncio.Task[None] | None = None
        # A session's opening greeting is not saved: one per switch would crowd out the real conversation.
        self._unsaved_response_ids: set[str] = set()
        # The personality whose conversation this session saves and replays (Azure only), fixed when it opens:
        # a switch changes the active personality before the old session's last transcripts arrive.
        self._session_scope: str | None = None
        self._replay_shown_scopes: set[str] = set()
        # Side requests for the user's words (Azure): response id → the user's audio item.
        self._user_text_requests: dict[str, str] = {}
        # Which voice spoke each turn: the session's microphone audio, each turn's [start, end) sample positions,
        # the voice print in flight by the user's audio item, and the voices heard so far (memory only, kept
        # across reconnects, forgotten when the app restarts).
        self._mic_ring = MicRing()
        self._recognition: RecognitionClient | None = None
        self._turn_bounds: dict[str, list[int | None]] = {}
        self._speaker_tasks: dict[str, asyncio.Task[Heard | None]] = {}
        self._voices = SpeakerTracker()
        # The last turns' results, numbers only, for the Speakers page.
        self._recent_voices: deque[dict[str, object]] = deque(maxlen=20)
        self._newest_user_item: str | None = None
        self._speaker_notes_ok = True
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._status_beat_at = 0.0
        # "assistant_transcript_done" is held back until the reply's audio has played.
        self._reply_done_timer: asyncio.TimerHandle | None = None
        # Fixed when a session opens, with its turn detection: a change of settings applies from the next session.
        self._session_waits_for_name = False

        # Debouncing for partial transcripts
        self.partial_transcript_task: asyncio.Task[None] | None = None
        self.partial_debounce_delay = 0.5  # seconds
        self.input_transcript_chunks_by_item = InputTranscriptChunksByItem()

        # Internal lifecycle flags
        self._connected_event: asyncio.Event = asyncio.Event()

        # Background tool manager
        self.tool_manager = BackgroundToolManager()

        # Response-in-progress guard: the Realtime API only allows one active
        # response per conversation at a time.  A dedicated worker task
        # (_response_sender_loop) dequeues and sends one request at a time
        self._pending_responses: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._response_done_event: asyncio.Event = asyncio.Event()
        self._response_done_event.set()
        self._response_started_or_rejected_event: asyncio.Event = asyncio.Event()
        self._last_response_rejected: bool = False
        self._turn_user_done_at: float | None = None
        self._turn_response_created_at: float | None = None
        self._turn_first_audio_at: float | None = None
        self._startup_greeting_sent = False
        self._in_flight_tool_calls: set[str] = set()
        self._tool_batch_needs_response = False
        self._turn_silent_follow_up_sent = False
        self._local_vad: SileroVAD | None = None
        self._local_speech = False
        self._server_speech = False
        self._movement_listening = False
        self._local_audio_at: float | None = None
        self._last_vad_report_at = 0.0
        self._last_vad_flags: tuple[bool | float, ...] | None = None
        self._local_speech_timeout: asyncio.TimerHandle | None = None
        self.paced_playback = config.LOCAL_VAD_ENABLED and config.LOCAL_BARGE_IN_ENABLED
        self._active_response_id: str | None = None
        self._audio_response_id: str | None = None
        self._discarded_response_ids: deque[str] = deque(maxlen=32)
        self._playback_interrupted = False
        # Set once the robot is going to sleep: nothing may cut its last words short.
        self._finishing_speech = False
        # Set by shutdown: a session that ends now is not reopened.
        self._stopping = False
        # Set when the server closed the session itself (Azure ends each one after 60 minutes).
        self._session_ended_by_server = False
        # The reply audio being played (Azure): its item, content part and milliseconds queued, for truncation.
        self._reply_audio_item: tuple[str, int] | None = None
        self._reply_audio_item_ms = 0.0
        self._gestures: GestureLibrary | None = None
        self._gestures_loading: asyncio.Task[None] | None = None
        self._gesture_task: asyncio.Task[None] | None = None
        self._gesture_epoch = 0  # bumped on every cancel; a match from an older epoch plays nothing
        self._pending_gesture: asyncio.TimerHandle | None = None
        self._gesture_ends_at = 0.0
        self._gesture_kind: GestureKind | None = None  # what the last scheduled gesture answered
        self._turn_had_reaction = False  # the user's latest turn got a gesture of its own
        self._reply_audio_ends_at = 0.0
        self._tool_call_response_id: str | None = None

        self._nfc_retry_task: asyncio.Task[None] | None = None
        self._nfc_watchdog_task: asyncio.Task[None] | None = None
        self._session_restart_requested = False
        # True from a successful tag write until the switch: blocks new responses.
        self._nfc_transition: bool = False
        self._explicit_response_pending: bool = False
        self._nfc_speech_done_event: asyncio.Event = asyncio.Event()
        self._nfc_speech_done_event.set()
        self._nfc_speech_start_time: float | None = None
        self._nfc_speech_samples: int = 0
        self._last_speech_start_time: float | None = None
        self._last_speech_samples: int = 0

    def _start_loading_gestures(self) -> None:
        """Load the gesture model once a reply, usually the greeting, has finished playing.

        Called after every reply, so turning gestures on in the settings takes effect without reconnecting.
        """
        if config.GESTURES_ENABLED and self._gestures_loading is None:
            self._gestures_loading = asyncio.create_task(self._load_gestures())

    async def _load_gestures(self) -> None:
        # Creating the model's session pauses every Python thread for most of a second on the robot, which cuts
        # any audio playing then. The conversation does not wait for the model.
        while self.playback_pending_frames > 0 or self.playback_until > time.monotonic():
            await asyncio.sleep(_GESTURE_LOAD_POLL_S)
        await asyncio.sleep(_GESTURE_LOAD_MARGIN_S)
        try:
            self._gestures = await asyncio.to_thread(GestureLibrary)
        except Exception as exc:
            logger.warning("Gestures unavailable: %s", exc)

    def _may_follow_reaction(self, kind: GestureKind) -> bool:
        """At "every_sentence", the robot's own confident gesture waits for the one answering the user to end."""
        return config.GESTURES_LEVEL == "every_sentence" and kind == "say" and self._gesture_kind == "react"

    def _play_gesture(self, text: str, kind: GestureKind, delay: float = 0.0) -> None:
        """Play the move matching ``text`` in ``delay`` seconds unless a gesture is already under way."""
        starts_at = time.monotonic() + delay
        if not config.GESTURES_ENABLED or self._gestures is None:
            return
        if starts_at < self._gesture_ends_at and not self._may_follow_reaction(kind):
            return
        # The reply's first sentence arrives while the user's is still being matched; it waits its turn.
        self._gesture_task = asyncio.create_task(
            self._match_gesture(self._gestures, text, kind, starts_at, self._gesture_epoch, after=self._gesture_task)
        )

    async def _match_gesture(
        self,
        gestures: GestureLibrary,
        text: str,
        kind: GestureKind,
        starts_at: float,
        epoch: int,
        after: asyncio.Task[None] | None = None,
    ) -> None:
        if after is not None:
            await asyncio.wait([after])  # waits even when that match was cancelled
            if epoch != self._gesture_epoch:
                return
            if starts_at < self._gesture_ends_at and not self._may_follow_reaction(kind):
                return
        # Matching takes tens of milliseconds on the robot, so it must not hold up the loop that forwards audio.
        try:
            move = await asyncio.to_thread(gestures.match, text, kind)
        except Exception as exc:
            logger.warning("Gesture matching failed: %s", exc)
            return
        if epoch != self._gesture_epoch:
            return
        if starts_at < self._gesture_ends_at:
            if move is None or not self._may_follow_reaction(kind):
                return
            # Both what the user said and this sentence called for a gesture: this one plays right after.
            starts_at = self._gesture_ends_at + _GESTURE_GAP_S
        elif move is None and kind == "say" and config.GESTURES_LEVEL == "every_sentence":
            # A calm move fills a sentence without a gesture, unless the robot already answered the user's turn.
            if self._turn_had_reaction:
                return
            move = gestures.calm_move()
        if move is None:
            return
        lead = starts_at - time.monotonic()  # negative when matching finished after the sentence started
        delay = max(0.0, lead)
        logger.info("Gesture %s for %s sentence starts in %+.2f s: %s", move.emotion_name, kind, lead, text)
        self._gesture_ends_at = time.monotonic() + delay + move.duration
        self._gesture_kind = kind
        if kind == "react":
            self._turn_had_reaction = True
        self._pending_gesture = asyncio.get_running_loop().call_later(
            delay, self.deps.movement_manager.play_gesture, move
        )

    def _cancel_gesture(self) -> None:
        self._gesture_epoch += 1
        if self._gesture_task is not None:
            self._gesture_task.cancel()
        if self._pending_gesture is not None:
            self._pending_gesture.cancel()
        self.deps.movement_manager.cancel_gesture()
        self._gesture_ends_at = 0.0

    def _set_listening(self, *, local: bool | None = None, server: bool | None = None) -> None:
        if local is not None:
            self._local_speech = local
            if not local:
                self.playback_gain = 1.0
        if server is not None:
            self._server_speech = server
        listening = self._local_speech or self._server_speech
        if listening != self._movement_listening:
            self._movement_listening = listening
            self.deps.movement_manager.set_listening(listening)

        self._report_vad()

    def _report_vad(self) -> None:
        observer = self._vad_observer
        if observer is None or not logger.isEnabledFor(logging.DEBUG):
            return
        detector = self._local_vad
        candidate = detector is not None and detector.barge_in_candidate
        flags = (
            detector is not None,
            self._local_speech,
            self._server_speech,
            self._movement_listening,
            candidate,
            self.playback_gain,
        )
        now = time.monotonic()
        if flags == self._last_vad_flags and now - self._last_vad_report_at < 0.1:
            return
        self._last_vad_flags = flags
        self._last_vad_report_at = now
        status: VADStatus = {
            "timestamp": time.time(),
            "available": detector is not None,
            "probability": detector.speech_probability if detector is not None else None,
            "local_speech": self._local_speech,
            "server_speech": self._server_speech,
            "listening": self._movement_listening,
            "barge_in_candidate": candidate,
            "playback_gain": self.playback_gain,
        }
        try:
            observer(status)
        except Exception as exc:
            logger.warning("VAD observer failed: %s", exc)

    def _reset_listening(self) -> None:
        if self._local_speech_timeout is not None:
            self._local_speech_timeout.cancel()
            self._local_speech_timeout = None
        if self._local_vad is not None:
            self._local_vad.reset()
        self._local_audio_at = None
        self._set_listening(local=False, server=False)

    async def _interrupt_playback(
        self, *, audio_response_id: str | None = None, cancel_response_id: str | None = None
    ) -> None:
        if self._finishing_speech:
            return
        if audio_response_id is not None and audio_response_id != self._audio_response_id:
            return
        self._cancel_gesture()
        if self._reply_done_timer is not None:
            self._reply_done_timer.cancel()
            self._reply_done_timer = None
        unheard_reply = self._unheard_reply_audio()
        self._reply_audio_ends_at = 0.0
        if self._playback_interrupted:
            return
        self._playback_interrupted = True
        self.playback_gain = 0.0
        self._report_vad()
        self.deps.movement_manager.set_speaking(False)
        response_ids = (
            (audio_response_id, cancel_response_id)
            if audio_response_id is not None
            else (self._audio_response_id, self._active_response_id)
        )
        for response_id in response_ids:
            if response_id is not None and response_id not in self._discarded_response_ids:
                self._discarded_response_ids.append(response_id)
        try:
            if (
                cancel_response_id is not None
                and cancel_response_id == self._active_response_id
                and self.connection is not None
            ):
                await self.connection.response.cancel(response_id=cancel_response_id)
        except (ConnectionClosed, httpx.HTTPError, OSError) as exc:
            logger.warning("Failed to cancel locally interrupted response: %s", exc)
        finally:
            if self._clear_queue is not None:
                await self._clear_queue()
            self.playback_gain = 1.0
        if unheard_reply is not None and self.connection is not None:
            item_id, content_index, heard_ms = unheard_reply
            try:
                # Azure writes a reply long before the robot has said it: without this the model
                # believes the user heard all of it, and carries on from words that were never spoken.
                await self.connection.conversation.item.truncate(
                    item_id=item_id, content_index=content_index, audio_end_ms=heard_ms
                )
            except (ConnectionClosed, httpx.HTTPError, OSError) as exc:
                logger.warning("Failed to cut the interrupted reply down to what was heard: %s", exc)

    def _unheard_reply_audio(self) -> tuple[str, int, int] | None:
        """Return the reply item still playing and how much of it was heard, on Azure; None otherwise."""
        if self._realtime_model is None or self._reply_audio_item is None:
            return None
        still_to_play_ms = max(0.0, self._reply_audio_ends_at - time.monotonic()) * 1000
        if still_to_play_ms <= 0:
            return None
        item_id, content_index = self._reply_audio_item
        self._reply_audio_item = None
        heard_ms = int(max(0.0, self._reply_audio_item_ms - still_to_play_ms))
        return item_id, content_index, heard_ms

    @staticmethod
    def _sanitize_tool_result_for_model(tool_name: str, tool_result: dict[str, Any]) -> dict[str, Any]:
        """Remove bulky transport-only fields before echoing tool output back to the model."""
        if tool_name == "camera" and "b64_im" in tool_result:
            sanitized = dict(tool_result)
            sanitized.pop("b64_im", None)
            sanitized["image_attached"] = True
            return sanitized
        return tool_result

    async def _wait_for_response_done_before_tool_result(self) -> bool:
        """Return whether the function-call response finished before sending tool output."""
        if self._response_done_event.is_set():
            return True

        try:
            await asyncio.wait_for(
                self._response_done_event.wait(),
                timeout=_RESPONSE_DONE_TIMEOUT,
            )
            return True
        except asyncio.TimeoutError:
            return False

    async def finish_speaking(self, timeout: float = FINISH_SPEAKING_TIMEOUT_S) -> None:
        """Let the response in progress be generated and played to its end, deaf to interruptions.

        The flag is never cleared: the only caller is the sleep sequence, which
        stops the app next, and hearing the room again would let a new turn
        start while the robot lies down.
        """
        self._finishing_speech = True
        self._reset_listening()
        deadline = time.monotonic() + timeout
        try:
            await asyncio.wait_for(self._response_done_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning("Response still being generated after %.0f s; not waiting any longer", timeout)
            return
        await super().finish_speaking(max(0.0, deadline - time.monotonic()))

    def _resolve_backend_voice(
        self,
        voice: str | None,
        *,
        source: str,
        fallback: str | None = None,
    ) -> str | None:
        """Return a backend-supported voice, optionally falling back when unsupported."""
        available_voices = get_available_voices()
        voice_value = backend_voice((voice or "").strip())
        if not voice_value:
            return fallback

        voice_by_lowercase = {candidate.lower(): candidate for candidate in available_voices}
        normalized_voice = voice_by_lowercase.get(voice_value.lower())
        if normalized_voice is not None:
            return normalized_voice

        if voice:
            logger.warning(
                "Ignoring unsupported %s %r; expected one of %s",
                source,
                voice,
                available_voices,
            )
        return fallback

    def _get_session_config(self, tool_specs: list[ToolSpec]) -> RealtimeSessionCreateRequestParam:
        """Return the session config for the Hugging Face or Azure OpenAI realtime backend."""
        language = get_session_language()
        # With recognition on Azure the app starts each reply itself, once it knows who spoke.
        turn_detection = ServerVad(type="server_vad", interrupt_response=True)
        if self._waits_for_name():
            turn_detection["create_response"] = False
        audio_input = RealtimeAudioConfigInputParam(turn_detection=turn_detection)
        if self._realtime_model is None:
            # The OpenAI SDK type only includes 24 kHz PCM, but the HF
            # compatible server uses rate=None for native 16 kHz mode.
            audio_format: AudioPCM | HFNativeRateAudioPCM = _native_rate_audio_pcm()
            if is_deeplit_voice_connection():
                # The Deeplit voice server sets its expected languages itself (pipeline.yaml) and refuses
                # a session that asks for another; the chosen language still reaches the instructions.
                audio_input["transcription"] = AudioTranscriptionParam(model="gpt-4o-transcribe")
            else:
                audio_input["transcription"] = AudioTranscriptionParam(model="gpt-4o-transcribe", language=language)
        else:
            # No transcription model: the realtime model writes the user's words down itself (_request_user_text).
            audio_format = AudioPCM(type="audio/pcm", rate=AZURE_SAMPLE_RATE)
        audio_input["format"] = audio_format  # type: ignore[typeddict-item]
        return RealtimeSessionCreateRequestParam(
            type="realtime",
            instructions=get_session_instructions(self.instance_path),
            audio=RealtimeAudioConfigParam(
                input=audio_input,
                output=RealtimeAudioConfigOutputParam(
                    format=audio_format,  # type: ignore[typeddict-item]
                    voice=self.get_current_voice(),
                ),
            ),
            tools=to_realtime_tools_config(tool_specs),
            tool_choice="auto",
        )

    def _is_connected(self) -> bool:
        """Return whether the realtime connection is open."""
        return self.connection is not None

    def _idle_behavior_ready(self) -> bool:
        """Hold idle behavior while a model response is still active."""
        return self._response_done_event.is_set()

    async def _cancel_partial_transcript_task(self) -> None:
        if self.partial_transcript_task and not self.partial_transcript_task.done():
            self.partial_transcript_task.cancel()
            try:
                await self.partial_transcript_task
            except asyncio.CancelledError:
                pass

    async def change_voice(self, voice: str) -> str:
        """Change only the voice, updating the active session when possible."""
        default_voice = get_default_voice()
        resolved_voice = (
            self._resolve_backend_voice(voice, source="requested voice", fallback=default_voice) or default_voice
        )
        self._voice_override = resolved_voice
        if self.connection is not None and self._realtime_model is not None:
            # OpenAI refuses a new voice once the model has spoken ("cannot_update_voice"): a new session takes it.
            try:
                await self._restart_session()
                return f"Voice changed to {resolved_voice}."
            except Exception as e:
                logger.warning("Failed to restart the session for the voice change: %s", e)
                return "Voice change failed. Will take effect on next connection."
        if self.connection is not None:
            try:
                await self.connection.session.update(
                    session=RealtimeSessionCreateRequestParam(
                        type="realtime",
                        audio=RealtimeAudioConfigParam(
                            output=RealtimeAudioConfigOutputParam(
                                voice=resolved_voice,
                            ),
                        ),
                    ),
                )
                return f"Voice changed to {resolved_voice}."
            except Exception as e:
                logger.warning("Failed to update live session for voice change: %s", e)
                return "Voice change failed. Will take effect on next connection."
        return "Voice changed. Will take effect on next connection."

    def get_current_voice(self) -> str:
        """Return the voice currently selected for this handler."""
        default_voice = get_default_voice()
        voice = self._voice_override or get_session_voice(default=default_voice)
        return self._resolve_backend_voice(voice, source="session voice", fallback=default_voice) or default_voice

    async def refresh_instructions(self) -> bool:
        """Push freshly built instructions to the live session, if there is one."""
        if self.connection is None:
            return False
        await self.connection.session.update(
            session=RealtimeSessionCreateRequestParam(
                type="realtime",
                instructions=get_session_instructions(self.instance_path),
            ),
        )
        logger.info("Refreshed session instructions")
        return True

    async def _request_user_text(self, item_id: str) -> None:
        """Start a user turn and ask the realtime model, beside its spoken reply, for the user's words (Azure)."""
        # What the transcription-completed event does on the Hugging Face servers, at the end of the user's turn.
        self._mark_activity("user_turn_committed")
        self._turn_user_done_at = time.perf_counter()
        self._turn_response_created_at = None
        self._turn_first_audio_at = None
        self._in_flight_tool_calls.clear()
        self._tool_batch_needs_response = False
        self._turn_silent_follow_up_sent = False
        if self.connection is None:
            return
        instructions = USER_TEXT_INSTRUCTIONS
        ask = USER_TEXT_REQUEST
        language = get_session_language()
        if language != "auto":
            name = next((choice.name for choice in get_speech_languages() if choice.code == language), language)
            instructions = f"{instructions} They speak {name}."
            ask = f"{ask} It is {name}, written in {name} script."
        request: RealtimeResponseCreateParamsParam = {
            "conversation": "none",
            "output_modalities": ["text"],
            "instructions": instructions,
            "input": [
                {"type": "item_reference", "id": item_id},  # type: ignore[list-item]  # the SDK types omit item references
                {"type": "message", "role": "user", "content": [{"type": "input_text", "text": ask}]},
            ],
            "tool_choice": "none",
            "metadata": {"reachy_mini_deeplit": USER_TEXT_KIND, "item_id": item_id},
        }
        try:
            await self.connection.response.create(response=request)
        except Exception as exc:
            logger.warning("Could not ask the realtime model for the user's words: %s", exc)

    async def _handle_user_text_event(self, event: RealtimeServerEvent) -> bool:
        """Take the events of a side request for the user's words; return whether the event was one."""
        if event.type == "response.created":
            metadata = event.response.metadata or {}
            if metadata.get("reachy_mini_deeplit") != USER_TEXT_KIND or event.response.id is None:
                return False
            self._user_text_requests[event.response.id] = metadata.get("item_id", "")
            return True
        if event.type == "response.done":
            if event.response.id not in self._user_text_requests:
                return False
            item_id = self._user_text_requests.pop(event.response.id)
            self._user_item_started_at.pop(item_id, None)
            if event.response.status != "completed":
                logger.warning("The request for the user's words ended %s", event.response.status)
            return True
        response_id = getattr(event, "response_id", None)
        if response_id not in self._user_text_requests:
            return False
        if event.type == "response.output_text.done":
            await self._take_user_text(self._user_text_requests[response_id], event.text)
        return True

    async def _take_user_text(self, item_id: str, text: str) -> None:
        """Show, save and react to the user's words as the realtime model wrote them down."""
        text = text.strip()
        started_at = self._user_item_started_at.pop(item_id, None)
        if not text:
            return
        # Not "user_transcription_completed": these words arrive about a second late, often while the robot
        # already answers, and the page would flip back to "Thinking".
        self._mark_activity("user_text_received")
        await self._queue_user_turn(item_id, text, started_at)
        self._turn_had_reaction = False
        self._play_gesture(text, "react")

    def _waits_for_name(self) -> bool:
        """Return whether this session's replies wait for the speaker's name (Azure with recognition on)."""
        return self._session_waits_for_name

    def _reset_speaker_state(self) -> None:
        """Forget the previous session's turns: the server's audio clock starts again at zero."""
        self._mic_ring.reset()
        self._turn_bounds.clear()
        for task in self._speaker_tasks.values():
            task.cancel()
        self._speaker_tasks.clear()
        self._newest_user_item = None
        self._speaker_notes_ok = True

    def _mark_turn_start(self, item_id: str, audio_start_ms: object = None) -> None:
        """Remember where a user turn starts in the session's audio, from when speech_started arrived."""
        self._newest_user_item = item_id
        if self._recognition is None:
            return
        start = max(0, self._mic_ring.total - int(TURN_START_LEAD_S * RECOGNITION_RATE))
        self._turn_bounds[item_id] = [start, None]
        while len(self._turn_bounds) > 32:
            self._turn_bounds.pop(next(iter(self._turn_bounds)))

    def _mark_turn_end(self, item_id: str, audio_end_ms: object = None) -> None:
        """Remember where a user turn ends in the session's audio, from when speech_stopped arrived."""
        if self._recognition is None:
            return
        end = max(0, self._mic_ring.total - int(TURN_END_TRAIL_S * RECOGNITION_RATE))
        bounds = self._turn_bounds.setdefault(item_id, [None, None])
        bounds[1] = max(end, bounds[0] or 0)

    def _start_identify(self, item_id: str) -> None:
        """Ask the recognition service who spoke this turn, once per turn, in the background."""
        if self._recognition is None or item_id in self._speaker_tasks:
            return
        start, end = self._turn_bounds.get(item_id, [None, None])
        end = self._mic_ring.total if end is None else end
        start = max(0, end - int(MAX_IDENTIFY_SECONDS * RECOGNITION_RATE)) if start is None else start
        start = max(start - int(TURN_PREROLL_S * RECOGNITION_RATE), end - int(MAX_IDENTIFY_SECONDS * RECOGNITION_RATE))
        audio = self._mic_ring.cut(max(0, start), end)
        logger.debug(
            "Voice print for %s: %.2f-%.2f s of the session (%.2f s sent so far), %d samples",
            item_id,
            start / RECOGNITION_RATE,
            end / RECOGNITION_RATE,
            self._mic_ring.total / RECOGNITION_RATE,
            audio.size,
        )
        self._speaker_tasks[item_id] = asyncio.create_task(self._identify(item_id, audio, self._recognition))
        while len(self._speaker_tasks) > 32:
            self._speaker_tasks.pop(next(iter(self._speaker_tasks)))

    async def _identify(self, item_id: str, audio: NDArray[np.int16], client: RecognitionClient) -> Heard | None:
        """Get the turn's voice print and tell which voice spoke it; without a number, say why."""
        if not audio.size:
            return None
        try:
            print_, speech = await client.voiceprint(wav_bytes(audio))
        except RecognitionError as exc:
            logger.warning("Voice print failed: %s", exc)
            return self._remember_voice(Heard(None, reason="unavailable"))
        except Exception:
            logger.exception("Voice print failed unexpectedly")
            return self._remember_voice(Heard(None, reason="unavailable"))
        if print_ is None:
            return self._remember_voice(Heard(None, reason="too_short", speech_seconds=speech))
        speaker = self._remember_voice(self._voices.hear(print_, speech))
        logger.info(
            "Voice of the turn: %s (score %.2f, lead %.2f, %.1f s%s)",
            speaker.label or speaker.reason,
            speaker.score,
            speaker.score - speaker.second,
            speech,
            ", new" if speaker.new else "",
        )
        if not self._waits_for_name():
            # The reply is already on its way: tell the model for the turns that follow.
            await self._add_speaker_note(item_id, speaker, after_reply=True)
        return speaker

    async def _speaker_for(self, item_id: str | None) -> Heard | None:
        """Return which voice spoke a turn, waiting for a voice print still on its way; None with voices off."""
        task = self._speaker_tasks.get(item_id) if item_id is not None else None
        if task is None:
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(task), IDENTIFY_TIMEOUT_S + 0.5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return Heard(None, reason="slow")

    def _remember_voice(self, heard: Heard) -> Heard:
        """Keep the turn's result for the Speakers page's recent turns."""
        self._recent_voices.append({"at": _now_ms(), **heard.to_json()})
        return heard

    def voices_report(self) -> dict[str, object]:
        """Return the voices heard so far and the last turns' results, newest first (numbers only)."""
        return {"voices": self._voices.summary(), "turns": list(reversed(self._recent_voices))}

    async def _reply_after_name(self, item_id: str) -> None:
        """Azure with recognition: start the reply once the voice is known, or the voice print gave up."""
        speaker = await self._speaker_for(item_id)
        if self.connection is None or self._newest_user_item not in (None, item_id):
            # Someone spoke again meanwhile: that newer turn gets the reply.
            return
        await self._add_speaker_note(item_id, speaker, after_reply=False)
        await self._safe_response_create()

    async def _add_speaker_note(self, item_id: str, speaker: Heard | None, *, after_reply: bool) -> None:
        """Tell the model which voice spoke: a note right after the user's words, where the server allows it."""
        note = speaker.note() if speaker else None
        connection = self.connection
        if note is None or connection is None or not self._speaker_notes_ok:
            return
        if after_reply:
            note = f"The user's last words before this were spoken by {speaker.label if speaker else 'someone'}."
            if speaker is not None and speaker.new:
                note += " That voice had not been heard before in this conversation."
        kwargs: dict[str, Any] = {
            "item": {"type": "message", "role": "system", "content": [{"type": "input_text", "text": note}]},
            "event_id": f"{SPEAKER_NOTE_EVENT_PREFIX}{item_id}"[:64],
        }
        if not after_reply:
            kwargs["previous_item_id"] = item_id
        try:
            await connection.conversation.item.create(**kwargs)
        except Exception as exc:
            logger.debug("Could not add the speaker note: %s", exc)

    async def _queue_user_turn(self, item_id: str | None, text: str, started_at: int | None) -> None:
        """Show and save a user turn now, or once its speaker lookup ends, without holding up the event loop."""
        task = self._speaker_tasks.get(item_id) if item_id is not None else None
        if task is None or task.done():
            await self._show_user_turn(item_id, text, started_at)
            return
        pending = asyncio.create_task(self._show_user_turn(item_id, text, started_at))
        self._background_tasks.add(pending)
        pending.add_done_callback(self._background_tasks.discard)

    async def _show_user_turn(self, item_id: str | None, text: str, started_at: int | None) -> None:
        """Show a user turn with the voice that said it, once known; save it without: the numbers only hold now."""
        speaker = await self._speaker_for(item_id)
        label = speaker.label if speaker else None
        reason = NO_NUMBER_REASONS.get(speaker.reason or "") if speaker is not None and label is None else None
        message: dict[str, object] = {"role": "user", "content": text}
        if label:
            message["speaker"] = label
        if reason:
            message["speaker_reason"] = reason
        await self.output_queue.put(AdditionalOutputs(message))
        self._emit_transcript("user", text, True, speaker=label, speaker_reason=reason)
        await self._save_turn("user", text, started_at)

    def reset_voices(self) -> None:
        """Forget the voices heard so far: the next one is Speaker 1 again."""
        self._voices.reset()
        self._recent_voices.clear()
        logger.info("Voices forgotten; the next one is Speaker 1")

    async def _save_turn(self, role: TurnRole, text: str, started_at: int | None) -> None:
        """Save one finished utterance to the conversation of the personality this session belongs to."""
        scope = self._session_scope
        if scope is None or not config.MEMORY_ENABLED or not text.strip():
            return
        try:
            await asyncio.to_thread(append_turn, self.instance_path, scope, role, text, started_at or _now_ms())
        except OSError as exc:
            logger.warning("Failed to save a conversation turn: %s", exc)
            return
        self._start_conversation_fold()

    async def _replay_conversation(self, conn: "AsyncRealtimeConnection", show: bool | None = None) -> None:
        """Give a new session its personality's last turns, so it carries on where it left off.

        ``show``: whether the conversation panel needs them, as the console decides; None (no console) shows a
        personality's turns once per handler.
        """
        scope = self._session_scope
        if scope is None or not config.MEMORY_ENABLED:
            return
        try:
            turns = await asyncio.to_thread(recent_turns, self.instance_path, scope)
        except OSError as exc:
            logger.warning("Failed to read the saved conversation of %s: %s", scope, exc)
            return
        # Reconnects and voice changes reopen the session: the Talk view already shows these turns.
        if show is None:
            show = scope not in self._replay_shown_scopes
        self._replay_shown_scopes.add(scope)
        for turn in turns:
            item: RealtimeConversationItemUserMessageParam | RealtimeConversationItemAssistantMessageParam
            if turn.role == "user":
                item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": turn.text}]}
            else:
                item = {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": turn.text}],
                }
            await conn.conversation.item.create(item=item)
            if show:
                self._emit_transcript(turn.role, turn.text, True)
        if turns:
            logger.info("Replayed %d earlier turns of %s", len(turns), scope)

    def _start_conversation_fold(self, delay: float = 0.0) -> None:
        """Fold this session's older turns into its summary in the background, if enough are waiting.

        Azure only: the summary is written on a side connection to the realtime model. On the Hugging Face servers
        the last turns are still replayed; older ones wait to be folded the next time Azure is used.
        """
        scope, model = self._session_scope, self._realtime_model
        if scope is None or model is None or not config.MEMORY_ENABLED:
            return
        if self._conversation_fold_task is not None and not self._conversation_fold_task.done():
            return
        self._conversation_fold_task = asyncio.create_task(
            self._fold_conversation(scope, model, delay), name="conversation-fold"
        )

    async def _fold_conversation(self, scope: str, model: str, delay: float) -> None:
        if delay:
            await asyncio.sleep(delay)
        try:
            folded_any = False
            for _ in range(FOLD_MAX_BATCHES):
                turns = await asyncio.to_thread(turns_to_fold, self.instance_path, scope)
                if not turns:
                    break
                previous = await asyncio.to_thread(read_summary, self.instance_path, scope)
                summary = await asyncio.wait_for(
                    summarize_conversation(self.client, model, previous, turns), CONVERSATION_SUMMARY_TIMEOUT_S
                )
                if not await asyncio.to_thread(save_folded_summary, self.instance_path, scope, summary, turns):
                    logger.info("Conversation of %s changed while summarizing; summary dropped", scope)
                    break
                folded_any = True
                logger.info("Folded %d older turns of %s into its summary", len(turns), scope)
            if folded_any and scope == self._session_scope == active_memory_scope() and self.connection is not None:
                # The live session gets the new summary now, not only the next one.
                await self.refresh_instructions()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The turns stay saved, so a later fold tries again.
            logger.warning("Failed to update the conversation summary of %s: %s", scope, exc)

    async def forget_live_conversation(self, scope: str, delete: Callable[[], None]) -> bool:
        """Forget the conversation of this session's personality and start the session over without it.

        Saving stops and a summary in progress is cancelled before ``delete`` runs, so nothing of the
        forgotten conversation is written back. Returns False when this session is another personality's.
        """
        if self.connection is None or scope != self._session_scope:
            return False
        self._session_scope = None
        if self._conversation_fold_task is not None and not self._conversation_fold_task.done():
            self._conversation_fold_task.cancel()
        await asyncio.to_thread(delete)
        await self._restart_session()
        return True

    async def refresh_tools(self) -> bool:
        """Push the current tool list to the live session, if there is one."""
        if self.connection is None:
            return False
        tool_specs = get_tool_specs()
        await self.connection.session.update(
            session=RealtimeSessionCreateRequestParam(
                type="realtime",
                tools=to_realtime_tools_config(tool_specs),
                tool_choice="auto",
            ),
        )
        logger.info("Refreshed session tools: %s", [tool["name"] for tool in tool_specs])
        return True

    async def apply_personality(self, profile: str | None, on_applied: Callable[[], None] | None = None) -> str:
        """Apply a personality to the active or next realtime connection.

        ``on_applied`` runs once the personality is in effect, before the
        session restart that follows it, which can take several seconds: a
        caller showing the personality need not wait for that.
        """
        previous_profile = config.REACHY_MINI_CUSTOM_PROFILE
        previous_voice_override = self._voice_override
        set_custom_profile(profile)
        # A voice picked from Settings is stored against the personality it was
        # picked for, so dropping the in-session override here is what lets the
        # incoming personality speak with its own.
        self._voice_override = None
        try:
            instructions = get_session_instructions(self.instance_path)
            voice = self.get_current_voice()
            core_tools.initialize_tools(force=True)
        except Exception as exc:
            set_custom_profile(previous_profile)
            self._voice_override = previous_voice_override
            logger.error("Failed to resolve personality %r: %s", profile, exc)
            return f"Failed to apply personality: {exc}"

        if on_applied is not None:
            try:
                on_applied()
            except Exception as exc:
                logger.warning("Personality applied callback failed: %s", exc)

        # A personality introduces itself when its session opens. Picking one in
        # the panel rebuilds the whole backend, so it gets that for free; a live
        # swap — an accessory placed on the reader — reuses this handler, whose
        # gate is still closed from the session before.
        self._startup_greeting_sent = False

        if self.connection is not None:
            try:
                # Azure (OpenAI) refuses a live voice change once the model has spoken; the restart below applies it.
                if self._realtime_model is None:
                    await self.connection.session.update(
                        session=RealtimeSessionCreateRequestParam(
                            type="realtime",
                            instructions=instructions,
                            audio=RealtimeAudioConfigParam(
                                output=RealtimeAudioConfigOutputParam(
                                    voice=voice,
                                ),
                            ),
                        ),
                    )
                    logger.info("Applied personality via live update: %s", profile or "default")
            except Exception as exc:
                logger.warning("Live update failed; will restart session: %s", exc)

            try:
                await self._restart_session()
                return "Applied personality and restarted realtime session."
            except Exception as exc:
                logger.warning("Failed to restart session after apply: %s", exc)
                return "Applied personality. Will take effect on next connection."

        logger.info(
            "Applied personality recorded: %s (no live connection; will apply on next session)",
            profile or "default",
        )
        return "Applied personality. Will take effect on next connection."

    # ── NFC / RFID event injection methods ───────────────────────────────────

    async def _inject_system_event(self, text: str, response: dict[str, Any] | None = None) -> None:
        """Tell the model about an NFC event and ask it to respond."""
        if not self.connection:
            logger.debug("NFC event skipped, no active connection: %s", text)
            return
        await self.connection.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        )
        await self._safe_response_create(response=response or {})

    async def inject_blank_nfc_tag(self) -> None:
        """Notify the LLM that a blank NFC tag has been detected."""
        logger.info("inject_blank_nfc_tag: injecting blank NFC tag event")
        event_text = (
            "[System event — follow this exact sequence, do not skip steps:\n"
            "STEP 1 (this turn): An unknown object is on your head. React with curiosity. "
            "Ask the user ONE question: would they like to give it a personality? Wait for their answer.\n"
            "STEP 2 (only if user says yes, next turn): Ask them to describe the personality they want. "
            "Do NOT call create_accessory_personality yet. Wait for their description.\n"
            "STEP 3 (only after user has described the personality): "
            "Express — spontaneously and joyfully — that you feel this new personality growing in this accessory.\n"
            "THEN and only then call create_accessory_personality with name, instructions "
            "(must include a rule that responses stay short), and voice. "
            "NEVER call create_accessory_personality before the user has answered yes "
            "AND described the personality in their own words.\n"
            "If user says no at any point: react naturally and drop the topic.]"
        )
        await self._inject_system_event(
            event_text,
            response={
                "instructions": (
                    "An unfamiliar object is on your head. React with curiosity. "
                    "Ask the user if they'd like to give it a personality. "
                    "One or two sentences, warm and playful. Do NOT call any tool yet."
                ),
            },
        )

    async def abort_nfc_collection(self) -> None:
        """Reset the NFC transition when the tag is removed mid-flow (before switch)."""
        self._nfc_transition = False
        self._nfc_speech_done_event.set()

    async def _cancel_responses(self) -> None:
        """Cancel the in-flight response and drop the queued ones."""
        if self.connection is not None:
            try:
                await self.connection.response.cancel()
            except Exception:
                pass
        while not self._pending_responses.empty():
            try:
                self._pending_responses.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def stop_current_speech(self) -> None:
        """Cancel any in-flight LLM response and wait for buffered audio to finish playing."""
        await self._cancel_responses()
        try:
            await asyncio.wait_for(self._response_done_event.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            logger.warning("stop_current_speech: timed out waiting for response.done")
        start = self._last_speech_start_time
        samples = self._last_speech_samples
        sr = self.SAMPLE_RATE
        if start is not None and samples > 0 and sr > 0:
            remaining = start + samples / sr + 0.3 - asyncio.get_running_loop().time()
            logger.info(
                "stop_current_speech: %.2fs of speech, waiting %.2fs for buffer to drain",
                samples / sr,
                max(0.0, remaining),
            )
            if remaining > 0:
                await asyncio.sleep(remaining)
        else:
            await asyncio.sleep(0.3)
        logger.info("stop_current_speech: audio buffer cleared, movement can start")

    async def cancel_nfc_retry(self) -> None:
        """Stop nudging the user once the blank tag for a pending write shows up."""
        if self._nfc_retry_task is not None and not self._nfc_retry_task.done():
            self._nfc_retry_task.cancel()
            self._nfc_retry_task = None

    async def inject_nfc_write_result(self, success: bool, detail: str = "") -> None:
        """Have the model react to the tag write result; on success, pause dialogue until the switch."""
        if not self.connection:
            logger.debug("inject_nfc_write_result: no active connection, skipping")
            return
        logger.info("inject_nfc_write_result: success=%s detail=%r", success, detail)

        if not success:
            await self._inject_system_event(
                f"[System event: Something went wrong and the object could not be linked ({detail}). "
                "Tell the user lightly that something didn't work and they could try again.]"
            )
            return

        await self._cancel_responses()
        self._nfc_speech_done_event.clear()
        self._nfc_speech_start_time = None
        self._nfc_speech_samples = 0
        await self._inject_system_event(
            "[System event: The new personality is now linked to this object. "
            "Say this new personality it's eager to express itself in one sentence.]"
        )
        self._nfc_transition = True
        logger.info("inject_nfc_write_result: NFC transition started — dialogue paused until personality switch")

        async def _nfc_transition_watchdog() -> None:
            await asyncio.sleep(20.0)
            if self._nfc_transition:
                logger.warning("inject_nfc_write_result: watchdog resetting stuck _nfc_transition after 20 s")
                self._nfc_transition = False
                self._nfc_speech_done_event.set()

        if self._nfc_watchdog_task is not None and not self._nfc_watchdog_task.done():
            self._nfc_watchdog_task.cancel()
        # Kept referenced so the task is not garbage-collected while it sleeps.
        self._nfc_watchdog_task = asyncio.create_task(_nfc_transition_watchdog(), name="nfc-transition-watchdog")

    async def _nfc_retry_loop(self) -> None:
        """Wait up to 10 s for a blank tag after the accessory tool returned 'waiting_for_tag'.

        - After 5 s with no tag: ask the user again.
        - After another 5 s: cancel the pending write.
        """
        try:
            await asyncio.sleep(5)
            if self.deps.pending_nfc_write is None:
                return
            await self._inject_system_event(
                "[System event: The object still hasn't appeared. "
                "Ask the user gently and without pressure to bring it close so the personality can take shape.]"
            )
            await asyncio.sleep(5)
            if self.deps.pending_nfc_write is None:
                return
            self.deps.pending_nfc_write = None
            await self._inject_system_event(
                "[System event: No object appeared after waiting a while. "
                "Tell the user lightly and naturally that you'll drop it for now — "
                "the personality idea is still there, it just isn't tied to any object yet.]"
            )
        except asyncio.CancelledError:
            pass

    async def _emit_debounced_partial(self, transcript: str, item_id: str, sequence_counter: int) -> None:
        """Emit partial transcript after debounce delay."""
        try:
            await asyncio.sleep(self.partial_debounce_delay)

            input_transcript = self.input_transcript_chunks_by_item
            if input_transcript.item_id == item_id and len(input_transcript.deltas) - 1 == sequence_counter:
                await self.output_queue.put(AdditionalOutputs({"role": "user_partial", "content": transcript}))
                self._emit_transcript("user", transcript, False)
                logger.debug(f"Debounced partial emitted: {transcript}")
        except asyncio.CancelledError:
            logger.debug("Debounced partial cancelled")
            raise

    def _record_partial_transcript_delta(
        self,
        input_transcript: InputTranscriptChunksByItem,
        item_id: str,
        delta: str,
    ) -> None:
        """Append an incremental partial transcript fragment for one item."""
        if input_transcript.item_id != item_id:
            input_transcript.item_id = item_id
            input_transcript.deltas = [delta]
            return
        input_transcript.deltas.append(delta)

    async def start_up(self) -> None:
        """Start the handler with minimal retries on unexpected websocket closure."""
        if config.LOCAL_VAD_ENABLED:
            try:
                self._local_vad = await asyncio.to_thread(SileroVAD)
            except Exception as exc:
                logger.warning("Local VAD unavailable; using server VAD for movement: %s", exc)
                self.paced_playback = False
        self.client = await self._build_realtime_client()

        self._session_restart_requested = False
        max_attempts = 3
        retried_errors: tuple[type[BaseException], ...] = (ConnectionClosedError,)
        if is_deeplit_voice_connection():
            max_attempts = DEEPLIT_VOICE_MAX_ATTEMPTS
            # Also a server that is down or restarting: refused, unknown, or not answering the handshake.
            retried_errors = (ConnectionClosedError, InvalidHandshake, ConnectionError, socket.gaierror, TimeoutError)
        attempt = 1
        while True:
            session_started_at = time.monotonic()
            self._session_ended_by_server = False
            try:
                await self._run_realtime_session()
            except retried_errors as e:
                if isinstance(e, ConnectionClosedError) and e.rcvd is not None:
                    if e.rcvd.code == DEEPLIT_VOICE_REPLACED_CODE:
                        # Two apps with one key would otherwise take the session from each other forever.
                        raise RuntimeError(
                            "Another robot app opened a Deeplit voice session with this key and took over"
                        ) from e
                if time.monotonic() - session_started_at >= SESSION_HEALTHY_S:
                    attempt = 1  # drops hours apart on the robot's WiFi must not add up to giving up
                if not self._session_restart_requested and not self._stopping:
                    logger.warning(
                        "Realtime websocket closed unexpectedly (attempt %d/%d): %s", attempt, max_attempts, e
                    )
                    if attempt >= max_attempts:
                        raise
                    self.client = await self._build_realtime_client()
                    # exponential backoff with jitter
                    delay = min(2 ** (attempt - 1), RETRY_DELAY_CAP_S) + random.uniform(0, 0.5)
                    attempt += 1
                    logger.info("Retrying in %.1f seconds...", delay)
                    await asyncio.sleep(delay)
                    continue
            finally:
                # never keep a stale reference
                self.connection = None
                try:
                    self._connected_event.clear()
                except Exception:
                    pass
            if self._session_ended_by_server and not self._session_restart_requested and not self._stopping:
                # Without a new session the robot would stop listening until the app restarts.
                if time.monotonic() - session_started_at >= SESSION_HEALTHY_S:
                    attempt = 1
                elif attempt >= max_attempts:
                    raise RuntimeError("The realtime server keeps closing new sessions right away")
                else:
                    delay = min(2 ** (attempt - 1), RETRY_DELAY_CAP_S) + random.uniform(0, 0.5)
                    attempt += 1
                    await asyncio.sleep(delay)
                logger.info("The realtime server ended the session; opening a new one")
                self.client = await self._build_realtime_client()
                continue
            if not self._session_restart_requested:
                return
            self._session_restart_requested = False
            attempt = 1
            self.client = await self._build_realtime_client()

    async def _restart_session(self) -> None:
        """Close the session; start_up reopens it with the current personality."""
        if self.connection is None:
            return
        await self._interrupt_playback(cancel_response_id=self._active_response_id)
        await self._cancel_responses()
        while not self.output_queue.empty():
            try:
                self.output_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._session_restart_requested = True
        self._connected_event.clear()
        try:
            await self.connection.close()
        except Exception as e:
            logger.debug("connection.close() ignored during restart: %s", e)
        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=5.0)
            logger.info("Realtime session restarted and connected.")
        except asyncio.TimeoutError:
            logger.warning("Realtime session restart timed out; continuing in background.")

    async def _safe_response_create(self, **kwargs: Any) -> None:
        """Enqueue a response.create() kwargs for the sender worker _response_sender_loop().

        This method never blocks the caller.
        """
        if self._nfc_transition:
            logger.debug("_safe_response_create: NFC transition in progress, dropping")
            return
        await self._pending_responses.put(kwargs)

    async def interrupt(self) -> None:
        """Stop playback and cancel the response still being generated."""
        await self._interrupt_playback(cancel_response_id=self._active_response_id)

    async def say(self, text: str) -> None:
        """Inject ``text`` as a turn and have the model voice it now.

        Mirrors the startup-greeting path: create a user message item, then
        queue a ``response.create`` through the serial sender. Not verbatim TTS
        (speech-to-speech may rephrase). Raises if the session is closed.
        """
        text = (text or "").strip()
        if not text:
            raise ValueError("say: empty text")
        if not self.connection:
            raise RuntimeError("say: no active session")
        await self.connection.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        )
        self._mark_activity("say")
        await self._safe_response_create()

    async def _send_startup_greeting_prompt(self) -> None:
        """Prompt the model to open the conversation once the session is ready."""
        if self._startup_greeting_sent or not self.connection:
            return

        greeting_prompt = get_session_greeting_prompt().strip()
        if not greeting_prompt:
            self._startup_greeting_sent = True
            return

        try:
            await self.connection.conversation.item.create(
                item={
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": greeting_prompt,
                        },
                    ],
                },
            )
            self._startup_greeting_sent = True
            self._mark_activity("startup_greeting_prompt")
            # Tagged so the greeting is not saved: both backends echo the tag in response.created.
            await self._safe_response_create(response={"metadata": GREETING_METADATA})
            logger.info("Queued startup greeting prompt")
        except Exception as e:
            logger.warning("Failed to queue startup greeting prompt: %s", e)

    async def _response_sender_loop(self) -> None:
        """Dedicated worker that sends ``response.create()`` calls serially.

        This logic was designed to comply with the response.create() docstring specification for event ordering:
        https://github.com/openai/openai-python/blob/3e0c05b84a2056870abf3bd6a5e7849020209cc3/src/openai/resources/realtime/realtime.py#L649C1-L651C30

        For each queued request the worker:
        1. Waits until no response is active (_response_done_event).
        2. Sends response.create().
        3. Waits until the receiver observes response.created or a rejection.
        4. Waits for the response cycle to complete (response.done).
        5. If the server rejected with active_response, retries from step 1.
        """
        while self.connection:
            try:
                kwargs = await self._pending_responses.get()
            except asyncio.CancelledError:
                return

            # Parallel tool calls enqueue duplicate empty requests; coalesce to one.
            while not kwargs and not self._pending_responses.empty():
                try:
                    self._pending_responses.get_nowait()
                except asyncio.QueueEmpty:
                    break

            sent = False
            max_retries = 5
            attempts = 0
            while not sent and self.connection and attempts < max_retries:
                try:
                    await asyncio.wait_for(
                        self._response_done_event.wait(),
                        timeout=_RESPONSE_DONE_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.debug("Timed out waiting for previous response to finish; forcing ahead")
                    self._response_done_event.set()

                if not self.connection:
                    break

                self._last_response_rejected = False
                self._explicit_response_pending = True
                self._response_started_or_rejected_event.clear()
                try:
                    await self.connection.response.create(**kwargs)
                except Exception as e:
                    logger.debug("_response_sender_loop: send failed: %s", e)
                    self._response_done_event.set()
                    break

                try:
                    await asyncio.wait_for(
                        self._response_started_or_rejected_event.wait(),
                        timeout=_RESPONSE_DONE_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.debug("Timed out waiting for response.created or response rejection")

                # Check if the receiver loop observed an asynchronous rejection.
                if self._last_response_rejected:
                    attempts += 1
                    if attempts >= max_retries:
                        logger.debug("response.create rejected %d times; giving up", attempts)
                        break
                    logger.debug("response.create was rejected; retrying (%d/%d)", attempts, max_retries)
                    await asyncio.sleep(_RESPONSE_REJECTION_RETRY_DELAY)
                    continue

                try:
                    await asyncio.wait_for(
                        self._response_done_event.wait(),
                        timeout=_RESPONSE_DONE_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.debug("Timed out waiting for response.done; assuming response completed")
                    self._response_done_event.set()
                    break

                sent = True

    async def _handle_tool_result(self, completed_tool: ToolNotification) -> None:
        """Process the result of a tool call."""
        if completed_tool.error is not None:
            logger.error(
                "Tool '%s' (id=%s) failed with error: %s",
                completed_tool.tool_name,
                completed_tool.id,
                completed_tool.error,
            )
            tool_result = {"error": completed_tool.error}
            tool_result_for_model = tool_result
        elif completed_tool.result is not None:
            tool_result = completed_tool.result
            tool_result_for_model = (
                self._sanitize_tool_result_for_model(completed_tool.tool_name, tool_result)
                if isinstance(tool_result, dict)
                else tool_result
            )
            logger.info(
                "Tool '%s' (id=%s) executed successfully.",
                completed_tool.tool_name,
                completed_tool.id,
            )
            logger.debug("Tool '%s' model-visible result: %s", completed_tool.tool_name, tool_result_for_model)
        else:
            logger.warning(
                "Tool '%s' (id=%s) returned no result and no error", completed_tool.tool_name, completed_tool.id
            )
            tool_result = {"error": "No result returned from tool execution"}
            tool_result_for_model = tool_result

        # Connection may have closed while tool was running
        if not self.connection:
            logger.warning(
                "Connection closed during tool '%s' (id=%s) execution; cannot send result back",
                completed_tool.tool_name,
                completed_tool.id,
            )
            return

        try:
            send_result_to_model = not completed_tool.is_idle_tool_call
            if send_result_to_model:
                self._mark_activity("tool_result_ready")
            model_result_submitted = False
            if send_result_to_model and isinstance(completed_tool.id, str):
                if not await self._wait_for_response_done_before_tool_result():
                    send_result_to_model = False
                if not send_result_to_model:
                    logger.warning(
                        "Dropping realtime model result for tool '%s' (id=%s) because response.done was not observed",
                        completed_tool.tool_name,
                        completed_tool.id,
                    )
                elif not self.connection:
                    logger.warning(
                        "Connection closed before sending tool '%s' (id=%s) result back",
                        completed_tool.tool_name,
                        completed_tool.id,
                    )
                    return
                else:
                    await self.connection.conversation.item.create(
                        item={
                            "type": "function_call_output",
                            "call_id": completed_tool.id,
                            "output": json.dumps(tool_result_for_model),
                        },
                    )
                    model_result_submitted = True

            await self.output_queue.put(
                AdditionalOutputs(
                    {
                        "role": "assistant",
                        "content": json.dumps(tool_result_for_model),
                    },
                ),
            )

            if model_result_submitted and completed_tool.tool_name == "camera" and "b64_im" in tool_result:
                # use raw base64, don't json.dumps (which adds quotes)
                b64_im = tool_result["b64_im"]
                if not isinstance(b64_im, str):
                    logger.warning("Unexpected type for b64_im: %s", type(b64_im))
                    b64_im = str(b64_im)
                image_width = tool_result.get("image_width")
                image_height = tool_result.get("image_height")
                jpeg_bytes_value = tool_result.get("jpeg_bytes")
                jpeg_bytes = jpeg_bytes_value if isinstance(jpeg_bytes_value, int) else (len(b64_im) * 3) // 4
                await self.connection.conversation.item.create(
                    item={
                        "type": "message",
                        "role": "user",
                        "content": [
                            {
                                "type": "input_image",
                                "image_url": f"data:image/jpeg;base64,{b64_im}",
                            },
                        ],
                    },
                )
                if isinstance(image_width, int) and isinstance(image_height, int):
                    logger.info(
                        "Added camera image to conversation frame=%sx%s jpeg_bytes=%s",
                        image_width,
                        image_height,
                        jpeg_bytes,
                    )
                else:
                    logger.info(
                        "Added camera image to conversation jpeg_bytes=%s",
                        jpeg_bytes,
                    )

            if isinstance(completed_tool.id, str):
                self._in_flight_tool_calls.discard(completed_tool.id)

            if (
                completed_tool.tool_name == ACCESSORY_PERSONALITY_TOOL_NAME
                and isinstance(tool_result, dict)
                and tool_result.get("status") == "waiting_for_tag"
            ):
                if self._nfc_retry_task is not None and not self._nfc_retry_task.done():
                    self._nfc_retry_task.cancel()
                self._nfc_retry_task = asyncio.create_task(self._nfc_retry_loop())
                logger.info("_handle_tool_result: started NFC retry loop")

            # While the tag is being written the flow speaks from inject_nfc_write_result,
            # so suppress the generic spoken follow-up for that result.
            nfc_silent = (
                completed_tool.tool_name == ACCESSORY_PERSONALITY_TOOL_NAME
                and isinstance(tool_result, dict)
                and tool_result.get("status") == "writing"
            )
            tool = core_tools.get_tools().get(completed_tool.tool_name)
            # Some chat models (DeepSeek behind Deeplit voice) make a move without a word: the robot then answers
            # once the move has started, at most once a turn so a silent follow-up cannot start another.
            silent_move = (
                tool is not None
                and tool.follow_up_if_silent
                and self._turn_user_done_at is not None
                and self._turn_first_audio_at is None
                and not self._turn_silent_follow_up_sent
            )
            # Always surface errors, skip the spoken follow-up for tools that opt out.
            if (
                model_result_submitted
                and not nfc_silent
                and (completed_tool.error is not None or tool is None or tool.needs_response or silent_move)
            ):
                self._tool_batch_needs_response = True
                if silent_move:
                    self._turn_silent_follow_up_sent = True
                    logger.info(
                        "Tool '%s' ran without a word this turn: asking for a spoken follow-up",
                        completed_tool.tool_name,
                    )

            # Parallel tool calls in one turn: respond once every result is in, not per tool.
            if self._tool_batch_needs_response and not self._in_flight_tool_calls:
                self._tool_batch_needs_response = False
                await self._safe_response_create()

        except ConnectionClosedError:
            logger.warning("Connection closed while sending tool result")
            self.connection = None
            self._response_done_event.set()

    async def _queue_reply_audio(self, decoded_pcm: NDArray[np.int16]) -> None:
        """Queue one frame of the robot's reply for playback and keep the speech timing in step."""
        if decoded_pcm.size == 0:
            return
        now = asyncio.get_running_loop().time()
        if self._nfc_transition:
            if self._nfc_speech_start_time is None:
                self._nfc_speech_start_time = now
            self._nfc_speech_samples += decoded_pcm.shape[1]
        if self._last_speech_start_time is None:
            self._last_speech_start_time = now
            self._last_speech_samples = 0
        self._last_speech_samples += decoded_pcm.shape[1]
        if self._turn_user_done_at is not None and self._turn_first_audio_at is None:
            self._turn_first_audio_at = time.perf_counter()
            delta_ms = (self._turn_first_audio_at - self._turn_user_done_at) * 1000
            logger.info("Turn latency: first audio delta %.0f ms after user transcript", delta_ms)
        self._reply_audio_ends_at = (
            max(time.monotonic(), self._reply_audio_ends_at) + decoded_pcm.size / self.SAMPLE_RATE
        )
        self.playback_frame_epochs[id(decoded_pcm)] = self.playback_epoch
        self.playback_pending_frames += 1
        await self.output_queue.put((self.SAMPLE_RATE, decoded_pcm))

    async def _run_realtime_session(self) -> None:
        """Establish and manage a single realtime session."""
        tool_specs = get_tool_specs()
        logger.info(
            "Tools to be used in conversation: %s",
            [tool["name"] for tool in tool_specs],
        )
        connect_kwargs: dict[str, Any] = {}
        if self._realtime_connect_query:
            connect_kwargs["extra_query"] = self._realtime_connect_query
        if self._realtime_model is not None:
            connect_kwargs["model"] = self._realtime_model
            self._mic_resampler = soxr.ResampleStream(self.SAMPLE_RATE, AZURE_SAMPLE_RATE, 1, dtype="int16")
        self._recognition = client_from_config()
        self._session_waits_for_name = self._realtime_model is not None and self._recognition is not None
        async with self.client.realtime.connect(**connect_kwargs) as conn:
            try:
                # Saved and replayed on both backends: Pollen's server took replayed turns and used them (2026-12-06).
                self._session_scope = active_memory_scope()
                session_config = self._get_session_config(tool_specs)
                await conn.session.update(session=session_config)
                logger.info(
                    "Realtime session initialized with profile=%r voice=%r",
                    getattr(config, "REACHY_MINI_CUSTOM_PROFILE", None),
                    self.get_current_voice(),
                )
            except Exception:
                logger.exception("Realtime session.update failed; aborting startup")
                raise

            logger.info("Realtime session updated successfully")

            # Reset NFC state for each new session
            self._nfc_transition = False
            self._explicit_response_pending = False
            self._nfc_speech_done_event.set()  # ensure not blocking if restarted mid-transition

            # Reset the partial-transcript accumulator for each new session
            self.input_transcript_chunks_by_item = InputTranscriptChunksByItem()
            self._user_item_started_at.clear()
            self._response_started_at.clear()
            self._unsaved_response_ids.clear()
            self._user_text_requests.clear()
            self._reset_speaker_state()
            # Before the microphone reaches the session: no speech is interleaved with the replayed turns.
            # The panel starts over when the personality changed, and then shows that personality's saved turns.
            await self._replay_conversation(conn, show=self._announce_session(active_memory_scope()))
            self._start_conversation_fold(delay=FOLD_OPEN_DELAY_S)

            # Manage events received from the realtime server.
            self.connection = conn
            self._active_response_id = None
            self._audio_response_id = None
            self._reply_audio_item = None
            self._reply_audio_item_ms = 0.0
            self._discarded_response_ids.clear()
            self._playback_interrupted = False
            try:
                self._connected_event.set()
            except Exception:
                pass

            response_sender_task: asyncio.Task[None] | None = None
            try:
                # Start the background tool manager
                self.tool_manager.start_up(tool_callbacks=[self._handle_tool_result])

                # Start the response sender worker
                response_sender_task = asyncio.create_task(self._response_sender_loop(), name="response-sender")
                await self._send_startup_greeting_prompt()

                async for event in self.connection:
                    logger.debug("Realtime event: %s", event.type)
                    if self._realtime_model is not None and await self._handle_user_text_event(event):
                        continue
                    if event.type == "input_audio_buffer.committed":
                        self._start_identify(event.item_id)
                        if self._realtime_model is not None:
                            await self._request_user_text(event.item_id)
                            if self._waits_for_name():
                                reply = asyncio.create_task(self._reply_after_name(event.item_id))
                                self._background_tasks.add(reply)
                                reply.add_done_callback(self._background_tasks.discard)
                    if event.type == "input_audio_buffer.speech_started":
                        self._mark_activity("user_speech_started")
                        item_id = getattr(event, "item_id", None)
                        if isinstance(item_id, str):
                            self._user_item_started_at[item_id] = _now_ms()
                            self._mark_turn_start(item_id, getattr(event, "audio_start_ms", None))
                        self._turn_user_done_at = None
                        self._turn_response_created_at = None
                        self._turn_first_audio_at = None
                        await self._interrupt_playback()
                        self._set_listening(server=True)
                        logger.debug("User speech started")

                    if event.type == "input_audio_buffer.speech_stopped":
                        self._mark_activity("user_speech_stopped")
                        stopped_item = getattr(event, "item_id", None)
                        if isinstance(stopped_item, str):
                            self._mark_turn_end(stopped_item, getattr(event, "audio_end_ms", None))
                            self._start_identify(stopped_item)
                        self._set_listening(server=False)
                        logger.debug("User speech stopped - server will auto-commit with VAD")

                    if event.type == "response.output_audio.done":
                        if event.response_id in self._discarded_response_ids:
                            continue
                        if (
                            self._reply_resampler is not None
                            and self._reply_resampler_response_id == event.response_id
                        ):
                            # The converter holds back ~16 ms; without this the reply's last syllable is clipped.
                            tail = self._reply_resampler.resample_chunk(np.zeros(0, dtype=np.int16), last=True)
                            self._reply_resampler = None
                            await self._queue_reply_audio(tail.reshape(1, -1))
                        self.deps.movement_manager.set_speaking(False)
                        logger.debug("response completed")

                    if event.type == "response.output_text.delta":
                        logger.debug("response text delta")

                    if event.type == "response.output_text.done":
                        logger.debug("response text done: %s", event.text)

                    if event.type == "response.created":
                        self._active_response_id = event.response.id
                        if event.response.id is not None:
                            self._response_started_at[event.response.id] = _now_ms()
                            if (getattr(event.response, "metadata", None) or {}) == GREETING_METADATA:
                                self._unsaved_response_ids.add(event.response.id)
                        self._playback_interrupted = False
                        self._mark_activity("response_created")
                        self.deps.movement_manager.set_speaking(True)
                        self._response_done_event.clear()
                        self._response_started_or_rejected_event.set()
                        self._last_speech_start_time = None  # reset for new response
                        if self._nfc_transition and not self._explicit_response_pending:
                            logger.info("NFC transition: cancelling VAD auto-response")
                            try:
                                await self.connection.response.cancel()
                            except Exception as _ce:
                                logger.debug("NFC transition: response.cancel failed: %s", _ce)
                        self._explicit_response_pending = False
                        if self._turn_user_done_at is not None and self._turn_response_created_at is None:
                            self._turn_response_created_at = time.perf_counter()
                            delta_ms = (self._turn_response_created_at - self._turn_user_done_at) * 1000
                            logger.info("Turn latency: response.created %.0f ms after user transcript", delta_ms)
                        logger.debug("Response created (active)")

                    if event.type == "response.done":
                        if event.response.id is not None:
                            # Tool-only and cut-off responses never get a transcript to take their start time.
                            self._response_started_at.pop(event.response.id, None)
                        if self._active_response_id is not None and event.response.id != self._active_response_id:
                            continue
                        if event.response.id == self._active_response_id:
                            self._active_response_id = None
                        # Doesn't mean the audio is done playing
                        # Resume tracking for responses that emit no audio (text-only / tool-only).
                        self.deps.movement_manager.set_speaking(False)
                        self._start_loading_gestures()
                        self._response_done_event.set()
                        self._response_started_or_rejected_event.set()
                        if self._nfc_transition and not self._nfc_speech_done_event.is_set():
                            self._nfc_speech_done_event.set()
                            logger.info("NFC transition: welcome speech done, switch can proceed")
                        logger.debug("Response done")
                        latency = _parse_turn_latency(event.response.metadata)
                        if latency is not None:
                            self._emit_latency(latency)

                    if event.type == "conversation.item.input_audio_transcription.delta":
                        self._mark_activity("user_transcription_delta")
                        logger.debug(f"User partial transcript: {event.delta}")

                        item_id = event.item_id
                        delta = event.delta or ""

                        input_transcript = self.input_transcript_chunks_by_item
                        self._record_partial_transcript_delta(input_transcript, item_id, delta)

                        current_partial = "".join(input_transcript.deltas)
                        sequence_counter = len(input_transcript.deltas) - 1

                        await self._cancel_partial_transcript_task()

                        # Start new debounce timer with the last delta
                        self.partial_transcript_task = asyncio.create_task(
                            self._emit_debounced_partial(current_partial, item_id, sequence_counter)
                        )

                    # Handle completed transcription (user finished speaking)
                    if event.type == "conversation.item.input_audio_transcription.completed":
                        self._mark_activity("user_transcription_completed")
                        raw_transcript = event.transcript or ""
                        transcript = raw_transcript.strip()
                        logger.debug("User transcript: %s", raw_transcript)
                        self._set_listening(server=False)

                        await self._cancel_partial_transcript_task()
                        item_id = getattr(event, "item_id", None)
                        started_at = (
                            self._user_item_started_at.pop(item_id, None) if isinstance(item_id, str) else None
                        )

                        if not transcript:
                            logger.debug("Ignoring empty user transcript")
                            continue

                        self._turn_user_done_at = time.perf_counter()
                        self._turn_response_created_at = None
                        self._turn_first_audio_at = None
                        self._in_flight_tool_calls.clear()
                        self._tool_batch_needs_response = False
                        self._turn_silent_follow_up_sent = False

                        await self._queue_user_turn(
                            item_id if isinstance(item_id, str) else None, transcript, started_at
                        )
                        self._turn_had_reaction = False
                        self._play_gesture(transcript, "react")

                    if event.type == "response.output_audio_transcript.delta":
                        # A reply that moves the robot through a tool gets no gesture on top.
                        if event.response_id in (*self._discarded_response_ids, self._tool_call_response_id):
                            continue
                        # The backend sends each sentence's text right before its audio, so the
                        # gesture is held until the audio queued ahead of it has played.
                        self._play_gesture(
                            event.delta, "say", delay=max(0.0, self._reply_audio_ends_at - time.monotonic())
                        )

                    # Handle assistant transcription
                    if event.type == "response.output_audio_transcript.done":
                        if event.response_id in self._discarded_response_ids:
                            continue
                        self._mark_reply_done_when_played()
                        logger.debug(f"Assistant transcript: {event.transcript}")
                        await self.output_queue.put(
                            AdditionalOutputs({"role": "assistant", "content": event.transcript})
                        )
                        self._emit_transcript("assistant", event.transcript or "", True)
                        started_at = self._response_started_at.pop(event.response_id, None)
                        if event.response_id in self._unsaved_response_ids:
                            self._unsaved_response_ids.discard(event.response_id)
                        else:
                            await self._save_turn("assistant", event.transcript or "", started_at)

                    # Handle audio delta
                    if event.type == "response.output_audio.delta":
                        if event.response_id in self._discarded_response_ids:
                            continue
                        self._audio_response_id = event.response_id
                        decoded_pcm_bytes = base64.b64decode(event.delta)
                        decoded_pcm = np.frombuffer(decoded_pcm_bytes, dtype=np.int16)
                        self._mark_activity("assistant_audio_delta")
                        if self._realtime_model is not None:
                            resampler = self._reply_resampler
                            if resampler is None or self._reply_resampler_response_id != event.response_id:
                                resampler = soxr.ResampleStream(AZURE_SAMPLE_RATE, self.SAMPLE_RATE, 1, dtype="int16")
                                self._reply_resampler = resampler
                                self._reply_resampler_response_id = event.response_id
                            decoded_pcm = resampler.resample_chunk(decoded_pcm)
                            item = (event.item_id, event.content_index)
                            if item != self._reply_audio_item:
                                self._reply_audio_item = item
                                self._reply_audio_item_ms = 0.0
                            self._reply_audio_item_ms += decoded_pcm.size * 1000 / self.SAMPLE_RATE
                        await self._queue_reply_audio(decoded_pcm.reshape(1, -1))
                    # ---- tool-calling plumbing ----
                    if event.type == "response.function_call_arguments.done":
                        self._mark_activity("tool_call_received")
                        self._cancel_gesture()
                        self._tool_call_response_id = getattr(event, "response_id", None)
                        tool_name = getattr(event, "name", None)
                        args_json_str = getattr(event, "arguments", None)
                        call_id: str = str(getattr(event, "call_id", uuid.uuid4()))

                        logger.info(
                            "Tool call received — tool_name=%r, call_id=%s, args=%s",
                            tool_name,
                            call_id,
                            args_json_str,
                        )

                        if not isinstance(tool_name, str) or not isinstance(args_json_str, str):
                            logger.error(
                                "Invalid tool call: tool_name=%s (type=%s), args=%s (type=%s), call_id=%s",
                                tool_name,
                                type(tool_name).__name__,
                                args_json_str,
                                type(args_json_str).__name__,
                                call_id,
                            )
                            continue

                        self._in_flight_tool_calls.add(call_id)
                        background_tool = await self.tool_manager.start_tool(
                            call_id=call_id,
                            tool_call_routine=ToolCallRoutine(
                                tool_name=tool_name,
                                args_json_str=args_json_str,
                                deps=self.deps,
                            ),
                            is_idle_tool_call=False,
                        )

                        await self.output_queue.put(
                            AdditionalOutputs(
                                {
                                    "role": "assistant",
                                    "content": f"🛠️ Used tool {tool_name} with args {args_json_str}. The tool is now running. Tool ID: {background_tool.tool_id}",
                                },
                            ),
                        )
                        logger.info(
                            "Started background tool: %s (id=%s, call_id=%s)",
                            tool_name,
                            background_tool.tool_id,
                            call_id,
                        )

                    # server error
                    if event.type == "error":
                        err = getattr(event, "error", None)
                        msg = getattr(err, "message", str(err) if err else "unknown error")
                        code = getattr(err, "code", "") or getattr(err, "type", "")

                        if str(getattr(err, "event_id", "") or "").startswith(SPEAKER_NOTE_EVENT_PREFIX):
                            # This server does not take the "who is speaking" notes: names stay in the Talk view.
                            if self._speaker_notes_ok:
                                logger.info("The realtime server refused a speaker note (%s); not sending more", msg)
                            self._speaker_notes_ok = False
                            continue
                        if code == "conversation_already_has_active_response":
                            # response.create was rejected.  The sender worker
                            # is waiting on _response_done_event; when the active
                            # response finishes it will wake up and see this flag.
                            self._last_response_rejected = True
                            self._response_started_or_rejected_event.set()
                            logger.debug("response.create rejected; worker will retry after active response finishes")
                        else:
                            self._response_started_or_rejected_event.set()
                            logger.error("Realtime error [%s]: %s (raw=%s)", code, msg, err)

                        if code == "input_audio_buffer_commit_empty":
                            self._set_listening(server=False)

                        # Only show user-facing errors, not internal state errors.
                        if code not in (
                            "input_audio_buffer_commit_empty",
                            "conversation_already_has_active_response",
                        ):
                            await self.output_queue.put(
                                AdditionalOutputs({"role": "assistant", "content": f"[error] {msg}"})
                            )
                # The event stream ended cleanly: either this app closed it or the server did.
                self._session_ended_by_server = not (self._stopping or self._session_restart_requested)
            finally:
                self.connection = None
                self._reset_listening()
                self._active_response_id = None
                self._audio_response_id = None
                # Stop the response sender worker.
                if response_sender_task is not None:
                    response_sender_task.cancel()
                    try:
                        await response_sender_task
                    except asyncio.CancelledError:
                        pass

                # Stop background tool manager tasks (listener + cleanup) in all paths.
                await self.tool_manager.shutdown()

    # Microphone receive
    async def receive(self, frame: Tuple[int, NDArray[np.int16]]) -> None:
        """Receive audio frame from the microphone and send it to the realtime server.

        Handles both mono and stereo audio formats, converting to the expected
        mono format for the realtime API.

        Args:
            frame: A tuple containing (sample_rate, audio_data).

        """
        sample_rate, audio_frame = frame
        if audio_frame.size == 0:
            return
        if self._finishing_speech:
            # Neither server VAD nor local barge-in gets to hear anything.
            return

        # Reshape if needed
        if audio_frame.ndim == 2:
            # channels-last convention
            if audio_frame.shape[1] > audio_frame.shape[0]:
                audio_frame = audio_frame.T
            # Multiple channels -> Mono channel
            if audio_frame.shape[1] > 1:
                audio_frame = audio_frame[:, 0]

        # Cast if needed
        audio_frame = audio_to_int16(audio_frame)
        # Azure OpenAI takes 24 kHz; the local VAD below keeps the robot's 16 kHz frame.
        wire_frame = audio_frame if self._mic_resampler is None else self._mic_resampler.resample_chunk(audio_frame)

        connection = self.connection
        if connection is not None and sample_rate == RECOGNITION_RATE:
            # Every frame, even when the 24 kHz resampler holds it back for a later chunk: the session hears all
            # of them, and a turn cut from a ring that skipped those would come out short and full of gaps.
            self._mic_ring.append(audio_frame)
        if connection and wire_frame.size:
            # Send to the realtime input buffer (guard against races during reconnect).
            try:
                audio_message = base64.b64encode(wire_frame.tobytes()).decode("utf-8")
                await asyncio.wait_for(connection.input_audio_buffer.append(audio=audio_message), AUDIO_SEND_TIMEOUT_S)
            except TimeoutError:
                # On a dead link the socket buffer fills, and every send, the websocket
                # keepalive ping included, then waits for it to drain: without this the
                # drop only surfaces once TCP gives up.
                logger.warning("Realtime audio send stuck for %.0f s; dropping the connection", AUDIO_SEND_TIMEOUT_S)
                _abort_realtime_connection(connection)
            except Exception as e:
                logger.debug("Dropping audio frame: connection not ready (%s)", e)

        if self._local_vad is not None:
            if self._local_speech_timeout is not None:
                self._local_speech_timeout.cancel()
                self._local_speech_timeout = None
            received_at = time.monotonic()
            if self._local_audio_at is not None and received_at - self._local_audio_at > 0.5:
                self._local_vad.reset()
            self._local_audio_at = received_at
            detect_barge_in = (
                self.paced_playback
                and not self._playback_interrupted
                and self._audio_response_id is not None
                and (self.playback_until > received_at or self.playback_pending_frames > 0)
            )
            try:
                # Inline: ~2 ms per 32 ms chunk, cheaper than a thread hop on every frame.
                local_speech = self._local_vad.process(audio_frame, sample_rate, detect_barge_in=detect_barge_in)
            except Exception as exc:
                logger.warning("Local VAD failed; using server VAD for movement: %s", exc)
                self._local_vad = None
                self.paced_playback = False
                local_speech = False
            self._set_listening(local=local_speech)
            if self.paced_playback and self._local_vad is not None and not self._playback_interrupted:
                # Only duck: stopping waits for server VAD, so loud background speech cannot drop the turn.
                self.playback_gain = 0.25 if detect_barge_in and self._local_vad.barge_in_candidate else 1.0
            self._report_vad()
            if local_speech:
                # Muting or losing the microphone must not leave a stale local vote.
                self._local_speech_timeout = asyncio.get_running_loop().call_later(
                    0.5, lambda: self._set_listening(local=False)
                )
        self._beat_status()

    def _beat_status(self) -> None:
        """Keep the page's status on what is happening now: someone speaking, or the robot's reply playing."""
        now = time.monotonic()
        if now - self._status_beat_at < STATUS_BEAT_S:
            return
        robot_speaking = self._reply_audio_ends_at > now and not self._playback_interrupted
        if self._server_speech or (self._local_speech and not robot_speaking):
            reason = "user_speaking"
        elif robot_speaking:
            reason = "assistant_speaking"
        else:
            return
        self._status_beat_at = now
        # The page only: what the local detector hears must not keep the robot from its idle timer.
        self._notify_activity(reason)

    def _mark_reply_done_when_played(self) -> None:
        """Tell the page the reply is done once its audio has played, not when the server finished writing it."""
        if self._reply_done_timer is not None:
            self._reply_done_timer.cancel()
            self._reply_done_timer = None
        delay = self._reply_audio_ends_at - time.monotonic()
        if delay <= 0:
            self._mark_activity("assistant_transcript_done")
            return
        self._reply_done_timer = asyncio.get_running_loop().call_later(
            delay, self._mark_activity, "assistant_transcript_done"
        )

    async def shutdown(self) -> None:
        """Shutdown the handler."""
        self._stopping = True
        self._session_restart_requested = False
        self._reset_listening()
        self._local_vad = None
        # Unblock the response sender worker so it can exit
        self._response_done_event.set()

        # Stop background tool manager tasks (listener + cleanup)
        await self.tool_manager.shutdown()

        if self._conversation_fold_task is not None and not self._conversation_fold_task.done():
            # Unfinished folding is retried by the next session: the turns are still saved.
            self._conversation_fold_task.cancel()

        await self._cancel_partial_transcript_task()

        if self.connection:
            try:
                await self.connection.close()
            except ConnectionClosedError as e:
                logger.debug(f"Connection already closed during shutdown: {e}")
            except Exception as e:
                logger.debug(f"connection.close() ignored: {e}")
            finally:
                self.connection = None

        # Clear any remaining items in the output queue
        while not self.output_queue.empty():
            try:
                self.output_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def get_available_voices(self) -> list[str]:
        """Return the available Hugging Face voices."""
        return get_available_voices()

    async def _build_realtime_client(self) -> AsyncOpenAI:
        """Build the realtime client for the Hugging Face or Azure OpenAI backend."""
        if is_azure_connection():
            endpoint = (config.AZURE_OPENAI_ENDPOINT or "").strip()
            api_key = (config.AZURE_OPENAI_API_KEY or "").strip()
            deployment = (config.AZURE_OPENAI_REALTIME_DEPLOYMENT or "").strip()
            if not (endpoint and api_key and deployment):
                raise RuntimeError(
                    "AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_REALTIME_DEPLOYMENT "
                    "must be set when HF_REALTIME_CONNECTION_MODE=azure"
                )
            base_url, websocket_base_url = parse_azure_openai_endpoint(endpoint)
            self._realtime_connect_query = {}
            self._realtime_model = deployment
            logger.info("Using Azure OpenAI realtime deployment %s at %s", deployment, base_url)
            return AsyncOpenAI(api_key=api_key, base_url=base_url, websocket_base_url=websocket_base_url)

        self._realtime_model = None
        if is_deeplit_voice_connection():
            deeplit_url = get_deeplit_voice_ws_url()
            if not deeplit_url:
                raise RuntimeError("Deeplit voice needs the Deeplit services address and key in Settings")
            client, connect_query = _build_openai_compatible_client_from_realtime_url(
                deeplit_url,
                (config.SERVICES_API_KEY or "").strip() or None,
            )
            self._realtime_connect_query = connect_query
            logger.info("Using Deeplit voice at %s", deeplit_url)
            return client

        configured_bearer_token = (config.HF_TOKEN or "").strip()
        connection_selection = get_hf_connection_selection()
        direct_realtime_url = get_hf_direct_ws_url()
        if connection_selection.mode == HF_LOCAL_CONNECTION_MODE:
            if not direct_realtime_url:
                raise RuntimeError("HF_REALTIME_WS_URL must be set when HF_REALTIME_CONNECTION_MODE=local")
            client, connect_query = _build_openai_compatible_client_from_realtime_url(
                direct_realtime_url,
                configured_bearer_token,
            )
            self._realtime_connect_query = connect_query
            logger.info("Using direct Hugging Face realtime endpoint %s", direct_realtime_url)
            return client

        session_url = connection_selection.session_url
        if not session_url:
            raise RuntimeError("Built-in Hugging Face session proxy URL is unavailable")
        if direct_realtime_url:
            logger.info("HF_REALTIME_CONNECTION_MODE=deployed; ignoring HF_REALTIME_WS_URL.")

        bearer_token = configured_bearer_token or (get_token() or "").strip()
        allocator_headers = {"User-Agent": "reachy-mini-conversation-app"}
        if bearer_token:
            allocator_headers["X-Reachy-Mini-Authorization"] = f"Bearer {bearer_token}"
        allocator_payload: dict[str, str] = {}
        try:
            hardware_id = self.deps.reachy_mini.client.get_status(wait=False).hardware_id
        except (AssertionError, ConnectionError, TimeoutError) as e:
            logger.warning("Daemon status unavailable for realtime session allocation: %s", e)
        else:
            if hardware_id:
                allocator_payload["hardware_id"] = hardware_id

        async with httpx.AsyncClient(timeout=10.0) as http_client:
            response = await http_client.post(session_url, headers=allocator_headers, json=allocator_payload)
            response.raise_for_status()
            payload = response.json()

        connect_url = payload.get("connect_url")
        if not isinstance(connect_url, str) or not connect_url:
            raise RuntimeError(f"Session allocator response did not contain a valid connect_url: {payload!r}")

        parsed_connect_url = parse_hf_realtime_url(connect_url)
        if not parsed_connect_url.has_realtime_path:
            raise ValueError(f"Expected realtime connect URL ending with /realtime, got: {connect_url}")

        logger.info("Allocated realtime session %s", payload.get("session_id") or "<unknown>")
        client, connect_query = _build_openai_compatible_client_from_realtime_url(
            connect_url,
            bearer_token,
        )
        self._realtime_connect_query = connect_query
        return client
