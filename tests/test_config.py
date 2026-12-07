"""Tests for configuration helpers."""

import sys
import subprocess

import pytest

from reachy_mini_deeplit import config


@pytest.mark.parametrize(
    "raw_value, expected",
    [
        ("45", 45.0),
        ("", config.DEFAULT_APP_TIMEOUT_MINUTES),  # unset/blank falls back to the default
        ("soon", config.DEFAULT_APP_TIMEOUT_MINUTES),  # unparseable falls back to the default
        ("0", None),  # non-positive disables the watchdog
        ("-1", None),
    ],
)
def test_resolve_app_timeout_minutes(monkeypatch, raw_value, expected) -> None:
    """The env timeout parses to minutes, falls back to the default, or disables on non-positive."""
    monkeypatch.setenv(config.APP_TIMEOUT_MINUTES_ENV, raw_value)

    assert config.resolve_app_timeout_minutes() == expected


@pytest.mark.parametrize(
    "raw_language, expected_language",
    [(None, "auto"), ("", "auto"), (" \t ", "auto"), ("auto", "auto"), ("en", "en"), (" zh ", "zh")],
)
def test_transcription_language_at_startup_and_reload(
    monkeypatch: pytest.MonkeyPatch, raw_language: str | None, expected_language: str
) -> None:
    """Startup and environment reloads default to auto while preserving explicit languages."""
    if raw_language is None:
        monkeypatch.delenv(config.REALTIME_TRANSCRIPTION_LANGUAGE_ENV, raising=False)
    else:
        monkeypatch.setenv(config.REALTIME_TRANSCRIPTION_LANGUAGE_ENV, raw_language)
    monkeypatch.setenv("PYTHONPATH", str(config.PROJECT_ROOT / "src"))

    subprocess.run(
        [
            sys.executable,
            "-c",
            "from reachy_mini_deeplit.config import config; "
            f"assert config.REALTIME_TRANSCRIPTION_LANGUAGE == {expected_language!r}",
        ],
        check=True,
    )

    monkeypatch.setattr(config.config, "REALTIME_TRANSCRIPTION_LANGUAGE", "stale")
    config.refresh_runtime_config_from_env()

    assert config.config.REALTIME_TRANSCRIPTION_LANGUAGE == expected_language


@pytest.mark.parametrize("name", ["LOCAL_VAD_ENABLED", "LOCAL_BARGE_IN_ENABLED", "GESTURES_ENABLED"])
@pytest.mark.parametrize("raw_value, expected", [(None, True), ("true", True), ("false", False)])
def test_speech_and_gesture_flags_default_on_and_follow_environment(
    monkeypatch: pytest.MonkeyPatch, name: str, raw_value: str | None, expected: bool
) -> None:
    """Local detection, barge-in and gestures are on by default and follow an explicit environment value."""
    if raw_value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, raw_value)
    monkeypatch.setattr(config.config, name, not expected)
    config.refresh_runtime_config_from_env()
    assert getattr(config.config, name) is expected


@pytest.mark.parametrize(
    "raw_value, expected",
    [
        (None, "when_sure"),
        ("every_sentence", "every_sentence"),
        (" When-Unsure ", "when_unsure"),
        ("lots", "when_sure"),
    ],
)
def test_gestures_level_follows_environment(
    monkeypatch: pytest.MonkeyPatch, raw_value: str | None, expected: str
) -> None:
    """GESTURES_LEVEL defaults to the shipped level, is forgiving about spelling and ignores unknown values."""
    if raw_value is None:
        monkeypatch.delenv("GESTURES_LEVEL", raising=False)
    else:
        monkeypatch.setenv("GESTURES_LEVEL", raw_value)
    monkeypatch.setattr(config.config, "GESTURES_LEVEL", "unset")
    config.refresh_runtime_config_from_env()
    assert config.config.GESTURES_LEVEL == expected


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://robot.openai.azure.com",
        "https://robot.openai.azure.com/",
        "https://robot.openai.azure.com/openai/v1/",
    ],
)
def test_parse_azure_openai_endpoint_targets_the_v1_api(endpoint: str) -> None:
    """The resource endpoint maps to the v1 API over HTTPS and WSS, with or without the /openai/v1 suffix."""
    assert config.parse_azure_openai_endpoint(endpoint) == (
        "https://robot.openai.azure.com/openai/v1",
        "wss://robot.openai.azure.com/openai/v1",
    )


def test_parse_azure_openai_endpoint_rejects_plain_http() -> None:
    """The key must never travel over an unencrypted connection."""
    with pytest.raises(ValueError):
        config.parse_azure_openai_endpoint("http://robot.openai.azure.com")


def test_azure_mode_offers_openai_voices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Azure OpenAI realtime only speaks OpenAI's voices; the Hugging Face modes keep the Qwen3-TTS ones."""
    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "azure")
    assert config.get_available_voices() == config.AZURE_AVAILABLE_VOICES
    assert config.get_default_voice() == "cedar"

    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    assert config.get_available_voices() == config.HF_AVAILABLE_VOICES
    assert config.get_default_voice() == config.HF_DEFAULTS.voice


