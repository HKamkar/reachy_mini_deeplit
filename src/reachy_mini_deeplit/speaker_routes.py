"""JSON-RPC methods for the Speakers page: the on/off switch, forgetting the voices heard, and the recent turns.

The robot tells the voices in the room apart ("Speaker 1", "Speaker 2") with Deeplit's voice-print service, whose
address and key live in Settings with every other Deeplit service. It knows no names, saves nothing about the
voices, and forgets them on "Start over" or when the app restarts.
"""

import asyncio
import logging
from typing import Any
from pathlib import Path
from collections.abc import Callable, Awaitable

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.config import config, speakers_active, has_services_settings
from reachy_mini_deeplit.settings_store import AppSettings, update_settings, apply_settings_to_runtime


logger = logging.getLogger(__name__)


def register_speaker_methods(
    rpc: JsonRpcServer,
    *,
    instance_path: str | Path | None,
    get_handler: Callable[[], Any],
    restart: Callable[[str], Awaitable[None]],
) -> None:
    """Register speakers.* methods."""

    def _config_json() -> dict[str, object]:
        return {
            "enabled": bool(config.SPEAKERS_ENABLED),
            "services_ready": has_services_settings(),
            "active": speakers_active(),
        }

    async def _get_config(_params: dict[str, Any]) -> dict[str, object]:
        return _config_json()

    async def _set_config(params: dict[str, Any]) -> dict[str, object]:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be a boolean", reason="invalid_params", code=-32602)
        before = speakers_active()
        apply_settings_to_runtime(
            await asyncio.to_thread(update_settings, instance_path, AppSettings(speakers_enabled=enabled))
        )
        if before != speakers_active():
            # The session's turn handling depends on it (on Azure the reply waits for the voice).
            await restart("speaker_settings_changed")
        return _config_json()

    async def _reset(_params: dict[str, Any]) -> dict[str, object]:
        reset = getattr(get_handler(), "reset_voices", None)
        if callable(reset):
            reset()
        return {"reset": True}

    async def _recent(_params: dict[str, Any]) -> dict[str, object]:
        report = getattr(get_handler(), "voices_report", None)
        return report() if callable(report) else {"voices": [], "turns": []}

    rpc.register("speakers.config", _get_config)
    rpc.register("speakers.set_config", _set_config)
    rpc.register("speakers.reset", _reset)
    rpc.register("speakers.recent", _recent)
