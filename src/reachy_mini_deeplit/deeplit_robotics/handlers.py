"""Deeplit Robotics' realtime handlers: Pollen's Hugging Face handler with the conversation features added.

``DeeplitRoboticsHandler`` runs on Pollen's Hugging Face servers; ``DeeplitRoboticsVoiceHandler`` on the Deeplit voice
server. On both the robot tells the voices in the room apart (speakers.py), saves and replays each personality's
conversation (conversation.py), tells the model what the robot sees (vision_scene.py), keeps the page's status on what
happens in the room, and answers a move the model made without a word.
"""

import json
import time
import asyncio
import logging
from typing import TYPE_CHECKING, Any, Tuple, ClassVar, Optional
from collections.abc import Callable, Coroutine

import numpy as np
from openai import AsyncOpenAI
from numpy.typing import NDArray
from openai.types.realtime import (
    RealtimeServerEvent,
    RealtimeSessionCreateRequestParam,
    ConversationItemInputAudioTranscriptionCompletedEvent,
)

from reachy_mini_deeplit.tools import core_tools
from reachy_mini_deeplit.prompts import get_session_instructions
from reachy_mini_deeplit.gestures import GestureKind
from reachy_mini_deeplit.streaming import AdditionalOutputs
from reachy_mini_deeplit.tools.core_tools import ToolSpec, ToolDependencies, get_tool_specs
from reachy_mini_deeplit.huggingface_realtime import (
    HuggingFaceRealtimeHandler,
    to_realtime_tools_config,
    _build_openai_compatible_client_from_realtime_url,
)
from reachy_mini_deeplit.deeplit_robotics.modes import backend_voice, deeplit_voice_ws_url
from reachy_mini_deeplit.deeplit_robotics.memory import active_memory_scope
from reachy_mini_deeplit.deeplit_robotics.settings import settings
from reachy_mini_deeplit.deeplit_robotics.speakers import SpeakerTurns
from reachy_mini_deeplit.deeplit_robotics.vision_log import log_event, log_tool_call
from reachy_mini_deeplit.deeplit_robotics.conversation import GREETING_METADATA, SavedConversation
from reachy_mini_deeplit.deeplit_robotics.vision_scene import (
    SceneNotes,
    current_scene,
    callable_tools,
    personality_sees,
    take_look_follow_up,
)


if TYPE_CHECKING:
    from openai.resources.realtime.realtime import AsyncRealtimeConnection

    from reachy_mini_deeplit.deeplit_robotics.panel import ConversationPanel


logger = logging.getLogger(__name__)

# A session that lived this long and then ended (Azure ends each one after 60 minutes) is reopened at once.
SESSION_REOPEN_AFTER_S = 60.0
# The page's status falls back to "Ready" 1.5 s after the last activity. On Azure nothing streams while someone
# speaks (no partial transcripts) and the reply's audio arrives in one burst, seconds before the robot has said it,
# so the status is repeated at this interval for as long as either lasts.
STATUS_BEAT_S = 0.5
# Some chat models (DeepSeek behind Deeplit voice) make a move without a word: the robot then answers once the move
# has started, at most once a turn so that answer cannot start another.
SILENT_MOVE_TOOLS = frozenset({"move_head", "dance", "play_emotion", "sweep_look"})