@pytest.mark.parametrize(
    "missing", ["AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_REALTIME_DEPLOYMENT"]
)
def test_azure_connection_needs_endpoint_key_and_deployment(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    """Azure mode is ready only once the endpoint, key and deployment are all set."""
    monkeypatch.setenv("HF_REALTIME_CONNECTION_MODE", "azure")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://robot.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "secret")
    monkeypatch.setenv("AZURE_OPENAI_REALTIME_DEPLOYMENT", "gpt-realtime-2.1")
    # Restored after the test: the reloads below rewrite the shared runtime config.
    for name in ("HF_REALTIME_CONNECTION_MODE", *(n for n in vars(config.Config) if n.startswith("AZURE_"))):
        monkeypatch.setattr(config.config, name, getattr(config.config, name))
    config.refresh_runtime_config_from_env()

    selection = config.get_hf_connection_selection()
    assert (selection.mode, selection.has_target) == ("azure", True)

    monkeypatch.setenv(missing, " ")
    config.refresh_runtime_config_from_env()
    assert config.get_hf_connection_selection().has_target is False


def test_azure_languages_are_valid_two_letter_codes_with_native_names() -> None:
    """Every Azure language can be saved by language.set and shows its own name in the picker."""
    codes = [language.code for language in config.AZURE_SPEECH_LANGUAGES]
    assert len(codes) == len(set(codes))
    assert all(len(code) == 2 and code.isascii() and code.islower() for code in codes)
    assert all(language.native_name and not language.flag for language in config.AZURE_SPEECH_LANGUAGES)
    persian = next(language for language in config.AZURE_SPEECH_LANGUAGES if language.code == "fa")
    assert (persian.name, persian.native_name) == ("Persian", "فارسی")


FEMALE_HF_VOICES = {"Serena", "Vivian", "Ono_Anna", "Sohee"}  # per the Qwen3-TTS model card
FEMALE_AZURE_VOICES = {"marin", "coral", "shimmer", "sage"}  # median pitch 211-255 Hz on Azure


def test_every_hugging_face_voice_has_an_azure_stand_in_of_the_same_gender(monkeypatch: pytest.MonkeyPatch) -> None:
    """A woman's voice stays a woman's voice on Azure, a man's a man's."""
    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "azure")

    for hf_voice in config.HF_AVAILABLE_VOICES:
        stand_in = config.backend_voice(hf_voice)
        assert stand_in in config.AZURE_AVAILABLE_VOICES, hf_voice
        assert (stand_in in FEMALE_AZURE_VOICES) == (hf_voice in FEMALE_HF_VOICES), hf_voice
    assert config.backend_voice("serena") == "marin"  # profile files are not consistent about case
    assert config.backend_voice("coral") == "coral"  # an OpenAI voice picked by the user is kept


def test_hugging_face_modes_keep_their_own_voices(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-ins only apply on Azure."""
    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    assert config.backend_voice("Serena") == "Serena"


FEMALE_TTS_VOICES = {"nova", "shimmer"}


def test_deeplit_voice_speaks_tts_voices_and_keeps_each_personalitys_gender(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deeplit voice offers Azure tts's six voices; every Hugging Face voice maps to one of the same gender."""
    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    assert config.get_available_voices() == config.DEEPLIT_AVAILABLE_VOICES
    assert config.get_default_voice() == "nova"
    for hf_voice in config.HF_AVAILABLE_VOICES:
        stand_in = config.backend_voice(hf_voice)
        assert stand_in in config.DEEPLIT_AVAILABLE_VOICES, hf_voice
        assert (stand_in in FEMALE_TTS_VOICES) == (hf_voice in FEMALE_HF_VOICES), hf_voice
    for azure_voice in config.AZURE_AVAILABLE_VOICES:  # a voice picked on Azure realtime still works
        assert config.backend_voice(azure_voice) in config.DEEPLIT_AVAILABLE_VOICES, azure_voice
    assert config.backend_voice("Onyx") == "Onyx"  # a tts voice picked by the user is kept
    assert "fa" in {language.code for language in config.get_speech_languages()}


@pytest.mark.parametrize(
    ("services_url", "expected"),
    [
        ("https://services.example.net", "wss://services.example.net/v1/realtime"),
        ("https://services.example.net/", "wss://services.example.net/v1/realtime"),
        ("http://127.0.0.1:8080", "ws://127.0.0.1:8080/v1/realtime"),
        ("", None),
        ("services.example.net", None),
    ],
)
def test_deeplit_voice_lives_at_the_services_address(
    monkeypatch: pytest.MonkeyPatch, services_url: str, expected: str | None
) -> None:
    """Deeplit voice is one more path on the Deeplit services address, over a secure websocket for https."""
    monkeypatch.setattr(config.config, "SERVICES_URL", services_url)
    monkeypatch.setattr(config.config, "DEEPLIT_VOICE_WS_URL", None)
    assert config.get_deeplit_voice_ws_url() == expected


def test_deeplit_voice_needs_the_services_settings_unless_a_test_server_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the services address and key there is nothing to connect to, except a test server's own address."""
    monkeypatch.setattr(config.config, "HF_REALTIME_CONNECTION_MODE", "deeplit")
    monkeypatch.setattr(config.config, "SERVICES_URL", "https://services.example.net")
    monkeypatch.setattr(config.config, "SERVICES_API_KEY", "services-secret")
    monkeypatch.setattr(config.config, "DEEPLIT_VOICE_WS_URL", None)
    assert config.get_hf_connection_selection().has_target is True

    monkeypatch.setattr(config.config, "SERVICES_API_KEY", "")
    assert config.get_hf_connection_selection().has_target is False

    monkeypatch.setattr(config.config, "DEEPLIT_VOICE_WS_URL", "ws://127.0.0.1:8790/v1/realtime")
    assert config.get_hf_connection_selection().has_target is True
    assert config.get_deeplit_voice_ws_url() == "ws://127.0.0.1:8790/v1/realtime"
