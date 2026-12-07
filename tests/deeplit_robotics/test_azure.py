"""The Deeplit Robotics handler on an Azure OpenAI realtime deployment."""

import time
import asyncio
from types import SimpleNamespace
from pathlib import Path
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
import reachy_mini_deeplit.deeplit_robotics.azure as azure_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.deeplit_robotics import speakers
from reachy_mini_deeplit.conversation_store import append_turn, saved_turns
from reachy_mini_deeplit.deeplit_robotics.azure import USER_TEXT_REQUEST, USER_TEXT_INSTRUCTIONS, AzureHandler
from reachy_mini_deeplit.deeplit_robotics.conversation import GREETING_METADATA


@pytest.fixture(autouse=True)
def _azure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "azure")
    monkeypatch.setattr(config, "AZURE_OPENAI_ENDPOINT", "https://robot.openai.azure.com/")
    monkeypatch.setattr(config, "AZURE_OPENAI_API_KEY", "azure-secret")
    monkeypatch.setattr(config, "AZURE_OPENAI_REALTIME_DEPLOYMENT", "gpt-realtime-2.1")
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "auto")
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(speakers, "client_from_config", lambda: None)


def _user_text(text: str, item_id: str = "item-1", response_id: str = "user-text-1") -> list[SimpleNamespace]:
    """Return the server's events for the side request that writes down the user's words."""
    metadata = {"reachy_mini_deeplit": "user_text", "item_id": item_id}
    side = response(response_id, metadata)
    return [
        event("response.created", response=side),
        event("response.output_text.delta", response_id=response_id, delta=text[:2]),
        event("response.output_text.done", response_id=response_id, text=text),
        event("response.done", response=side),
    ]


@pytest.mark.asyncio
async def test_an_azure_session_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """From start_up: 24 kHz audio, the user's words with their speaker, replies held for it, saved turns, truncation.

    The saved turn replayed at the start is not shown again: without a console there is no panel to show it in.
    """
    append_turn(None, "default", "user", "From before", at=1)
    service = FakePrints(VOICE_A)
    monkeypatch.setattr(speakers, "client_from_config", lambda: service)
    handler = AzureHandler(deps())
    quiet_session(monkeypatch, handler)
    monkeypatch.setattr(hf_mod, "get_session_greeting_prompt", lambda: "Say hello.")
    shown = transcripts(handler)
    greeting = response("greeting-1", dict(GREETING_METADATA))
    reply_audio = tone(2400, 24000)  # 0.1 s at 24 kHz
    conn = FakeConnection(
        [
            event("response.created", response=greeting),
            event("response.output_audio_transcript.done", response_id="greeting-1", transcript="Hi!"),
            event("response.done", response=greeting),
            event("input_audio_buffer.speech_started"),
            microphone(handler, 2.0),
            event("input_audio_buffer.speech_stopped"),
            pause(),
            event("input_audio_buffer.committed"),
            pause(),
            *_user_text("  Salam Reachy \n"),
            pause(),
            event("response.created"),
            *(audio_delta(reply_audio) for _ in range(5)),
            event("response.output_audio_transcript.done", transcript="Salam!"),
            event("response.output_audio.done"),
            event("error", error=SimpleNamespace(code="cannot_update_voice", message="no", event_id=None)),
            event("input_audio_buffer.speech_started", item_id="item-2"),
            event("response.done"),
        ]
    )
    build, made = fake_openai(conn)
    monkeypatch.setattr(azure_mod, "AsyncOpenAI", build)

    await handler.start_up()
    await asyncio.gather(*handler._background_tasks)

    assert made == [
        {
            "api_key": "azure-secret",
            "base_url": "https://robot.openai.azure.com/openai/v1",
            "websocket_base_url": "wss://robot.openai.azure.com/openai/v1",
        }
    ]
    assert handler.client.connect_kwargs == {"extra_query": {"model": "gpt-realtime-2.1"}}
    audio = conn.session.update.await_args_list[0].kwargs["session"]["audio"]
    assert audio["input"]["format"] == audio["output"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert "transcription" not in audio["input"]
    assert audio["input"]["turn_detection"]["create_response"] is False  # the app starts the reply itself
    # 2 s of microphone audio at 24 kHz, less only the converter's look-ahead.
    assert 48000 - 600 <= len(conn.sent_audio()) // 2 <= 48000
    requests = [call.kwargs["response"] for call in conn.response.create.await_args_list if call.kwargs]
    assert requests[0] == {"metadata": GREETING_METADATA}
    assert requests[1]["conversation"] == "none" and requests[1]["input"][0] == {
        "type": "item_reference",
        "id": "item-1",
    }
    notes = [
        call.kwargs for call in conn.conversation.item.create.await_args_list if "previous_item_id" in call.kwargs
    ]
    assert notes[0]["previous_item_id"] == "item-1" and notes[0]["item"]["content"][0]["text"].startswith("Speaker 1")
    replies = [call.kwargs for call in conn.response.create.await_args_list if not call.kwargs]
    assert len(replies) == 1  # asked for once the speaker was known
    assert conn.conversation.item.create.await_args_list[0].kwargs["item"]["content"][0]["text"] == "From before"
    assert shown == [
        ("assistant", "Hi!", {}),
        ("user", "Salam Reachy", {"speaker": "Speaker 1"}),
        ("assistant", "Salam!", {}),
    ]
    assert [turn.text for turn in saved_turns(None, "default")] == ["From before", "Salam Reachy", "Salam!"]
    frames = [item for item in drain(handler) if isinstance(item, tuple)]
    assert {rate for rate, _ in frames} == {16000}
    assert sum(array.size for _, array in frames) == 5 * 1600  # the tail flushed at output_audio.done
    truncate = conn.conversation.item.truncate.await_args.kwargs
    assert (truncate["item_id"], truncate["content_index"]) == ("reply-item-1", 0)
    assert 0 <= truncate["audio_end_ms"] < 500  # the user spoke up right away
    assert not [item for item in drain(handler) if "[error]" in str(item)]


def test_azure_needs_its_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing key stops the connection with a message naming the settings, instead of a failed handshake."""
    monkeypatch.setattr(config, "AZURE_OPENAI_API_KEY", "")

    with pytest.raises(RuntimeError, match="AZURE_OPENAI_API_KEY"):
        asyncio.run(AzureHandler(deps())._build_realtime_client())


def test_without_voices_azure_replies_on_its_own() -> None:
    """The server starts each reply itself unless the app waits for the speaker."""
    handler = AzureHandler(deps())
    handler.speakers.start_session()

    turn_detection = handler._get_session_config([])["audio"]["input"]["turn_detection"]

    assert turn_detection == {"type": "server_vad", "interrupt_response": True}


def test_azure_session_in_farsi_tells_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Farsi conversation tells the model to speak Persian."""
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "fa")

    session = AzureHandler(deps())._get_session_config([])

    assert "Speak only Persian, starting with your first greeting" in session["instructions"]


