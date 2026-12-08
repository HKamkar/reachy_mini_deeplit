"""Deeplit Robotics' connection modes: one table entry each, read by Pollen's config through its hooks."""

import os
import sys
import subprocess
from typing import Any
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit import config as config_mod
from reachy_mini_deeplit.config import HF_AVAILABLE_VOICES, HF_SPEECH_LANGUAGES, config
from reachy_mini_deeplit.language_routes import register_language_methods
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


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("deployed", DeeplitRoboticsHandler),
        ("local", DeeplitRoboticsHandler),
        ("deeplit", DeeplitRoboticsVoiceHandler),
    ],
)
def test_each_connection_mode_gets_its_handler(monkeypatch: pytest.MonkeyPatch, mode: str, expected: type) -> None:
    """main.py builds whatever handler_class returns for the selected mode: Pollen's handler, extended."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", mode)

    assert modes.handler_class() is expected
    assert issubclass(expected, HuggingFaceRealtimeHandler)


@pytest.mark.parametrize("mode", ["deeplit", " Deeplit "])
def test_pollens_config_accepts_the_extensions_modes(mode: str) -> None:
    """A mode from the .env or settings.json is kept; anything else falls back as in Pollen's app."""
    assert config_mod.normalize_hf_connection_mode(mode) == mode.strip().lower()
    assert config_mod.normalize_hf_connection_mode("openai") is None


def test_the_removed_azure_mode_falls_back_to_pollens_default() -> None:
    """A robot saved on Azure OpenAI realtime (versions up to 1.6) starts on Pollen's servers instead."""
    assert config_mod.normalize_hf_connection_mode("azure") is None


def _rpc_call(client: TestClient, method: str) -> dict[str, Any]:
    with client.websocket_connect("/rpc") as websocket:
        websocket.send_json({"jsonrpc": "2.0", "id": "1", "method": method, "params": {}})
        response: dict[str, Any] = websocket.receive_json()
        return response


@pytest.mark.parametrize(
    ("mode", "offers_farsi", "count"), [("deployed", False, 10), ("local", False, 10), ("deeplit", False, 10)]
)
def test_language_choices_follow_the_backend(
    monkeypatch: pytest.MonkeyPatch, mode: str, offers_farsi: bool, count: int
) -> None:
    """Pollen's servers and Deeplit voice offer the ten languages they speak."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", mode)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "auto")
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    app = FastAPI()
    rpc = JsonRpcServer()
    register_language_methods(rpc, set_language=lambda _language, _scope: "Saved.")
    rpc.mount(app)

    choices = _rpc_call(TestClient(app), "language.get")["result"]["choices"]

    codes = [choice["code"] for choice in choices]
    assert len(codes) == count == len(set(codes))
    assert ("fa" in codes) is offers_farsi
    assert ("nl" in codes) is offers_farsi


def test_hugging_face_modes_keep_their_own_voices(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-ins only apply on the extension's modes."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    assert modes.backend_voice("Serena") == "Serena"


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


@pytest.mark.parametrize(
    ("services_url", "expected"),
    [
        ("https://services.example.net", "wss://services.example.net/v1/realtime"),
        ("https://services.example.net/", "wss://services.example.net/v1/realtime"),
        ("http://127.0.0.1:8080", "ws://127.0.0.1:8080/v1/realtime"),
        (None, None),
        ("services.example.net", None),
    ],
)
def test_deeplit_voice_lives_at_the_services_address(services_url: str | None, expected: str | None) -> None:
    """Deeplit voice is one more path on the Deeplit services address, over a secure websocket for https."""
    settings.services_url, settings.services_api_key = services_url, "services-secret"
    assert modes.deeplit_voice_ws_url() == expected


def test_deeplit_voice_needs_the_services_settings_unless_a_test_server_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the services address and key there is nothing to connect to, except a test server's own address."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    settings.services_url, settings.services_api_key = "https://services.example.net", "services-secret"
    assert config_mod.get_hf_connection_selection().has_target is True

    settings.services_api_key = None
    assert config_mod.get_hf_connection_selection().has_target is False

    monkeypatch.setenv(modes.DEEPLIT_VOICE_WS_URL_ENV, "ws://127.0.0.1:8790/v1/realtime")
    assert config_mod.get_hf_connection_selection().has_target is True
    assert modes.deeplit_voice_ws_url() == "ws://127.0.0.1:8790/v1/realtime"
