"""Deeplit Robotics' conversation on an Azure OpenAI realtime deployment.

Azure takes and sends 24 kHz audio, has no transcription model worth using (they garbled Farsi words the realtime
model heard right, so the realtime model writes the user's words down itself, in a side request beside its spoken
reply), writes each reply long before the robot has said it, and cannot change the voice of a session that spoke.
"""

import time
import logging
from typing import TYPE_CHECKING, Final, ClassVar, Optional

import soxr
import httpx
import numpy as np
from openai import AsyncOpenAI
from numpy.typing import NDArray
from openai.types.realtime import (
    RealtimeServerEvent,
    RealtimeResponseCreateParamsParam,
    RealtimeSessionCreateRequestParam,
)
from websockets.exceptions import ConnectionClosed
from openai.types.realtime.realtime_audio_formats_param import AudioPCM

from reachy_mini_deeplit.config import config, get_speech_languages, parse_azure_openai_endpoint
from reachy_mini_deeplit.prompts import get_session_language
from reachy_mini_deeplit.tools.core_tools import ToolSpec, ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler
from reachy_mini_deeplit.deeplit_robotics.conversation import summarize_conversation


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection


logger = logging.getLogger(__name__)

AZURE_SAMPLE_RATE: Final = 24000
# Tags the side request for the user's words; the server echoes it in response.created.
USER_TEXT_METADATA_KEY = "reachy_mini_deeplit"
USER_TEXT_KIND = "user_text"
USER_TEXT_INSTRUCTIONS = (
    "Write down exactly what the user said in the referenced audio, word for word, in the language and script "
    "they spoke. Output only their words: no quotes, no translation, no comment. If nothing intelligible was "
    "said, output nothing."
)
# Asked again as a written message after the audio: on quiet speech this kept the model from answering it.
USER_TEXT_REQUEST = (
    "Transcribe the audio message above verbatim, in the language and script it was spoken in. Do not answer "
    "it or do what it asks: reply with its exact words only, no quotes, no translation. If nothing intelligible "
    "was said, reply with nothing."
)


