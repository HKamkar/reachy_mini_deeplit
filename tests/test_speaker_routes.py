"""The Speakers and Settings pages' methods: the speakers switch, Start over, the recent turns, the services."""

from typing import Any
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import reachy_mini_deeplit.speaker_routes as routes_mod
from reachy_mini_deeplit.config import config


@pytest.fixture(autouse=True)
def _keep_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SERVICES_URL", "SERVICES_API_KEY", "SPEAKERS_ENABLED", "MEMORY_ENABLED"):
        monkeypatch.setattr(config, name, getattr(config, name))


class FakeRpc:
    """Collects registered methods."""

    def __init__(self) -> None:
        """Start empty."""
        self.methods: dict[str, Any] = {}

    def register(self, name: str, method: Any) -> None:
        """Keep the method by name."""
        self.methods[name] = method


def _speaker_rpc(tmp_path: Path, handler: Any = None) -> Any:
    rpc = FakeRpc()
    restart = AsyncMock()
    routes_mod.register_speaker_methods(rpc, instance_path=tmp_path, get_handler=lambda: handler, restart=restart)
    return rpc.methods, restart


@pytest.mark.asyncio
async def test_the_speakers_switch_restarts_the_conversation_only_when_it_changes_anything(tmp_path: Path) -> None:
    """On with the services set: the session reopens to wait for voices; on without them: nothing to restart."""
    config.SERVICES_URL, config.SERVICES_API_KEY, config.SPEAKERS_ENABLED = None, None, False
    methods, restart = _speaker_rpc(tmp_path)

    assert await methods["speakers.set_config"]({"enabled": True}) == {
        "enabled": True,
        "services_ready": False,
        "active": False,
    }
    restart.assert_not_awaited()

    config.SERVICES_URL, config.SERVICES_API_KEY = "https://rec.example", "k" * 32
    config.SPEAKERS_ENABLED = False
    result = await methods["speakers.set_config"]({"enabled": True})
    assert result["active"] is True
    restart.assert_awaited_once()
    with pytest.raises(routes_mod.JsonRpcError):
        await methods["speakers.set_config"]({"enabled": "yes"})


def _services_rpc(tmp_path: Path) -> Any:
    import reachy_mini_deeplit.services_routes as services_mod

    rpc = FakeRpc()
    restart = AsyncMock()
    services_mod.register_services_methods(rpc, instance_path=tmp_path, restart=restart)
    return rpc.methods, restart, services_mod


@pytest.mark.asyncio
async def test_one_address_and_key_for_all_services_saved_from_settings(tmp_path: Path) -> None:
    """Saved privately; the key never goes back to the page; the conversation reopens when voices are on."""
    config.SPEAKERS_ENABLED = True
    methods, restart, _ = _services_rpc(tmp_path)

    result = await methods["services.set_config"]({"url": "https://svc.example/", "api_key": "k" * 32})

    assert result == {"url": "https://svc.example", "has_api_key": True, "ready": True}
    restart.assert_awaited_once()
    saved = (tmp_path / "settings.json").read_text()
    assert '"services_api_key"' in saved and (tmp_path / "settings.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"url": "http://plain"}, {"api_key": "short"}])
async def test_bad_services_settings_are_refused(tmp_path: Path, params: dict[str, Any]) -> None:
    """Only https addresses and real keys."""
    methods, _, services_mod = _services_rpc(tmp_path)
    with pytest.raises(services_mod.JsonRpcError):
        await methods["services.set_config"](params)


@pytest.mark.asyncio
async def test_check_needs_the_services_set_up(tmp_path: Path) -> None:
    """Without an address and key Settings says what to do."""
    config.SERVICES_URL, config.SERVICES_API_KEY = None, None
    methods, _, services_mod = _services_rpc(tmp_path)
    with pytest.raises(services_mod.JsonRpcError, match="Set the services"):
        await methods["services.check"]({})


@pytest.mark.asyncio
async def test_start_over_from_the_page_reaches_the_handler(tmp_path: Path) -> None:
    """The page's Start over button forgets the voices in the running conversation."""
    handler = MagicMock()
    methods, _ = _speaker_rpc(tmp_path, handler)
    assert await methods["speakers.reset"]({}) == {"reset": True}
    handler.reset_voices.assert_called_once_with()


@pytest.mark.asyncio
async def test_the_speakers_page_reads_the_recent_turns(tmp_path: Path) -> None:
    """speakers.recent hands over the handler's report, or an empty one with no conversation running."""
    handler = MagicMock()
    handler.voices_report.return_value = {"voices": [{"number": 1, "turns": 3}], "turns": []}
    methods, _ = _speaker_rpc(tmp_path, handler)
    assert await methods["speakers.recent"]({}) == {"voices": [{"number": 1, "turns": 3}], "turns": []}
    methods, _ = _speaker_rpc(tmp_path, None)
    assert await methods["speakers.recent"]({}) == {"voices": [], "turns": []}