@pytest.mark.parametrize("profile_dir", sorted(p for p in Path(config.PROFILES_DIRECTORY).iterdir() if p.is_dir()))
def test_azure_gives_every_built_in_personality_a_voice_of_its_gender(
    monkeypatch: pytest.MonkeyPatch, profile_dir: Path
) -> None:
    """Queen Antennette and the other women keep a woman's voice on Azure instead of the default man's."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", profile_dir.name)
    authored = next(
        (
            line.split("=", 1)[1].strip().strip('"')
            for line in (profile_dir / "profile.md").read_text().splitlines()
            if line.startswith("voice =")
        ),
        "Aiden",
    )

    voice = AzureHandler(deps()).get_current_voice()

    assert voice in hf_mod.get_available_voices()
    assert (voice in {"marin", "coral", "shimmer", "sage"}) == (authored in {"Serena", "Vivian", "Ono_Anna", "Sohee"})


@pytest.mark.asyncio
async def test_azure_voice_change_restarts_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenAI refuses a new voice once the model has spoken, so Azure takes it with a new session."""
    handler = AzureHandler(deps())
    handler.connection = FakeConnection()
    restart = AsyncMock()
    monkeypatch.setattr(handler, "_restart_session", restart)

    assert await handler.change_voice("coral") == "Voice changed to coral."

    assert handler.get_current_voice() == "coral"
    restart.assert_awaited_once()


@pytest.mark.asyncio
async def test_azure_personality_switch_restarts_with_the_new_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """A personality switch on Azure reopens the session, which carries the new voice."""
    handler = AzureHandler(deps())
    handler.connection = FakeConnection()
    restart = AsyncMock()
    monkeypatch.setattr(handler, "_restart_session", restart)
    monkeypatch.setattr(hf_mod.core_tools, "initialize_tools", lambda **_kwargs: None)

    assert await handler.apply_personality("queen_antennette") == "Applied personality and restarted realtime session."

    assert handler.get_current_voice() == "marin"
    restart.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(("language", "hint"), [("auto", None), ("fa", "They speak Persian.")])
