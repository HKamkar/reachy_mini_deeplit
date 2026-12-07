"""Fixtures for Deeplit Robotics' tests: its data and settings stay inside each test."""

from pathlib import Path
from dataclasses import fields

import pytest

from reachy_mini_deeplit.deeplit_robotics.settings import settings


@pytest.fixture(autouse=True)
def _isolated_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep saved conversations and memory of handlers built without an instance path out of the home directory."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))


@pytest.fixture(autouse=True)
def _restored_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test the settings in use before it, whatever it changes."""
    for setting in fields(settings):
        monkeypatch.setattr(settings, setting.name, getattr(settings, setting.name))
