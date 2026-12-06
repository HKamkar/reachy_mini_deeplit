"""The recognition client, the session's microphone ring, and who-spoke in saved turns and settings."""

import io
import wave
from typing import Any
from pathlib import Path

import httpx
import numpy as np
import pytest

from reachy_mini_deeplit import config as config_mod
from reachy_mini_deeplit.config import config, has_recognition_settings
from reachy_mini_deeplit.recognition import MicRing, RecognitionError, RecognitionClient, wav_bytes, client_from_config
from reachy_mini_deeplit.settings_store import AppSettings, read_settings, update_settings, apply_settings_to_runtime


@pytest.fixture(autouse=True)
def _restore_recognition_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RECOGNITION_URL", "RECOGNITION_API_KEY", "RECOGNITION_ENABLED"):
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

    print_ = await _client(handler).voiceprint(b"RIFFaudio")

    assert print_ is not None and print_.tolist() == pytest.approx([0.6, 0.8])
    assert (seen["url"], seen["auth"], seen["body"]) == (
        "https://rec.example/v1/voiceprint",
        f"Bearer {'k' * 32}",
        b"RIFFaudio",
    )


@pytest.mark.asyncio
async def test_too_little_speech_gives_no_print() -> None:
    """The service answers without numbers for a turn under a second of speech."""
    client = _client(lambda _r: httpx.Response(200, json={"embedding": None, "speech_seconds": 0.4}))
    assert await client.voiceprint(b"RIFF") is None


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
def test_recognition_is_on_only_with_url_key_and_switch() -> None:
    """Recognition is on only with url key and switch."""
    config.RECOGNITION_URL, config.RECOGNITION_API_KEY, config.RECOGNITION_ENABLED = "https://r", "k" * 32, True
    assert has_recognition_settings() and client_from_config() is not None
    config.RECOGNITION_ENABLED = False
    assert not has_recognition_settings() and client_from_config() is None
    config.RECOGNITION_ENABLED, config.RECOGNITION_API_KEY = True, ""
    assert not has_recognition_settings()


def test_recognition_settings_are_saved_privately_and_applied(tmp_path: Path) -> None:
    """Recognition settings are saved privately and applied."""
    update_settings(
        tmp_path,
        AppSettings(recognition_url="https://r.example", recognition_api_key="k" * 32, recognition_enabled=False),
    )
    stored = read_settings(tmp_path)
    apply_settings_to_runtime(stored)

    assert (tmp_path / "settings.json").stat().st_mode & 0o777 == 0o600
    assert (config.RECOGNITION_URL, config.RECOGNITION_API_KEY, config.RECOGNITION_ENABLED) == (
        "https://r.example",
        "k" * 32,
        False,
    )


def test_recognition_env_names() -> None:
    """Recognition env names."""
    assert (config_mod.RECOGNITION_URL_ENV, config_mod.RECOGNITION_API_KEY_ENV) == (
        "DEEPLIT_RECOGNITION_URL",
        "DEEPLIT_RECOGNITION_API_KEY",
    )
