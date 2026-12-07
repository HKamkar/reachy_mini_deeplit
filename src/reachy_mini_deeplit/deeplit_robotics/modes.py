"""Deeplit Robotics' connection modes, beside Pollen's two (deployed, local): one entry each in ``MODES``.

An entry names the mode's handler, its voices and languages, the voice standing in for each other backend's, how a
session is framed, and the settings it needs. Pollen's config asks this table about every mode it does not know.
"""

import os
from typing import TYPE_CHECKING
from pathlib import Path
from importlib import import_module
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from collections.abc import Mapping, Callable

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini_deeplit.config import HF_SPEECH_LANGUAGES, SpeechLanguage
from reachy_mini_deeplit.deeplit_robotics.settings import settings, save_settings, services_ready


if TYPE_CHECKING:
    from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler


AZURE_MODE = "azure"
DEEPLIT_VOICE_MODE = "deeplit"
# The handler of Pollen's own modes: Pollen's, extended.
POLLEN_MODES_HANDLER = "handlers:DeeplitRoboticsHandler"

# Deeplit voice: Deeplit's own speech-to-speech server (services/deeplit_voice), at this path of the services address.
DEEPLIT_VOICE_PATH = "/v1/realtime"
# Another server's address instead, for a test server.
DEEPLIT_VOICE_WS_URL_ENV = "DEEPLIT_VOICE_WS_URL"


@dataclass(frozen=True)
class Mode:
    """One connection mode: what the conversation connects to, and what the app offers on it."""

    # "module:Class" in this package, imported when a session starts: Pollen's config imports this table.
    handler: str
    voices: tuple[str, ...]
    default_voice: str
    # Another backend's voice -> this mode's, keeping a personality's gender and character.
    stand_ins: Mapping[str, str]
    languages: tuple[SpeechLanguage, ...]
    # Whether its settings are complete, so a session can open.
    is_ready: Callable[[], bool]
    # Checks and saves the page's fields for this mode (backend.config); raises JsonRpcError.
    save: Callable[[Mapping[str, object], str | Path | None], None]
    # Put before the personality, which then comes under "# Character", its language rule under "# Language".
    character_frame: str = ""
    # When the model may move the robot: the prompt's last part, where the model follows it best.
    movement_rule: str = ""


# Languages offered with Azure OpenAI realtime. OpenAI publishes no fixed list (its transcription
# rejects codes it cannot handle), so these are widely spoken ones its models hear and speak well,
# without flags: a flag names a country, not a language. Any other ISO 639-1 code works from the .env.
AZURE_SPEECH_LANGUAGES: tuple[SpeechLanguage, ...] = (
    SpeechLanguage("ar", "Arabic", "العربية", ""),
    SpeechLanguage("zh", "Chinese", "中文", ""),
    SpeechLanguage("cs", "Czech", "Čeština", ""),
    SpeechLanguage("da", "Danish", "Dansk", ""),
    SpeechLanguage("nl", "Dutch", "Nederlands", ""),
    SpeechLanguage("en", "English", "English", ""),
    SpeechLanguage("fi", "Finnish", "Suomi", ""),
    SpeechLanguage("fr", "French", "Français", ""),
    SpeechLanguage("de", "German", "Deutsch", ""),
    SpeechLanguage("el", "Greek", "Ελληνικά", ""),
    SpeechLanguage("he", "Hebrew", "עברית", ""),
    SpeechLanguage("hi", "Hindi", "हिन्दी", ""),
    SpeechLanguage("hu", "Hungarian", "Magyar", ""),
    SpeechLanguage("id", "Indonesian", "Bahasa Indonesia", ""),
    SpeechLanguage("it", "Italian", "Italiano", ""),
    SpeechLanguage("ja", "Japanese", "日本語", ""),
    SpeechLanguage("ko", "Korean", "한국어", ""),
    SpeechLanguage("no", "Norwegian", "Norsk", ""),
    SpeechLanguage("fa", "Persian", "فارسی", ""),
    SpeechLanguage("pl", "Polish", "Polski", ""),
    SpeechLanguage("pt", "Portuguese", "Português", ""),
    SpeechLanguage("ro", "Romanian", "Română", ""),
    SpeechLanguage("ru", "Russian", "Русский", ""),
    SpeechLanguage("es", "Spanish", "Español", ""),
    SpeechLanguage("sv", "Swedish", "Svenska", ""),
    SpeechLanguage("th", "Thai", "ไทย", ""),
    SpeechLanguage("tr", "Turkish", "Türkçe", ""),
    SpeechLanguage("uk", "Ukrainian", "Українська", ""),
    SpeechLanguage("ur", "Urdu", "اردو", ""),
    SpeechLanguage("vi", "Vietnamese", "Tiếng Việt", ""),
)