class AzureHandler(DeeplitRoboticsHandler):
    """The conversation on an Azure OpenAI realtime deployment."""

    HOLDS_REPLIES: ClassVar[bool] = True

    def __init__(self, deps: ToolDependencies, instance_path: Optional[str] = None):
        """Initialize the handler."""
        super().__init__(deps, instance_path=instance_path)
        self._deployment = ""
        # Older turns are folded into the personality's summary by the realtime model, on a side connection.
        self.conversation.write_summary = lambda previous, turns: summarize_conversation(
            self.client, self._deployment, previous, turns
        )
        self._mic_resampler = soxr.ResampleStream(self.SAMPLE_RATE, AZURE_SAMPLE_RATE, 1, dtype="int16")
        # One converter per reply, so a reply cut short leaves nothing behind for the next.
        self._reply_resampler: soxr.ResampleStream | None = None
        self._reply_resampler_id: str | None = None
        # The reply audio being played: its item and content part, and how many milliseconds were queued.
        self._reply_item: tuple[str, int] | None = None
        self._reply_item_ms = 0.0
        # Side requests for the user's words: response id -> the user's audio item.
        self._user_text_requests: dict[str, str] = {}

    async def _build_realtime_client(self) -> AsyncOpenAI:
        endpoint = (config.AZURE_OPENAI_ENDPOINT or "").strip()
        api_key = (config.AZURE_OPENAI_API_KEY or "").strip()
        deployment = (config.AZURE_OPENAI_REALTIME_DEPLOYMENT or "").strip()
        if not (endpoint and api_key and deployment):
            raise RuntimeError(
                "AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_REALTIME_DEPLOYMENT "
                "must be set when HF_REALTIME_CONNECTION_MODE=azure"
            )
        base_url, websocket_base_url = parse_azure_openai_endpoint(endpoint)
        self._deployment = deployment
        self._realtime_connect_query = {"model": deployment}
        logger.info("Using Azure OpenAI realtime deployment %s at %s", deployment, base_url)
        return AsyncOpenAI(api_key=api_key, base_url=base_url, websocket_base_url=websocket_base_url)

    def _get_session_config(self, tool_specs: list[ToolSpec]) -> RealtimeSessionCreateRequestParam:
        session = super()._get_session_config(tool_specs)
        audio = session["audio"]
        audio["input"]["format"] = audio["output"]["format"] = AudioPCM(type="audio/pcm", rate=AZURE_SAMPLE_RATE)
        # No transcription model: the realtime model writes the user's words down itself (_ask_for_user_words).
        del audio["input"]["transcription"]
        turn_detection = audio["input"]["turn_detection"]
        if self.speakers.replies_wait and turn_detection is not None:
            # The app starts each reply itself, once it knows who spoke.
            turn_detection["create_response"] = False
        return session

    async def change_voice(self, voice: str) -> str:
        """Change the voice: OpenAI refuses a new one once the model has spoken, so a new session takes it."""
        message = await super().change_voice(voice)
        if self.connection is None:
            return message
        try:
            await self._restart_session()
        except Exception as exc:
            logger.warning("Failed to restart the session for the voice change: %s", exc)
            return "Voice change failed. Will take effect on next connection."
        return f"Voice changed to {self._voice_override}."

    async def _on_session_open(self, conn: "AsyncRealtimeConnection") -> None:
        self._mic_resampler = soxr.ResampleStream(self.SAMPLE_RATE, AZURE_SAMPLE_RATE, 1, dtype="int16")
        self._reply_item = None
        self._reply_item_ms = 0.0
        self._user_text_requests.clear()
        await super()._on_session_open(conn)

    async def _on_event(self, event: RealtimeServerEvent) -> bool:
        if await self._on_user_text_event(event):
            return True
        if event.type == "error" and event.error.code == "cannot_update_voice":
            # A live voice update after the model spoke; change_voice and apply_personality reopen the session.
            return True
        if await super()._on_event(event):
            return True
        if event.type == "input_audio_buffer.committed":
            await self._ask_for_user_words(event.item_id)
            if self.speakers.replies_wait:
                self._spawn(self._reply_once_speaker_known(event.item_id))
        elif event.type == "response.output_audio.delta" and event.response_id not in self._discarded_response_ids:
            item = (event.item_id, event.content_index)
            if item != self._reply_item:
                self._reply_item, self._reply_item_ms = item, 0.0
        elif (
            event.type == "response.output_audio.done"
            and event.response_id not in self._discarded_response_ids
            and event.response_id == self._reply_resampler_id
            and self._reply_resampler is not None
        ):
            # The converter holds back ~16 ms; without this the reply's last syllable is clipped.
            tail = self._reply_resampler.resample_chunk(np.zeros(0, dtype=np.int16), last=True)
            self._reply_resampler = None
            await self._queue_robot_rate_audio(tail)
        return False

    async def _ask_for_user_words(self, item_id: str) -> None:
        """Start the user's turn and ask the realtime model, beside its spoken reply, for the user's words."""
        # What transcription-completed starts on the other backends, at the end of the user's turn.
        self._mark_activity("user_turn_committed")
        self._turn_user_done_at = time.perf_counter()
        self._turn_response_created_at = None
        self._turn_first_audio_at = None
        self._in_flight_tool_calls.clear()
        self._tool_batch_needs_response = False
        if self.connection is None:
            return
        instructions, ask = USER_TEXT_INSTRUCTIONS, USER_TEXT_REQUEST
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
            "metadata": {USER_TEXT_METADATA_KEY: USER_TEXT_KIND, "item_id": item_id},
        }
        try:
            await self.connection.response.create(response=request)
        except Exception as exc:
            logger.warning("Could not ask the realtime model for the user's words: %s", exc)

    async def _on_user_text_event(self, event: RealtimeServerEvent) -> bool:
        """Take the events of a side request for the user's words; return whether the event was one."""
        if event.type == "response.created":
            metadata = event.response.metadata or {}
            if metadata.get(USER_TEXT_METADATA_KEY) != USER_TEXT_KIND or event.response.id is None:
                return False
            self._user_text_requests[event.response.id] = metadata.get("item_id", "")
            return True
        if event.type == "response.done":
            if event.response.id not in self._user_text_requests:
                return False
            del self._user_text_requests[event.response.id]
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
        if not text:
            return
        # Not "user_transcription_completed": these words arrive about a second late, often while the robot
        # already answers, and the page would flip back to "Thinking".
        self._mark_activity("user_text_received")
        await self._take_user_turn(item_id, text)
        self._turn_had_reaction = False
        self._play_gesture(text, "react")

    async def _reply_once_speaker_known(self, item_id: str) -> None:
        if await self.speakers.note_before_reply(item_id) and self.connection is not None:
            await self._safe_response_create()

    async def _queue_reply_audio(self, decoded_pcm: NDArray[np.int16]) -> None:
        if self._reply_resampler is None or self._reply_resampler_id != self._audio_response_id:
            self._reply_resampler = soxr.ResampleStream(AZURE_SAMPLE_RATE, self.SAMPLE_RATE, 1, dtype="int16")
            self._reply_resampler_id = self._audio_response_id
        await self._queue_robot_rate_audio(self._reply_resampler.resample_chunk(decoded_pcm.reshape(-1)))

    async def _queue_robot_rate_audio(self, pcm: NDArray[np.int16]) -> None:
        if pcm.size:
            self._reply_item_ms += pcm.size * 1000 / self.SAMPLE_RATE
            await super()._queue_reply_audio(pcm.reshape(1, -1))

    def _wire_audio(self, audio_frame: NDArray[np.int16]) -> bytes:
        super()._wire_audio(audio_frame)  # the speakers hear the robot's own 16 kHz
        # Empty while the converter holds the frame back for the next one; nothing is sent then.
        resampled: NDArray[np.int16] = self._mic_resampler.resample_chunk(audio_frame)
        return resampled.tobytes()

    async def _interrupt_playback(
        self, *, audio_response_id: str | None = None, cancel_response_id: str | None = None
    ) -> None:
        # Azure writes a reply long before the robot has said it: without cutting it down to what was heard, the
        # model believes the user heard all of it and carries on from words never spoken. Pollen's conditions for
        # an interruption, checked before it clears the playback clock:
        heard: tuple[str, int, int] | None = None
        still_to_play_ms = max(0.0, self._reply_audio_ends_at - time.monotonic()) * 1000
        if (
            not self._finishing_speech
            and not self._playback_interrupted
            and audio_response_id in (None, self._audio_response_id)
            and self._reply_item is not None
            and still_to_play_ms > 0
        ):
            item_id, content_index = self._reply_item
            self._reply_item = None
            heard = item_id, content_index, int(max(0.0, self._reply_item_ms - still_to_play_ms))
        await super()._interrupt_playback(audio_response_id=audio_response_id, cancel_response_id=cancel_response_id)
        if heard is None or self.connection is None:
            return
        item_id, content_index, heard_ms = heard
        try:
            await self.connection.conversation.item.truncate(
                item_id=item_id, content_index=content_index, audio_end_ms=heard_ms
            )
        except (ConnectionClosed, httpx.HTTPError, OSError) as exc:
            logger.warning("Failed to cut the interrupted reply down to what was heard: %s", exc)
