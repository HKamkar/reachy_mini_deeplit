"""Deeplit Robotics' own settings: the Azure OpenAI deployment, Deeplit's services, the Speakers and Vision switches.

Each starts from its environment variable (the instance .env included); what the page saves wins. Pollen's settings
store rewrites settings.json from the fields it knows, so these are kept beside it in deeplit_robotics.json, readable
by its owner only: it holds keys. Versions up to 1.2 kept them in settings.json; the first load moves them.
"""

import os
import json
import logging
import threading
from pathlib import Path
from dataclasses import field, asdict, fields, dataclass


logger = logging.getLogger(__name__)

DEEPLIT_ROBOTICS_SETTINGS_FILENAME = "deeplit_robotics.json"
SETTINGS_VERSION = 1
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

_STORE_LOCK = threading.Lock()


@dataclass
class DeeplitRoboticsSettings:
    """The settings in use: the environment's, with those saved from the page over them."""

    azure_endpoint: str | None = field(default=None, metadata={"env": "AZURE_OPENAI_ENDPOINT"})
    azure_deployment: str | None = field(default=None, metadata={"env": "AZURE_OPENAI_REALTIME_DEPLOYMENT"})
    azure_api_key: str | None = field(default=None, metadata={"env": "AZURE_OPENAI_API_KEY"})
    # One address and one key for all of Deeplit's services, each at its own path (/v1/voiceprint, /v1/realtime).
    services_url: str | None = field(default=None, metadata={"env": "DEEPLIT_SERVICES_URL"})
    services_api_key: str | None = field(default=None, metadata={"env": "DEEPLIT_SERVICES_API_KEY"})
    speakers_enabled: bool = field(default=True, metadata={"env": "DEEPLIT_SPEAKERS_ENABLED"})
    # Deeplit Robotics vision on the robot's board (Vision page); off until switched on.
    live_vision: bool = field(default=False, metadata={"env": "DEEPLIT_LIVE_VISION"})
    # The robot glances at a person who comes in (Vision page), when its personality sees.
    vision_glances: bool = field(default=True, metadata={"env": "DEEPLIT_VISION_GLANCES"})


_DEFAULTS: dict[str, str | bool | None] = asdict(DeeplitRoboticsSettings())
settings = DeeplitRoboticsSettings()


def _value(name: str, value: object) -> str | bool | None:
    """Return a usable value for setting ``name``: a non-empty string, or a boolean for a switch; else None."""
    if isinstance(_DEFAULTS[name], bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in _TRUE | _FALSE:
            return value.strip().lower() in _TRUE
    elif isinstance(value, str):
        return value.strip() or None
    if value is not None and value != "":
        logger.warning("Ignoring unusable value %r for Deeplit Robotics setting %s", value, name)
    return None


def _from_environment() -> dict[str, str | bool | None]:
    values: dict[str, str | bool | None] = {}
    for setting in fields(DeeplitRoboticsSettings):
        value = _value(setting.name, os.getenv(setting.metadata["env"]))
        values[setting.name] = _DEFAULTS[setting.name] if value is None else value
    return values


def _settings_path(instance_path: str | Path | None) -> Path | None:
    return None if instance_path is None else Path(instance_path) / DEEPLIT_ROBOTICS_SETTINGS_FILENAME


def _read(path: Path) -> dict[str, object]:
    """Return a settings file's JSON object, or {} when it is missing or unusable."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable settings file %s: %s", path, exc)
        return {}
    if not isinstance(payload, dict):
        logger.warning("Ignoring malformed settings file %s", path)
        return {}
    return payload


def _known(payload: dict[str, object]) -> dict[str, str | bool]:
    """Return this extension's usable settings in a settings file's JSON object."""
    return {name: value for name in _DEFAULTS if (value := _value(name, payload.get(name))) is not None}


def _write(path: Path, stored: dict[str, str | bool]) -> None:
    """Replace the file atomically, readable by its owner only from the moment it exists."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(f"{json.dumps({'version': SETTINGS_VERSION, **stored}, indent=2, sort_keys=True)}\n")
    temporary.replace(path)


def _move_out_of_pollens_settings(instance_path: str | Path, path: Path) -> None:
    """Move these settings from settings.json, where versions up to 1.2 kept them, into their own file."""
    # Here, not at the top: Pollen's config imports this module while it loads, and its settings store imports config.
    from reachy_mini_deeplit.settings_store import SETTINGS_FILENAME, AppSettings, update_settings

    pollens_path = Path(instance_path) / SETTINGS_FILENAME
    moved = _known(_read(pollens_path))
    if not moved:
        return
    with _STORE_LOCK:
        _write(path, {**_known(_read(path)), **moved})
    # Pollen's store writes only the fields it knows: one rewrite of settings.json leaves the moved ones out.
    update_settings(instance_path, AppSettings())
    logger.info("Moved %s from %s to %s", ", ".join(sorted(moved)), pollens_path, path)


def load_settings(instance_path: str | Path | None) -> None:
    """Use the environment's settings with the saved ones over them, after moving those out of settings.json."""
    path = _settings_path(instance_path)
    stored: dict[str, str | bool] = {}
    if instance_path is not None and path is not None:
        _move_out_of_pollens_settings(instance_path, path)
        with _STORE_LOCK:
            stored = _known(_read(path))
    for name, value in {**_from_environment(), **stored}.items():
        setattr(settings, name, value)


def save_settings(instance_path: str | Path | None, **changes: str | bool | None) -> None:
    """Save settings changed on the page and use them from now on; a None leaves that setting as it is."""
    unknown = set(changes) - set(_DEFAULTS)
    if unknown:
        raise TypeError(f"Unknown Deeplit Robotics settings: {', '.join(sorted(unknown))}")
    updates = _known(dict(changes))
    path = _settings_path(instance_path)
    if path is not None:
        with _STORE_LOCK:
            _write(path, {**_known(_read(path)), **updates})
        logger.info("Persisted %s to %s", ", ".join(sorted(updates)), path)
    for name, value in updates.items():
        setattr(settings, name, value)


def services_ready() -> bool:
    """Return whether Deeplit's services have an address and a key."""
    return bool(settings.services_url and settings.services_api_key)


def speakers_active() -> bool:
    """Return whether the robot tells voices apart: switched on, with the services set up."""
    return settings.speakers_enabled and services_ready()


load_settings(None)