# The OpenAI Realtime voices, the only ones Azure OpenAI realtime offers.
AZURE_VOICES = ("alloy", "ash", "ballad", "cedar", "coral", "echo", "marin", "sage", "shimmer", "verse")
# The OpenAI voice that stands in for each Hugging Face voice on Azure, so a personality keeps its
# gender and character. Genders and characters from the Qwen3-TTS model card; OpenAI voices placed
# by their median pitch measured on gpt-realtime-2.1-mini: female shimmer 255 Hz, coral 250, sage 229,
# marin 211; male echo 123, ash 137, cedar 157. alloy, ballad and verse (167-198 Hz) are left to
# explicit choice, as their pitch does not settle it.
AZURE_VOICE_FOR_HF_VOICE: dict[str, str] = {
    "Serena": "marin",  # warm, gentle young female
    "Vivian": "coral",  # bright, slightly edgy young female
    "Ono_Anna": "shimmer",  # playful, light female
    "Sohee": "sage",  # warm female, rich emotion
    "Aiden": "cedar",  # sunny American male
    "Ryan": "ash",  # dynamic male
    "Dylan": "ash",  # youthful male
    "Eric": "echo",  # lively, slightly husky male
    "Uncle_Fu": "echo",  # seasoned male, low and mellow
}

# The voices of Azure OpenAI's tts model, which the Deeplit voice server speaks with.
DEEPLIT_VOICES = ("alloy", "echo", "fable", "nova", "onyx", "shimmer")
# The tts voice that stands in for each Hugging Face voice (and each Azure realtime voice), keeping its gender:
# female nova (bright) and shimmer (soft), male echo (warm), onyx (deep) and fable (light), alloy neutral.
DEEPLIT_VOICE_FOR_VOICE: dict[str, str] = {
    "Serena": "shimmer",  # warm, gentle young female
    "Vivian": "nova",  # bright, slightly edgy young female
    "Ono_Anna": "nova",  # playful, light female
    "Sohee": "shimmer",  # warm female, rich emotion
    "Aiden": "echo",  # sunny American male
    "Ryan": "onyx",  # dynamic male
    "Dylan": "fable",  # youthful male
    "Eric": "echo",  # lively, slightly husky male
    "Uncle_Fu": "onyx",  # seasoned male, low and mellow
    "marin": "shimmer",
    "coral": "nova",
    "sage": "shimmer",
    "cedar": "echo",
    "ash": "onyx",
    "ballad": "fable",
    "verse": "alloy",
}

# gpt-realtime plays Pollen's short personality prompts too literally: replies 2-4 times longer than Pollen's model on
# Hugging Face gives, and every habit of the character in every reply (the butler's apology, the Queen's "Your
# Majesty"). Tested on five personalities: this frame brings both close to Pollen's model.
AZURE_CHARACTER_FRAME = """# Role
You are a small home robot playing the character below, out loud, in a live spoken conversation. Stay in the \
character in every reply and in every language: its attitude, its words, its humour. Answer the way the \
character would, not the way a helpful assistant would.

# How to speak
- Brief: one sentence, about 20 words at most, unless the user asks for more. Spoken words only: no lists, no steps.
- The character's habits (a title, an apology, a nickname, a catchphrase) are seasoning: use one now and then, \
never in every reply, and never the same words twice in a row.
- If the character reminds or corrects the user about something (how to address it, a rule), do it at most \
once in a conversation, then let it go.
- Vary your words, jokes and facts from one reply to the next."""


# DeepSeek behind Deeplit voice plays emotions and moves the robot unasked, where Pollen's model only talks; with
# the gestures the robot already makes while it speaks, that was too much (owner, 2026-12-07). Measured on
# DeepSeek-V4-Pro, 48 chat replies: 20 moved the robot without this rule, 8 with it at the end of the prompt (11 of
# 24 at the start); all 24 asked-for moves still happened.
MOVE_ONLY_WHEN_ASKED = (
    "Never call dance, play_emotion, move_head or sweep_look on your own initiative, not even to show how you feel, "
    "to celebrate or to comfort someone: your body already moves as you speak, and words are enough. Call them only "
    "when the user asks you in words to dance, to show an emotion, or to look or turn somewhere."
)


def parse_azure_openai_endpoint(endpoint: str) -> tuple[str, str]:
    """Return the HTTPS and WSS base URLs of an Azure OpenAI resource's v1 API."""
    parsed = urlsplit(endpoint.strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"Expected AZURE_OPENAI_ENDPOINT to be an https:// URL, got: {endpoint}")
    # Accept the resource endpoint as the portal shows it, with or without the /openai/v1 suffix.
    path = parsed.path.rstrip("/").removesuffix("/openai/v1") + "/openai/v1"
    return urlunsplit(("https", parsed.netloc, path, "", "")), urlunsplit(("wss", parsed.netloc, path, "", ""))