async def test_a_finished_turn_asks_for_the_users_words_beside_the_reply(
    monkeypatch: pytest.MonkeyPatch, language: str, hint: str | None
) -> None:
    """A text-only side request over the turn's own audio, outside the conversation; the turn starts timing."""
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", language)
    handler = AzureHandler(deps())
    handler.connection = FakeConnection()
    handler._tool_batch_needs_response = True

    await handler._on_event(event("input_audio_buffer.committed", item_id="item-7"))

    request = handler.connection.response.create.await_args.kwargs["response"]
    assert (request["conversation"], request["output_modalities"], request["tool_choice"]) == (
        "none",
        ["text"],
        "none",
    )
    assert request["input"][0] == {"type": "item_reference", "id": "item-7"}
    ask = request["input"][1]["content"][0]["text"]
    assert ask.startswith(USER_TEXT_REQUEST) and ("Persian script" in ask) is (hint is not None)
    assert request["metadata"] == {"reachy_mini_deeplit": "user_text", "item_id": "item-7"}
    assert request["instructions"].startswith(USER_TEXT_INSTRUCTIONS)
    assert request["instructions"].endswith(hint or USER_TEXT_INSTRUCTIONS)
    assert handler._turn_user_done_at is not None and handler._tool_batch_needs_response is False


@pytest.mark.asyncio
async def test_a_side_request_that_fails_or_hears_nothing_shows_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused request costs that turn's text; silence comes back empty and is neither shown nor saved."""
    handler = AzureHandler(deps())
    quiet_session(monkeypatch, handler)
    shown = transcripts(handler)
    conn = FakeConnection(
        [event("input_audio_buffer.speech_started"), event("input_audio_buffer.committed"), *_user_text("   ")]
    )
    conn.response.create.side_effect = RuntimeError("socket closed")
    handler.client = FakeClient(conn)

    await handler._run_realtime_session()

    assert shown == [] and saved_turns(None, "default") == []
    assert handler._user_text_requests == {}


@pytest.mark.asyncio
async def test_the_users_late_words_do_not_put_the_page_back_on_thinking() -> None:
    """Azure's written-down words arrive about a second late, often while the robot already answers."""
    handler = AzureHandler(deps())
    seen: list[str] = []
    handler.set_activity_observer(seen.append)

    await handler._take_user_text("item-1", "Salam")

    assert "user_transcription_completed" not in seen and "user_text_received" in seen


@pytest.mark.asyncio
async def test_every_microphone_frame_reaches_the_turn_audio_even_when_the_converter_holds_it_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 24 kHz converter returns nothing for some frames: nothing is sent then, but the voice print has them."""
    monkeypatch.setattr(speakers, "client_from_config", lambda: FakePrints())
    handler = AzureHandler(deps())
    handler.speakers.start_session()
    handler.connection = FakeConnection()
    handler._mic_resampler = MagicMock()
    handler._mic_resampler.resample_chunk.side_effect = [np.zeros(0, np.int16), np.zeros(960, np.int16)]

    await handler.receive((16000, np.full(320, 5, np.int16)))
    await handler.receive((16000, np.full(320, 6, np.int16)))

    assert handler.speakers._ring.total == 640
    assert handler.connection.input_audio_buffer.append.await_count == 1


def _reply_playing(*, queued_ms: float, still_to_play_s: float) -> AzureHandler:
    handler = AzureHandler(deps())
    handler.connection = FakeConnection()
    handler._reply_item = ("reply-item-9", 0)
    handler._reply_item_ms = queued_ms
    handler._reply_audio_ends_at = time.monotonic() + still_to_play_s
    return handler


@pytest.mark.asyncio
async def test_an_interruption_cuts_the_reply_down_to_what_was_heard() -> None:
    """Three seconds written, one second heard: the model keeps only that second of its reply."""
    handler = _reply_playing(queued_ms=3000, still_to_play_s=2.0)

    await handler._interrupt_playback()

    kwargs = handler.connection.conversation.item.truncate.await_args.kwargs
    assert (kwargs["item_id"], kwargs["content_index"]) == ("reply-item-9", 0)
    # 1 s heard, plus however long the test itself took to get here (a loaded machine can take a while).
    assert 990 <= kwargs["audio_end_ms"] <= 1500


@pytest.mark.asyncio
@pytest.mark.parametrize("finishing_speech", [False, True])
async def test_a_reply_fully_heard_or_finishing_before_sleep_is_not_cut(finishing_speech: bool) -> None:
    """Speaking up after the robot finished is a new turn; its last words before sleep are never cut."""
    handler = _reply_playing(queued_ms=3000, still_to_play_s=-1.0 if not finishing_speech else 2.0)
    handler._finishing_speech = finishing_speech

    await handler._interrupt_playback()

    handler.connection.conversation.item.truncate.assert_not_awaited()


@pytest.mark.asyncio
async def test_reply_audio_is_converted_per_reply() -> None:
    """A cut reply leaves nothing in the converter for the next one."""
    handler = AzureHandler(deps())
    pcm = tone(480, 24000).reshape(1, -1)
    handler._audio_response_id = "reply-1"
    await handler._queue_reply_audio(pcm)
    first = handler._reply_resampler
    handler._audio_response_id = "reply-2"
    await handler._queue_reply_audio(pcm)

    assert handler._reply_resampler is not first and handler._reply_resampler_id == "reply-2"
