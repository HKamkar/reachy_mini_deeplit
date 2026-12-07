"""Deeplit Robotics' settings and where the app keeps its data."""

import os
import json
import stat
from pathlib import Path

import pytest

import reachy_mini_deeplit.config as config_mod
from reachy_mini_deeplit.config import INSTANCE_PATH_ENV, config, resolve_instance_path
from reachy_mini_deeplit.settings_store import AppSettings, read_settings, update_settings, load_settings_into_runtime
from reachy_mini_deeplit.deeplit_robotics.settings import (
    DEEPLIT_ROBOTICS_SETTINGS_FILENAME,
    settings,
    load_settings,
    save_settings,
    services_ready,
    speakers_active,
)


POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX-only")

# settings.json as versions 1.1.1 to 1.2.2 wrote it: Pollen's fields and the extension's, readable by its owner only.
SETTINGS_JSON_1_2 = {
    "azure_api_key": "azure-secret-from-the-page",
    "azure_deployment": "gpt-realtime-2.1",
    "azure_endpoint": "https://robot.openai.azure.com",
    "camera_enabled": True,
    "gestures_enabled": True,
    "gestures_level": "when_sure",
    "hf_connection_mode": "azure",
    "language": "fa",
    "local_barge_in_enabled": True,
    "local_vad_enabled": True,
    "memory_enabled": True,
    "profile_languages": {"queen_antennette": "en"},
    "services_api_key": "s" * 32,
    "services_url": "https://services.example.net",
    "speakers_enabled": False,
    "version": 1,
}
EXTENSION_KEYS = {
    "azure_api_key",
    "azure_deployment",
    "azure_endpoint",
    "services_api_key",
    "services_url",
    "speakers_enabled",
}


@pytest.fixture(autouse=True)
def _keep_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "HF_REALTIME_CONNECTION_MODE",
        "REALTIME_TRANSCRIPTION_LANGUAGE",
        "PROFILE_LANGUAGES",
        "MEMORY_ENABLED",
        "CAMERA_ENABLED",
        "LOCAL_VAD_ENABLED",
        "LOCAL_BARGE_IN_ENABLED",
        "GESTURES_ENABLED",
        "GESTURES_LEVEL",
    ):
        monkeypatch.setattr(config, name, getattr(config, name))
    for name in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_REALTIME_DEPLOYMENT"):
        monkeypatch.setenv(name, "from-the-env")
    for name in ("DEEPLIT_SERVICES_URL", "DEEPLIT_SERVICES_API_KEY", "DEEPLIT_SPEAKERS_ENABLED"):
        monkeypatch.delenv(name, raising=False)


def _write_settings_json_1_2(instance: Path) -> None:
    path = instance / "settings.json"
    path.write_text(f"{json.dumps(SETTINGS_JSON_1_2, indent=2, sort_keys=True)}\n", encoding="utf-8")
    path.chmod(0o600)


def test_the_first_start_moves_the_keys_out_of_settings_json_before_pollen_rewrites_it(tmp_path: Path) -> None:
    """The Azure key and the services settings survive Pollen's store, which keeps only the fields it knows."""
    _write_settings_json_1_2(tmp_path)

    load_settings_into_runtime(tmp_path)
    # Pollen's first write after the start, from any page: settings.json is rebuilt from Pollen's fields.
    update_settings(tmp_path, AppSettings(memory_enabled=False))
    load_settings_into_runtime(tmp_path)

    moved = json.loads((tmp_path / DEEPLIT_ROBOTICS_SETTINGS_FILENAME).read_text())
    assert moved == {"version": 1, **{key: SETTINGS_JSON_1_2[key] for key in EXTENSION_KEYS}}
    pollens = json.loads((tmp_path / "settings.json").read_text())
    kept = {key: value for key, value in SETTINGS_JSON_1_2.items() if key not in EXTENSION_KEYS}
    assert pollens == {**kept, "memory_enabled": False}
    assert (settings.azure_api_key, settings.azure_deployment, settings.services_url) == (
        "azure-secret-from-the-page",
        "gpt-realtime-2.1",
        "https://services.example.net",
    )
    assert settings.speakers_enabled is False
    assert (config.HF_REALTIME_CONNECTION_MODE, config.REALTIME_TRANSCRIPTION_LANGUAGE) == ("azure", "fa")