def _azure_is_ready() -> bool:
    return bool(settings.azure_endpoint and settings.azure_api_key and settings.azure_deployment)


def _save_azure(params: Mapping[str, object], instance_path: str | Path | None) -> None:
    # Empty fields keep what is saved (or set in the .env), so the key is typed once and never sent back.
    endpoint, deployment, api_key = (
        str(params.get(name) or "").strip() or None for name in ("azure_endpoint", "azure_deployment", "azure_api_key")
    )
    if endpoint is not None:
        try:
            parse_azure_openai_endpoint(endpoint)
        except ValueError as exc:
            raise JsonRpcError(
                "Azure OpenAI endpoint must start with https://", reason="invalid_azure_endpoint", code=-32602
            ) from exc
    missing = [
        label
        for label, value in (
            ("endpoint", endpoint or settings.azure_endpoint),
            ("deployment", deployment or settings.azure_deployment),
            ("API key", api_key or settings.azure_api_key),
        )
        if not value
    ]
    if missing:
        raise JsonRpcError(f"Azure OpenAI {', '.join(missing)} required", reason="missing_azure_config", code=-32602)
    save_settings(instance_path, azure_endpoint=endpoint, azure_deployment=deployment, azure_api_key=api_key)


def deeplit_voice_ws_url() -> str | None:
    """Return the Deeplit voice server's websocket address, or None without the services' address and key."""
    override = os.getenv(DEEPLIT_VOICE_WS_URL_ENV, "").strip()
    if override:
        return override
    if not services_ready():
        return None
    scheme, separator, rest = (settings.services_url or "").rstrip("/").partition("://")
    if not separator or not rest:
        return None
    websocket_scheme = {"https": "wss", "http": "ws"}.get(scheme.lower(), scheme.lower())
    return f"{websocket_scheme}://{rest}{DEEPLIT_VOICE_PATH}"


def _check_deeplit_voice(_params: Mapping[str, object], _instance_path: str | Path | None) -> None:
    # Its address and key are the Deeplit services', saved in their own section.
    if deeplit_voice_ws_url() is None:
        raise JsonRpcError(
            "Deeplit Robotics voice needs the Deeplit Robotics services address and API key",
            reason="missing_services_config",
            code=-32602,
        )


MODES: dict[str, Mode] = {
    # Azure OpenAI realtime: a speech-to-speech model on the user's own Azure deployment.
    AZURE_MODE: Mode(
        handler="azure:AzureHandler",
        voices=AZURE_VOICES,
        default_voice="cedar",
        stand_ins=AZURE_VOICE_FOR_HF_VOICE,
        languages=AZURE_SPEECH_LANGUAGES,
        is_ready=_azure_is_ready,
        save=_save_azure,
        character_frame=AZURE_CHARACTER_FRAME,
    ),
    DEEPLIT_VOICE_MODE: Mode(
        handler="handlers:DeeplitRoboticsVoiceHandler",
        voices=DEEPLIT_VOICES,
        default_voice="nova",
        stand_ins=DEEPLIT_VOICE_FOR_VOICE,
        # Pollen's languages: the owner's choice, as Farsi needed too many fixes to the server.
        languages=HF_SPEECH_LANGUAGES,
        is_ready=lambda: deeplit_voice_ws_url() is not None,
        save=_check_deeplit_voice,
        movement_rule=MOVE_ONLY_WHEN_ASKED,
    ),
}


def current_mode() -> Mode | None:
    """Return the selected connection mode when it is one of Deeplit Robotics'."""
    # Here, not at the top: Pollen's config imports this module while it loads.
    from reachy_mini_deeplit.config import config

    return MODES.get(config.HF_REALTIME_CONNECTION_MODE)


def handler_class() -> type["DeeplitRoboticsHandler"]:
    """Return the realtime handler class for the selected connection mode."""
    mode = current_mode()
    module_name, _, class_name = (mode.handler if mode else POLLEN_MODES_HANDLER).partition(":")
    handler: type[DeeplitRoboticsHandler] = getattr(import_module(f".{module_name}", __package__), class_name)
    return handler


def speech_languages() -> tuple[SpeechLanguage, ...]:
    """Return the conversation languages the selected connection mode offers."""
    mode = current_mode()
    return mode.languages if mode else HF_SPEECH_LANGUAGES


def backend_voice(voice: str) -> str:
    """Return the voice to use in the selected connection mode: another backend's voice gets its stand-in."""
    mode = current_mode()
    if mode is None:
        return voice
    by_lowercase = {name.lower(): stand_in for name, stand_in in mode.stand_ins.items()}
    return by_lowercase.get(voice.strip().lower(), voice)