class DeeplitRoboticsHandler(HuggingFaceRealtimeHandler):
    """Pollen's realtime conversation with speakers, saved conversations and the page's live status."""

    GREETING_RESPONSE_CREATE: ClassVar[dict[str, Any]] = {"response": {"metadata": GREETING_METADATA}}
    # Whether this backend lets the app start each reply itself, once it knows who spoke.
    HOLDS_REPLIES: ClassVar[bool] = False
    # The console's conversation panels, which follow the personality of each new session.
    panel: "ConversationPanel | None" = None

    def __init__(self, deps: ToolDependencies, instance_path: Optional[str] = None):
        """Initialize the handler."""
        super().__init__(deps, instance_path=instance_path)
        self.speakers = SpeakerTurns(lambda: self.connection, holds_replies=self.HOLDS_REPLIES)
        self.scene = SceneNotes(lambda: self.connection, lambda: current_scene() if personality_sees() else None)
        self.conversation = SavedConversation(instance_path, self.refresh_instructions)
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._shut_down = False
        self._status_beat_at = 0.0
        # "assistant_transcript_done" is held back until the reply's audio has played.
        self._reply_done_timer: asyncio.TimerHandle | None = None
        # The turn (by when the user finished it) that already got a follow-up for a silent move.
        self._silent_move_turn: float | None = None

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _run_realtime_session(self) -> None:
        self._shut_down = False
        self.speakers.start_session()
        self.scene.start_session()
        opened_at = time.monotonic()
        await super()._run_realtime_session()
        lived = time.monotonic() - opened_at >= SESSION_REOPEN_AFTER_S
        if lived and not (self._shut_down or self._session_restart_requested):
            # start_up opens the next session at once; otherwise the console would retry seconds later.
            logger.info("The realtime server ended the session; opening a new one")
            self._session_restart_requested = True

    async def _on_session_open(self, conn: "AsyncRealtimeConnection") -> None:
        scope = active_memory_scope()
        show = self.panel is not None and self.panel.session_opened(scope)
        # Before the microphone reaches the session: no speech is interleaved with the replayed turns.
        turns = await self.conversation.open(conn, scope)
        if show:
            for turn in turns:
                self._emit_transcript(turn.role, turn.text, True)

    async def _on_event(self, event: RealtimeServerEvent) -> bool:
        if self.speakers.on_event(event) or self.scene.on_event(event):
            return True
        _log_conversation(event)
        if event.type == "input_audio_buffer.speech_started":
            self.conversation.user_started(event.item_id)
            # Before the user's words are committed: the model reads what the robot sees as it answers them.
            self._spawn(self.scene.update())
        elif event.type == "response.created":
            self.conversation.reply_started(event.response)
        elif event.type == "response.done":
            self.conversation.reply_ended(event.response.id)
        elif (
            event.type == "response.output_audio_transcript.done"
            and event.response_id not in self._discarded_response_ids
        ):
            await self.conversation.save_reply(event.response_id, event.transcript)
        return False

    async def _on_user_transcript(
        self, event: ConversationItemInputAudioTranscriptionCompletedEvent, transcript: str
    ) -> None:
        await self._take_user_turn(event.item_id, transcript)

    async def _take_user_turn(self, item_id: str, text: str) -> None:
        """Show and save a user's turn, with its speaker once known, without holding up the session loop."""
        if self.speakers.pending(item_id):
            self._spawn(self._show_user_turn(item_id, text))
        else:
            await self._show_user_turn(item_id, text)

    async def _show_user_turn(self, item_id: str, text: str) -> None:
        speaker = await self.speakers.speaker_for(item_id)
        await self.output_queue.put(AdditionalOutputs({"role": "user", "content": text}))
        self._emit_transcript("user", text, True, **(speaker.transcript_fields() if speaker else {}))
        # Saved without the speaker: the numbers only hold in this conversation.
        await self.conversation.save_user_turn(item_id, text)

    def _wire_audio(self, audio_frame: NDArray[np.int16]) -> bytes:
        self.speakers.hear(audio_frame)
        return super()._wire_audio(audio_frame)

    def _follows_up(self, tool: core_tools.Tool) -> bool:
        # A look reports what the camera saw at the new pose: always spoken, even after "let me look" (look.py).
        if tool.name == "move_head" and take_look_follow_up():
            return True
        if (
            tool.name not in SILENT_MOVE_TOOLS
            or self._turn_user_done_at is None
            or self._turn_first_audio_at is not None
            or self._silent_move_turn == self._turn_user_done_at
        ):
            return False
        self._silent_move_turn = self._turn_user_done_at
        logger.info("Tool '%s' ran without a word this turn: asking for a spoken follow-up", tool.name)
        return True

    def _resolve_backend_voice(self, voice: str | None, *, source: str, fallback: str | None = None) -> str | None:
        # Deeplit voice offers other voices: each of Pollen's has a stand-in there.
        return super()._resolve_backend_voice(voice and backend_voice(voice), source=source, fallback=fallback)

    async def receive(self, frame: Tuple[int, NDArray[np.int16]]) -> None:
        """Send a microphone frame to the session, and keep the page's status on who is speaking."""
        await super().receive(frame)
        if not self._finishing_speech:
            self._beat_status()

    def _beat_status(self) -> None:
        now = time.monotonic()
        if now - self._status_beat_at < STATUS_BEAT_S:
            return
        robot_speaking = self._reply_audio_ends_at > now and not self._playback_interrupted
        if self._server_speech or (self._local_speech and not robot_speaking):
            reason = "user_speech_started"
        elif robot_speaking:
            reason = "assistant_audio_delta"
        else:
            return
        self._status_beat_at = now
        # The page only: what the local detector hears must not keep the robot from its idle timer.
        if self._activity_observer is not None:
            try:
                self._activity_observer(reason)
            except Exception:
                logger.debug("activity observer raised (ignored)", exc_info=True)

    def _mark_activity(self, reason: str) -> None:
        if reason != "assistant_transcript_done":
            super()._mark_activity(reason)
            return
        # The server finished writing the reply; the page hears "done" once the robot has said it.
        if self._reply_done_timer is not None:
            self._reply_done_timer.cancel()
            self._reply_done_timer = None
        delay = self._reply_audio_ends_at - time.monotonic()
        if delay > 0:
            self._reply_done_timer = asyncio.get_running_loop().call_later(delay, super()._mark_activity, reason)
        else:
            super()._mark_activity(reason)

    async def _interrupt_playback(
        self, *, audio_response_id: str | None = None, cancel_response_id: str | None = None
    ) -> None:
        # Pollen's own conditions for an interruption: the reply cut short is not "done".
        stops_reply = not self._finishing_speech and audio_response_id in (None, self._audio_response_id)
        if stops_reply and self._reply_done_timer is not None:
            self._reply_done_timer.cancel()
            self._reply_done_timer = None
        await super()._interrupt_playback(audio_response_id=audio_response_id, cancel_response_id=cancel_response_id)

    def _get_session_config(self, tool_specs: list[ToolSpec]) -> RealtimeSessionCreateRequestParam:
        return super()._get_session_config(callable_tools(tool_specs))

    async def refresh_tools(self) -> bool:
        """Push the ticked tools to the live session; Live vision, passive, only changes the prompt."""
        if not await super().refresh_tools() or self.connection is None:
            return False
        await self.connection.session.update(
            session=RealtimeSessionCreateRequestParam(
                type="realtime",
                instructions=get_session_instructions(self.instance_path),
                tools=to_realtime_tools_config(callable_tools(get_tool_specs())),
            )
        )
        return True

    def voices_report(self) -> dict[str, object]:
        """Return the voices heard so far and the last turns' results, for the Speakers page."""
        return self.speakers.report()

    def reset_voices(self) -> None:
        """Forget the voices heard so far (the Speakers page's Start over)."""
        self.speakers.reset()

    async def forget_live_conversation(self, scope: str, delete: Callable[[], None]) -> bool:
        """Forget the live session's conversation and start the session over without it; False if it is another's."""
        if self.connection is None or scope != self.conversation.scope:
            return False
        await self.conversation.forget(delete)
        await self._restart_session()
        return True

    async def shutdown(self) -> None:
        """Shutdown the handler; a summary in progress is left for the next session."""
        self._shut_down = True
        self.conversation.cancel_summary()
        await super().shutdown()


