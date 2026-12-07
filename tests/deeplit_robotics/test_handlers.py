"""The Deeplit Robotics handlers on Pollen's Hugging Face servers and on the Deeplit voice server.

The full sessions run Pollen's own session loop against a scripted server, so they fail when a hook or a private
field of Pollen's handler they rely on changes.
"""

import time
import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from realtime_fakes import (
    VOICE_A,
    FakeClient,
    FakePrints,
    FakeConnection,
    deps,
    tone,
    drain,
    event,
    pause,
    response,
    microphone,
    audio_delta,
    fake_openai,
    transcripts,
    quiet_session,
)

import reachy_mini_deeplit.huggingface_realtime as hf_mod
import reachy_mini_deeplit.deeplit_robotics.handlers as handlers_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.tools.move_head import MoveHead
from reachy_mini_deeplit.deeplit_robotics import speakers
from reachy_mini_deeplit.tools.go_to_sleep import GoToSleep
from reachy_mini_deeplit.deeplit_robotics.modes import DEEPLIT_VOICES, handler_class
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler, DeeplitRoboticsVoiceHandler
from reachy_mini_deeplit.deeplit_robotics.settings import settings
from reachy_mini_deeplit.deeplit_robotics.conversation import GREETING_METADATA
from reachy_mini_deeplit.tools.background_tool_manager import ToolState, ToolNotification
from reachy_mini_deeplit.deeplit_robotics.conversation_store import append_turn, recent_turns


@pytest.fixture(autouse=True)
def _keep_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPLIT_VOICE_WS_URL", raising=False)
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})


class FakePanel:
    """The console's conversation panels: shows a personality's saved turns on its first session only."""

    def __init__(self) -> None:
        """Start with nothing shown."""
        self.opened: list[str] = []

    def session_opened(self, personality: str) -> bool:
        """Record the session; show its turns the first time."""
        self.opened.append(personality)
        return self.opened.count(personality) == 1


@pytest.mark.asyncio
async def test_a_hugging_face_session_shows_who_spoke_and_saves_the_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end on Pollen's loop: replay, speaker, saved turns without the greeting, status and audio."""
    append_turn(None, "default", "assistant", "Welcome back.", at=1)
    monkeypatch.setattr(speakers, "client_from_config", lambda: FakePrints(VOICE_A))
    handler = DeeplitRoboticsHandler(deps())
    quiet_session(monkeypatch, handler)
    monkeypatch.setattr(hf_mod, "get_session_greeting_prompt", lambda: "Say hello.")
    handler.panel = FakePanel()
    shown = transcripts(handler)
    greeting = response("greeting-1", dict(GREETING_METADATA))
    conn = FakeConnection(
        [
            microphone(handler, 0.2),
            event("input_audio_buffer.speech_started"),
            microphone(handler, 2.0),
            event("input_audio_buffer.speech_stopped"),
            pause(),
            event("input_audio_buffer.committed"),
            event("conversation.item.input_audio_transcription.completed", transcript=" Hallo robot "),
            event("response.created", response=greeting),
            event("response.output_audio_transcript.done", response_id="greeting-1", transcript="Hi!"),
            event("response.done", response=greeting),
            event("response.created"),
            *(audio_delta(tone(320, 16000)) for _ in range(3)),
            event("response.output_audio_transcript.done", transcript="Hello, human."),
            event("response.output_audio.done"),
            event("response.done"),
        ]
    )
    handler.client = FakeClient(conn)

    await handler._run_realtime_session()
    await asyncio.gather(*handler._background_tasks)

    assert shown == [
        ("assistant", "Welcome back.", {}),
        ("user", "Hallo robot", {"speaker": "Speaker 1"}),
        ("assistant", "Hi!", {}),
        ("assistant", "Hello, human.", {}),
    ]
    assert [turn.text for turn in recent_turns(None, "default")] == ["Welcome back.", "Hallo robot", "Hello, human."]
    created = [call.kwargs for call in conn.response.create.await_args_list]
    assert {"response": {"metadata": GREETING_METADATA}} in created
    note = conn.conversation.item.create.await_args_list[-1].kwargs
    assert note["event_id"].startswith(speakers.SPEAKER_NOTE_EVENT_PREFIX) and "previous_item_id" not in note
    assert len(conn.sent_audio()) == 2 * 16000 * 2.2  # every frame, as Pollen sends it
    frames = [item for item in drain(handler) if isinstance(item, tuple)]
    assert [(rate, array.size) for rate, array in frames] == [(16000, 320)] * 3
    assert handler.panel.opened == ["default"]


