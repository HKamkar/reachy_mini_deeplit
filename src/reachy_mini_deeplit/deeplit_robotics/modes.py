"""Deeplit Robotics' connection modes, beside Pollen's two (deployed, local): one entry each in ``MODES``.

An entry names the mode's handler, its voices and languages, the voice standing in for each other backend's, when the
model may move the robot, and the settings it needs. Pollen's config asks this table about every mode it does not know.
"""

import os
from typing import TYPE_CHECKING
from pathlib import Path
from importlib import import_module
from dataclasses import dataclass
from collections.abc import Mapping, Callable

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini_deeplit.config import HF_SPEECH_LANGUAGES, SpeechLanguage
from reachy_mini_deeplit.deeplit_robotics.settings import settings, services_ready


if TYPE_CHECKING:
    from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler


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
    # When the model may move the robot: the prompt's last part, where the model follows it best.
    movement_rule: str = ""


# The voices of Azure OpenAI's tts model, which the Deeplit voice server speaks with.
DEEPLIT_VOICES = ("alloy", "echo", "fable", "nova", "onyx", "shimmer")
# The tts voice that stands in for each Hugging Face voice (and each OpenAI realtime voice a personality may have
# saved from the Azure mode of versions up to 1.6), keeping its gender:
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

# DeepSeek behind Deeplit voice plays emotions and moves the robot unasked, where Pollen's model only talks; with
# the gestures the robot already makes while it speaks, that was too much (owner, 2026-12-07). Measured on
# DeepSeek-V4-Pro, 48 chat replies: 20 moved the robot without this rule, 8 with it at the end of the prompt (11 of
# 24 at the start); all 24 asked-for moves still happened.
MOVE_ONLY_WHEN_ASKED = (
    "Never call dance, play_emotion, move_head or sweep_look on your own initiative, not even to show how you feel, "
    "to celebrate or to comfort someone: your body already moves as you speak, and words are enough. Call them only "
    "when the user asks you in words to dance, to show an emotion, or to look or turn somewhere."
)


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