class DeeplitRoboticsVoiceHandler(DeeplitRoboticsHandler):
    """The conversation on the Deeplit voice server, reached through the Deeplit services address and key."""

    def __init__(self, deps: ToolDependencies, instance_path: Optional[str] = None):
        """Initialize the handler."""
        super().__init__(deps, instance_path=instance_path)
        # Whether the reply under way has offered its first sentence to the gesture model.
        self._reply_offered_gesture = False

    async def _on_event(self, event: RealtimeServerEvent) -> bool:
        if event.type == "response.created":
            self._reply_offered_gesture = False
        return await super()._on_event(event)

    def _play_gesture(self, text: str, kind: GestureKind, delay: float = 0.0) -> None:
        # Pollen's code matches a gesture to each piece of reply text. Pollen's server sends a reply whole, this one
        # sentence by sentence: only the first is offered, so a reply gets at most one gesture here too.
        if kind == "say":
            if self._reply_offered_gesture:
                return
            self._reply_offered_gesture = True
        super()._play_gesture(text, kind, delay)

    def _get_session_config(self, tool_specs: list[ToolSpec]) -> RealtimeSessionCreateRequestParam:
        session = super()._get_session_config(tool_specs)
        # The server's transcription finds the language itself; the chosen language still reaches the instructions.
        session["audio"]["input"]["transcription"].pop("language", None)
        return session

    async def _build_realtime_client(self) -> AsyncOpenAI:
        url = deeplit_voice_ws_url()
        if not url:
            raise RuntimeError(
                "Deeplit Robotics voice needs the Deeplit Robotics services address and key in Settings"
            )
        client, self._realtime_connect_query = _build_openai_compatible_client_from_realtime_url(
            url, settings.services_api_key
        )
        logger.info("Using Deeplit voice at %s", url)
        return client


# Conversation events for Live vision's debug log: who speaks when, and which tools run (no words).
_LOGGED_EVENTS = {
    "input_audio_buffer.speech_started": "user_speech_started",
    "input_audio_buffer.speech_stopped": "user_speech_stopped",
    "response.created": "reply_started",
    "response.done": "reply_ended",
}


def _log_conversation(event: RealtimeServerEvent) -> None:
    if event.type in _LOGGED_EVENTS:
        log_event(_LOGGED_EVENTS[event.type])
    elif event.type == "response.function_call_arguments.done":
        try:
            arguments = json.loads(event.arguments or "{}")
        except ValueError:
            arguments = {}
        log_tool_call(event.name, arguments if isinstance(arguments, dict) else {})