@pytest.mark.asyncio
async def test_a_deeplit_voice_session_connects_with_the_services_key_and_leaves_the_language_to_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end from start_up: the services address and key, no language, a tts voice, the user's line saved."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    settings.services_url, settings.services_api_key = "https://services.example.net", "services-secret"
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "fr")
    monkeypatch.setattr(speakers, "client_from_config", lambda: None)
    assert handler_class() is DeeplitRoboticsVoiceHandler
    handler = DeeplitRoboticsVoiceHandler(deps())
    quiet_session(monkeypatch, handler)
    shown = transcripts(handler)
    conn = FakeConnection(
        [
            event("input_audio_buffer.speech_started"),
            event("conversation.item.input_audio_transcription.completed", transcript="Bonjour"),
            event("response.created"),
            event("response.output_audio_transcript.done", transcript="Bonjour !"),
        ]
    )
    build, made = fake_openai(conn)
    monkeypatch.setattr(hf_mod, "AsyncOpenAI", build)

    await handler.start_up()

    assert (made[0]["api_key"], made[0]["websocket_base_url"]) == ("services-secret", "wss://services.example.net/v1")
    audio = conn.session.update.await_args.kwargs["session"]["audio"]
    assert audio["input"]["transcription"] == {"model": "gpt-4o-transcribe"}
    assert audio["input"]["format"] == {"type": "audio/pcm", "rate": None}
    assert audio["output"]["voice"] in DEEPLIT_VOICES
    assert shown == [("user", "Bonjour", {}), ("assistant", "Bonjour !", {})]
    assert [turn.text for turn in recent_turns(None, "default")] == ["Bonjour", "Bonjour !"]


