"""Deeplit Robotics' connection modes: one table entry each, read by Pollen's config through its hooks."""

import os
import sys
import subprocess
from pathlib import Path

import pytest

from reachy_mini_deeplit import config as config_mod
from reachy_mini_deeplit.config import HF_AVAILABLE_VOICES, HF_SPEECH_LANGUAGES, config
from reachy_mini_deeplit.deeplit_robotics import modes
from reachy_mini_deeplit.huggingface_realtime import HuggingFaceRealtimeHandler
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler, DeeplitRoboticsVoiceHandler
from reachy_mini_deeplit.deeplit_robotics.settings import settings


FEMALE_HF_VOICES = {"Serena", "Vivian", "Ono_Anna", "Sohee"}  # per the Qwen3-TTS model card
# The OpenAI realtime voices a personality may have saved in the Azure mode of versions up to 1.6.
OLD_AZURE_VOICES = ("marin", "coral", "sage", "cedar", "ash", "ballad", "verse", "alloy", "echo", "shimmer")
FEMALE_TTS_VOICES = {"nova", "shimmer"}


@pytest.fixture(autouse=True)
def _keep_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", config.HF_REALTIME_CONNECTION_MODE)
    monkeypatch.delenv(modes.DEEPLIT_VOICE_WS_URL_ENV, raising=False)


def test_the_modes_table_can_be_imported_before_pollens_config() -> None:
    """Pollen's config reads the table while it loads, and the table imports config: either may come first."""
    result = subprocess.run(
        [sys.executable, "-c", "import reachy_mini_deeplit.deeplit_robotics.modes"],
        capture_output=True,
        text=True,
        env={**os.environ, "REACHY_MINI_SKIP_DOTENV": "1"},
        cwd=Path(__file__).parents[2] / "src",
    )
    assert result.returncode == 0, result.stderr


def test_each_connection_mode_gets_its_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    """main.py builds whatever handler_class returns for the selected mode: Pollen's handler, extended."""
    for mode, expected in (
        ("deployed", DeeplitRoboticsHandler),
        ("local", DeeplitRoboticsHandler),
        ("deeplit", DeeplitRoboticsVoiceHandler),
    ):
        monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", mode)

        assert modes.handler_class() is expected, mode
        assert issubclass(expected, HuggingFaceRealtimeHandler), mode


def test_pollens_config_accepts_the_extensions_modes_and_drops_the_removed_azure_one() -> None:
    """A mode from the .env or settings.json is kept; anything else, Azure realtime included, falls back."""
    for mode in ("deeplit", " Deeplit "):
        assert config_mod.normalize_hf_connection_mode(mode) == mode.strip().lower(), mode
    assert config_mod.normalize_hf_connection_mode("openai") is None
    # A robot saved on Azure OpenAI realtime (versions up to 1.6) starts on Pollen's servers instead.
    assert config_mod.normalize_hf_connection_mode("azure") is None


def test_deeplit_voice_speaks_tts_voices_and_keeps_each_personalitys_gender(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deeplit voice offers Azure tts's six voices; every Hugging Face voice maps to one of the same gender."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    assert config_mod.get_available_voices() == list(modes.DEEPLIT_VOICES)
    assert config_mod.get_default_voice() == "nova"
    for hf_voice in HF_AVAILABLE_VOICES:
        stand_in = modes.backend_voice(hf_voice)
        assert stand_in in modes.DEEPLIT_VOICES, hf_voice
        assert (stand_in in FEMALE_TTS_VOICES) == (hf_voice in FEMALE_HF_VOICES), hf_voice
    for azure_voice in OLD_AZURE_VOICES:  # a voice picked on Azure realtime still works
        assert modes.backend_voice(azure_voice) in modes.DEEPLIT_VOICES, azure_voice
    assert modes.backend_voice("Onyx") == "Onyx"  # a tts voice picked by the user is kept
    assert modes.speech_languages() == HF_SPEECH_LANGUAGES


def test_deeplit_voice_lives_at_the_services_address_and_needs_its_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deeplit voice is one more path on the services address; without address and key only a test server is used."""
    for services_url, expected in (
        ("https://services.example.net", "wss://services.example.net/v1/realtime"),
        ("https://services.example.net/", "wss://services.example.net/v1/realtime"),
        ("http://127.0.0.1:8080", "ws://127.0.0.1:8080/v1/realtime"),
        (None, None),
        ("services.example.net", None),
    ):
        settings.services_url, settings.services_api_key = services_url, "services-secret"
        assert modes.deeplit_voice_ws_url() == expected, services_url

    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    settings.services_url, settings.services_api_key = "https://services.example.net", "services-secret"
    assert config_mod.get_hf_connection_selection().has_target is True

    settings.services_api_key = None
    assert config_mod.get_hf_connection_selection().has_target is False

    monkeypatch.setenv(modes.DEEPLIT_VOICE_WS_URL_ENV, "ws://127.0.0.1:8790/v1/realtime")
    assert config_mod.get_hf_connection_selection().has_target is True
    assert modes.deeplit_voice_ws_url() == "ws://127.0.0.1:8790/v1/realtime"