@POSIX_ONLY
def test_the_moved_keys_are_readable_by_their_owner_only(tmp_path: Path) -> None:
    """The file holding the keys is the app user's from the moment it exists."""
    _write_settings_json_1_2(tmp_path)

    load_settings_into_runtime(tmp_path)

    assert stat.S_IMODE((tmp_path / DEEPLIT_ROBOTICS_SETTINGS_FILENAME).stat().st_mode) == 0o600


def test_settings_json_without_the_extensions_keys_is_left_alone(tmp_path: Path) -> None:
    """Nothing to move: no file of the extension's, and Pollen's untouched."""
    update_settings(tmp_path, AppSettings(language="fr"))
    before = (tmp_path / "settings.json").read_text()

    load_settings_into_runtime(tmp_path)

    assert not (tmp_path / DEEPLIT_ROBOTICS_SETTINGS_FILENAME).exists()
    assert (tmp_path / "settings.json").read_text() == before
    assert settings.azure_endpoint == "from-the-env"


def test_saved_settings_win_over_the_environment_and_come_back_after_a_restart(tmp_path: Path) -> None:
    """The page's choices are kept; an empty field leaves the saved value."""
    save_settings(tmp_path, azure_endpoint="https://robot.openai.azure.com", azure_api_key="azure-secret")
    save_settings(tmp_path, azure_endpoint=None, azure_api_key="", azure_deployment="gpt-realtime-2.1-mini")
    settings.azure_api_key = settings.azure_endpoint = None

    load_settings(tmp_path)

    assert (settings.azure_endpoint, settings.azure_api_key, settings.azure_deployment) == (
        "https://robot.openai.azure.com",
        "azure-secret",
        "gpt-realtime-2.1-mini",
    )
    assert read_settings(tmp_path) == AppSettings()  # nothing of it in Pollen's file


def test_each_setting_starts_from_its_environment_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The .env names stay those of earlier versions."""
    monkeypatch.setenv("DEEPLIT_SERVICES_URL", " https://services.example.net ")
    monkeypatch.setenv("DEEPLIT_SERVICES_API_KEY", "k" * 32)
    monkeypatch.setenv("DEEPLIT_SPEAKERS_ENABLED", "off")

    load_settings(tmp_path)

    assert (settings.azure_endpoint, settings.azure_api_key, settings.azure_deployment) == ("from-the-env",) * 3
    assert (settings.services_url, settings.services_api_key) == ("https://services.example.net", "k" * 32)
    assert settings.speakers_enabled is False


def test_an_unknown_setting_is_refused(tmp_path: Path) -> None:
    """A typo must not be saved silently."""
    with pytest.raises(TypeError):
        save_settings(tmp_path, azure_key="x")


def test_voices_are_told_apart_only_with_the_services_set_up_and_the_switch_on() -> None:
    """One address and key for all Deeplit services; the Speakers switch decides for this one."""
    settings.services_url, settings.services_api_key, settings.speakers_enabled = "https://r", "k" * 32, True
    assert services_ready() and speakers_active()
    settings.speakers_enabled = False
    assert services_ready() and not speakers_active()
    settings.speakers_enabled, settings.services_api_key = True, None
    assert not services_ready() and not speakers_active()


@pytest.fixture
def _config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config_home = tmp_path / "config"
    monkeypatch.setattr(config_mod, "user_config_dir", lambda name: str(config_home / name))
    monkeypatch.delenv(INSTANCE_PATH_ENV, raising=False)
    return config_home


def test_pollens_app_data_beside_this_apps_is_not_imported(tmp_path: Path, _config_home: Path) -> None:
    """Pollen's conversation app keeps its own folder next to this one: a fresh install starts empty."""
    pollens = _config_home / "reachy_mini" / "conversation_app"
    pollens.mkdir(parents=True)
    (pollens / "settings.json").write_text('{"version": 1, "hf_connection_mode": "local"}')
    (pollens / "memory.v1.json").write_text('{"version": 1, "facts": []}')

    resolved = resolve_instance_path(tmp_path / "site-packages")

    assert resolved == _config_home / "reachy_mini" / "deeplit"
    assert not (resolved / "settings.json").exists()
    assert not (resolved / "memory.v1.json").exists()


@POSIX_ONLY
def test_the_data_folder_is_the_app_users_only(tmp_path: Path, _config_home: Path) -> None:
    """Settings hold keys and memory what the household said."""
    resolved = resolve_instance_path(tmp_path / "site-packages")

    assert stat.S_IMODE(resolved.stat().st_mode) == 0o700