@pytest.mark.asyncio
async def test_deeplit_voice_needs_the_services_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the services address the connection stops with a message naming the setting."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    settings.services_url = None

    with pytest.raises(RuntimeError, match="Deeplit Robotics services address"):
        await DeeplitRoboticsVoiceHandler(deps())._build_realtime_client()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "robot_spoke", "follow_ups"),
    [("move_head", False, 1), ("move_head", True, 0), ("go_to_sleep", False, 0)],
)
async def test_a_move_made_without_a_word_gets_one_spoken_follow_up_a_turn(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, robot_spoke: bool, follow_ups: int
) -> None:
    """A move the model made without a word is answered once a turn; sleep stays silent, as do turns with words."""
    monkeypatch.setattr(hf_mod.core_tools, "get_tools", lambda: {"move_head": MoveHead(), "go_to_sleep": GoToSleep()})
    handler = DeeplitRoboticsHandler(deps())
    handler.connection = FakeConnection()
    handler._turn_user_done_at = time.perf_counter()
    handler._turn_first_audio_at = time.perf_counter() if robot_spoke else None

    for call_id in ("c1", "c2"):
        await handler._handle_tool_result(
            ToolNotification(
                id=call_id, tool_name=tool_name, is_idle_tool_call=False, status=ToolState.COMPLETED, result={"ok": 1}
            )
        )

    assert handler._pending_responses.qsize() == follow_ups
    handler._turn_user_done_at = time.perf_counter()  # the next turn may get one again
    await handler._handle_tool_result(
        ToolNotification(id="c3", tool_name=tool_name, is_idle_tool_call=False, status=ToolState.COMPLETED, result={})
    )
    assert handler._pending_responses.qsize() == 2 * follow_ups


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler_type", "offered"),
    [
        # The Deeplit voice server sends a reply sentence by sentence: only each reply's first goes to the model.
        (DeeplitRoboticsVoiceHandler, ["Hello there.", "Of course."]),
        # Pollen's servers send a reply whole, so every piece of it is offered, as in Pollen's app.
        (DeeplitRoboticsHandler, ["Hello there.", " I am Reachy.", " Nice to meet you.", "Of course."]),
    ],
)
async def test_a_reply_offers_one_sentence_to_the_gesture_model_on_deeplit_voice(
    monkeypatch: pytest.MonkeyPatch, handler_type: type[DeeplitRoboticsHandler], offered: list[str]
) -> None:
    """At most one gesture a reply on the Deeplit voice server, as on Pollen's; the user's words still get theirs."""
    monkeypatch.setattr(config, "GESTURES_ENABLED", True)
    monkeypatch.setattr(speakers, "client_from_config", lambda: None)
    handler = handler_type(deps())
    quiet_session(monkeypatch, handler)
    handler._gestures = MagicMock()
    handler._gestures_loading = MagicMock()  # loaded: nothing to download
    matched: list[tuple[str, str]] = []

    async def match(_library: Any, text: str, kind: str, *_args: Any, **_kwargs: Any) -> None:
        matched.append((kind, text))

    monkeypatch.setattr(handler, "_match_gesture", match)

    def delta(text: str, reply: str) -> Any:
        return event("response.output_audio_transcript.delta", delta=text, response_id=reply)

    conn = FakeConnection(
        [
            event("input_audio_buffer.speech_started"),
            event("conversation.item.input_audio_transcription.completed", transcript="Hi Reachy"),
            event("response.created"),
            delta("Hello there.", "reply-1"),
            delta(" I am Reachy.", "reply-1"),
            delta(" Nice to meet you.", "reply-1"),
            event("response.created", response=response("reply-2")),
            delta("Of course.", "reply-2"),
            pause(0.05),
        ]
    )
    handler.client = FakeClient(conn)

    await handler._run_realtime_session()
    await asyncio.sleep(0)

    assert matched == [("react", "Hi Reachy"), *(("say", text) for text in offered)]


# ---- the page's status
def _activity(handler: DeeplitRoboticsHandler) -> list[str]:
    seen: list[str] = []
    handler.set_activity_observer(seen.append)
    return seen


def test_status_says_listening_for_as_long_as_someone_speaks_without_touching_the_idle_timer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No partial transcripts on Azure: the status is repeated while speech lasts, at most every 0.5 s."""
    handler = DeeplitRoboticsHandler(deps())
    seen = _activity(handler)
    handler._server_speech = True
    idle_since = handler.last_activity_time
    clock = iter([10.0, 10.2, 10.6, 11.2])
    monkeypatch.setattr(handlers_mod.time, "monotonic", lambda: next(clock))

    for _ in range(4):
        handler._beat_status()

    assert seen == ["user_speech_started"] * 3
    assert handler.last_activity_time == idle_since


@pytest.mark.asyncio
async def test_status_says_speaking_until_the_reply_has_played() -> None:
    """The robot's own voice on its microphone is not someone speaking."""
    handler = DeeplitRoboticsHandler(deps())
    seen = _activity(handler)
    handler._reply_audio_ends_at = time.monotonic() + 5.0
    handler._local_speech = True  # its own voice, heard by the local detector

    await handler.receive((16000, np.zeros(320, np.int16)))

    assert seen == ["assistant_audio_delta"]


@pytest.mark.asyncio
async def test_reply_done_waits_for_the_audio_and_an_interruption_cancels_it() -> None:
    """The reply is done once its audio has played: earlier, the page would show Ready while the robot talks."""
    handler = DeeplitRoboticsHandler(deps())
    seen = _activity(handler)
    handler._reply_audio_ends_at = time.monotonic() + 0.05
    handler._mark_activity("assistant_transcript_done")
    assert seen == []
    await asyncio.sleep(0.1)
    assert seen == ["assistant_transcript_done"]

    seen.clear()
    handler._reply_audio_ends_at = time.monotonic() + 0.05
    handler._mark_activity("assistant_transcript_done")
    await handler._interrupt_playback()
    await asyncio.sleep(0.1)
    assert "assistant_transcript_done" not in seen


