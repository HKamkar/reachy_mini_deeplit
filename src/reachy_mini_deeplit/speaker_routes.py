"""JSON-RPC methods for the Speakers page: the voice-print service's settings, and forgetting the voices heard.

The robot tells the voices in the room apart ("Speaker 1", "Speaker 2") from voice prints the service makes;
it knows no names, saves nothing about them, and forgets them on "Start over" or when the app restarts.
"""

import asyncio
import logging
from typing import Any
from pathlib import Path
from collections.abc import Callable, Awaitable

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.config import config, has_recognition_settings
from reachy_mini_deeplit.recognition import RecognitionError, RecognitionClient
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
            "url": (config.RECOGNITION_URL or "").strip() or None,
            "has_api_key": bool((config.RECOGNITION_API_KEY or "").strip()),
            "enabled": bool(config.RECOGNITION_ENABLED),
            "active": has_recognition_settings(),
        }

    async def _get_config(_params: dict[str, Any]) -> dict[str, object]:
        return _config_json()

    async def _set_config(params: dict[str, Any]) -> dict[str, object]:
        url, key, enabled = params.get("url"), params.get("api_key"), params.get("enabled")
        if url is not None:
            url = str(url).strip().rstrip("/")
            if not url.startswith("https://"):
                raise JsonRpcError("The address must start with https://", reason="invalid_params", code=-32602)
        if key is not None and len(str(key).strip()) < 24:
            raise JsonRpcError("That key is too short", reason="invalid_params", code=-32602)
        if enabled is not None and not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be a boolean", reason="invalid_params", code=-32602)
        changes = AppSettings(
            recognition_url=url or None,
            recognition_api_key=str(key).strip() if key else None,
            recognition_enabled=enabled,
        )
        before = has_recognition_settings()
        apply_settings_to_runtime(await asyncio.to_thread(update_settings, instance_path, changes))
        if before or has_recognition_settings():
            # The session's turn handling depends on it (on Azure the reply waits for the voice).
            await restart("speaker_settings_changed")
        return _config_json()

    async def _check(_params: dict[str, Any]) -> dict[str, object]:
        url, key = (config.RECOGNITION_URL or "").strip(), (config.RECOGNITION_API_KEY or "").strip()
        if not url or not key:
            raise JsonRpcError("Set the service's address and key first.", reason="not_configured")
        try:
            await RecognitionClient(url, key).check()
        except RecognitionError as exc:
            raise JsonRpcError(str(exc), reason="recognition_error") from exc
        return {"ok": True}

    async def _reset(_params: dict[str, Any]) -> dict[str, object]:
        reset = getattr(get_handler(), "reset_voices", None)
        if callable(reset):
            reset()
        return {"reset": True}

    rpc.register("speakers.config", _get_config)
    rpc.register("speakers.set_config", _set_config)
    rpc.register("speakers.check", _check)
    rpc.register("speakers.reset", _reset)
