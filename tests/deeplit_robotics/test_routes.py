"""Deeplit Robotics' JSON-RPC methods in the console, and its wrappers around Pollen's."""

from types import SimpleNamespace
from typing import Any
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import add_memory_fact, list_memory_facts
from reachy_mini_deeplit.console import LocalStream
from reachy_mini_deeplit.personality import save_user_personality
from reachy_mini_deeplit.rfid_routes import RfidController
from reachy_mini_deeplit.settings_store import read_settings
from reachy_mini_deeplit.deeplit_robotics import routes
from reachy_mini_deeplit.deeplit_robotics.memory import memory_dir
from reachy_mini_deeplit.deeplit_robotics.settings import DEEPLIT_ROBOTICS_SETTINGS_FILENAME, settings
from reachy_mini_deeplit.deeplit_robotics.conversation_store import append_turn, count_turns


@pytest.fixture(autouse=True)
def _console(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(LocalStream, "get_current_voice", lambda self: "Dylan")
    monkeypatch.setattr(RfidController, "start", lambda self: None)
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    monkeypatch.setattr(config, "INSTANCE_PATH", tmp_path)
    monkeypatch.delenv("HF_REALTIME_CONNECTION_MODE", raising=False)
    monkeypatch.delenv("DEEPLIT_VOICE_WS_URL", raising=False)
    settings.services_url = settings.services_api_key = None


def _settings_page(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    robot = SimpleNamespace(media=SimpleNamespace(audio=None, backend=None))
    stream = LocalStream(MagicMock(), robot, settings_app=app, instance_path=str(tmp_path))
    stream._init_settings_ui_if_needed()
    return app


def _rpc_call(app: FastAPI, method: str, params: Any = None) -> dict[str, Any]:
    with TestClient(app).websocket_connect("/rpc") as ws:
        ws.send_json({"jsonrpc": "2.0", "id": "1", "method": method, "params": params or {}})
        response: dict[str, Any] = ws.receive_json()
        return response


def test_status_tells_the_version(tmp_path: Path) -> None:
    """The page reads app_version from conversation.status, added to Pollen's by a wrapper; nothing of Azure's."""
    status = _rpc_call(_settings_page(tmp_path), "conversation.status")["result"]

    assert status["app_version"] == routes.APP_VERSION
    assert status["backend"] == "huggingface"  # Pollen's
    assert not [key for key in status if "azure" in key]


def test_backend_config_refuses_the_removed_azure_mode(tmp_path: Path) -> None:
    """Azure OpenAI realtime was removed in 1.7: choosing it is refused and nothing is saved."""
    response = _rpc_call(_settings_page(tmp_path), "backend.config", {"hf_mode": "azure"})

    assert "error" in response
    assert read_settings(tmp_path).hf_connection_mode is None
    assert not (tmp_path / DEEPLIT_ROBOTICS_SETTINGS_FILENAME).exists()


def test_backend_config_saves_deeplit_voice_only_with_the_services_set_up(tmp_path: Path) -> None:
    """Deeplit voice needs the Deeplit services address and key; once they are there the choice is saved."""
    app = _settings_page(tmp_path)

    refused = _rpc_call(app, "backend.config", {"hf_mode": "deeplit"})
    assert refused["error"]["data"]["reason"] == "missing_services_config"

    settings.services_url, settings.services_api_key = "https://services.example.net", "services-secret"
    data = _rpc_call(app, "backend.config", {"hf_mode": "deeplit"})["result"]

    assert (data["ok"], data["hf_connection_mode"], data["has_hf_connection"]) == (True, "deeplit", True)
    assert read_settings(tmp_path).hf_connection_mode == "deeplit"


def test_backend_config_leaves_pollens_modes_to_pollen(tmp_path: Path) -> None:
    """Pollen's handler saves its own modes and refuses unknown ones; the status keeps the extension's fields."""
    app = _settings_page(tmp_path)

    data = _rpc_call(app, "backend.config", {"hf_mode": "local", "hf_host": "192.168.1.42", "hf_port": 8766})["result"]
    refused = _rpc_call(app, "backend.config", {"hf_mode": "openai"})

    assert (data["hf_connection_mode"], data["hf_direct_host"], data["app_version"]) == (
        "local",
        "192.168.1.42",
        routes.APP_VERSION,
    )
    assert refused["error"]["data"]["reason"] == "invalid_hf_mode"


def test_deleting_a_personality_deletes_what_it_remembered_and_said(tmp_path: Path) -> None:
    """A personality created later under the same name starts with nothing of the old one's."""
    save_user_personality("guide", "Be a guide.")
    add_memory_fact(memory_dir(tmp_path, "user_personalities/guide"), "Showed the garden")
    append_turn(tmp_path, "user_personalities/guide", "user", "Show me around", at=1)
    app = _settings_page(tmp_path)

    result = _rpc_call(app, "personalities.delete", {"name": "user_personalities/guide"})["result"]

    assert result["ok"] is True
    assert list_memory_facts(memory_dir(tmp_path, "user_personalities/guide")) == []
    assert count_turns(tmp_path, "user_personalities/guide") == 0


def test_a_personality_that_cannot_be_deleted_keeps_its_memory(tmp_path: Path) -> None:
    """Pollen refuses to delete a built-in personality: its facts stay."""
    add_memory_fact(memory_dir(tmp_path, "queen_antennette"), "Promised a story")

    refused = _rpc_call(_settings_page(tmp_path), "personalities.delete", {"name": "queen_antennette"})

    assert refused["error"]["data"]["reason"] == "not_deletable"
    assert [fact.text for fact in list_memory_facts(memory_dir(tmp_path, "queen_antennette"))] == ["Promised a story"]


@pytest.mark.parametrize(
    "method",
    [
        "memory.overview",
        "memory.move",
        "memory.forget_conversation",
        "services.config",
        "services.set_config",
        "services.check",
        "speakers.config",
        "speakers.set_config",
        "speakers.reset",
        "speakers.recent",
        "startup.config",
        "startup.set_enabled",
    ],
)
def test_the_page_finds_the_extensions_methods(tmp_path: Path, method: str) -> None:
    """Every method static/deeplit_robotics/ calls is registered in the console."""
    stream = LocalStream(MagicMock(), SimpleNamespace(media=SimpleNamespace(audio=None, backend=None)))
    rpc = JsonRpcServer()

    routes.register_deeplit_robotics_methods(stream, rpc)

    assert method in rpc._methods