# ---- sessions that end
def _sessions(monkeypatch: pytest.MonkeyPatch, handler: DeeplitRoboticsHandler, lengths: list[float]) -> list[int]:
    """Make Pollen's session last ``lengths`` seconds, one after the other; return the sessions run."""
    runs: list[int] = []

    async def run_session(_self: Any) -> None:
        runs.append(len(runs))
        await asyncio.sleep(lengths[len(runs) - 1])

    monkeypatch.setattr(hf_mod.HuggingFaceRealtimeHandler, "_run_realtime_session", run_session)
    monkeypatch.setattr(handler, "_build_realtime_client", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(config, "LOCAL_VAD_ENABLED", False)
    monkeypatch.setattr(handlers_mod, "SESSION_REOPEN_AFTER_S", 0.05)
    return runs


@pytest.mark.asyncio
async def test_a_session_that_lived_and_ended_is_reopened_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Azure ends every session after 60 minutes: the next opens at once, not after the console's retry pause."""
    handler = DeeplitRoboticsHandler(deps())
    runs = _sessions(monkeypatch, handler, [0.06, 0.06, 0.0])

    await handler.start_up()  # the third, short-lived session is left to the console

    assert runs == [0, 1, 2]


@pytest.mark.asyncio
async def test_a_session_ended_by_shutdown_is_not_reopened(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shutdown closes the session the same way the server does; only the server's end reopens it."""
    handler = DeeplitRoboticsHandler(deps())
    runs = _sessions(monkeypatch, handler, [0.2])
    monkeypatch.setattr(type(handler.tool_manager), "shutdown", AsyncMock())

    running = asyncio.create_task(handler.start_up())
    await asyncio.sleep(0.1)
    await handler.shutdown()
    await running

    assert runs == [0]


# ---- the Speakers page and the Memory page reach the handler
@pytest.mark.asyncio
async def test_the_users_line_says_why_it_has_no_speaker_and_start_over_forgets_the_voices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Too little speech: the Talk view shows the reason; the Speakers page lists the turn until Start over."""
    monkeypatch.setattr(speakers, "client_from_config", lambda: FakePrints(None))
    handler = DeeplitRoboticsHandler(deps())
    handler.speakers.start_session()
    handler.connection = FakeConnection()
    shown = transcripts(handler)
    handler.speakers.on_event(event("input_audio_buffer.speech_started"))
    for _ in range(100):
        handler._wire_audio(np.full(320, 1000, np.int16))
    handler.speakers.on_event(event("input_audio_buffer.speech_stopped"))

    await handler._take_user_turn("item-1", "Bale")
    await asyncio.gather(*handler._background_tasks)

    assert shown == [("user", "Bale", {"speaker_reason": "too little speech to tell"})]
    assert handler.voices_report()["turns"][0]["reason"] == "too little speech to tell"
    handler.reset_voices()
    assert handler.voices_report() == {"voices": [], "turns": []}


@pytest.mark.asyncio
async def test_forgetting_the_live_conversation_restarts_the_session_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the live session's own personality: another one's conversation is the caller's to delete."""
    handler = DeeplitRoboticsHandler(deps())
    await handler.conversation.open(FakeConnection(), "default")
    handler.connection = FakeConnection()
    restart = AsyncMock()
    monkeypatch.setattr(handler, "_restart_session", restart)
    deleted: list[str] = []

    assert await handler.forget_live_conversation("queen_antennette", lambda: deleted.append("queen")) is False
    assert await handler.forget_live_conversation("default", lambda: deleted.append("default")) is True

    assert deleted == ["default"]
    restart.assert_awaited_once()


def test_pollen_voices_get_their_stand_ins_on_deeplit_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """A personality authored with one of Pollen's voices speaks with a Deeplit voice that stands in for it."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    handler = DeeplitRoboticsHandler(deps())

    assert handler._resolve_backend_voice("Aiden", source="test") in DEEPLIT_VOICES
    assert handler._resolve_backend_voice(None, source="test", fallback="x") == "x"
