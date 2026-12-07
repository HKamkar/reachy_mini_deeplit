"""JSON-RPC methods for Deeplit's cloud services: one address and one API key for all of them.

Set once in Settings. Each service is a path under that address (/v1/voiceprint, ...), so a new service needs no new
setting. The key never goes back to the page: it only learns whether one is saved.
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
from reachy_mini_deeplit.deeplit_robotics.speakers import RecognitionError, services_client


logger = logging.getLogger(__name__)


def services_config_json() -> dict[str, object]:
    """Return the services settings as the pages show them."""
    return {
        "url": (config.SERVICES_URL or "").strip() or None,
        "has_api_key": bool((config.SERVICES_API_KEY or "").strip()),
        "ready": has_services_settings(),
    }


def register_services_methods(
    rpc: JsonRpcServer,
    *,
    instance_path: str | Path | None,
    restart: Callable[[str], Awaitable[None]],
) -> None:
    """Register services.* methods."""

    async def _get_config(_params: dict[str, Any]) -> dict[str, object]:
        return services_config_json()

    async def _set_config(params: dict[str, Any]) -> dict[str, object]:
        url, key = params.get("url"), params.get("api_key")
        if url is not None:
            url = str(url).strip().rstrip("/")
            if not url.startswith("https://"):
                raise JsonRpcError("The address must start with https://", reason="invalid_params", code=-32602)
        if key is not None and len(str(key).strip()) < 24:
            raise JsonRpcError("That key is too short", reason="invalid_params", code=-32602)
        before = speakers_active()
        changes = AppSettings(services_url=url or None, services_api_key=str(key).strip() if key else None)
        apply_settings_to_runtime(await asyncio.to_thread(update_settings, instance_path, changes))
        if before or speakers_active():
            # The conversation uses the services from the moment a session opens.
            await restart("services_settings_changed")
        return services_config_json()

    async def _check(_params: dict[str, Any]) -> dict[str, object]:
        client = services_client()
        if client is None:
            raise JsonRpcError("Set the services' address and key first.", reason="not_configured")
        try:
            await client.check()
        except RecognitionError as exc:
            raise JsonRpcError(str(exc), reason="services_error") from exc
        return {"ok": True}

    rpc.register("services.config", _get_config)
    rpc.register("services.set_config", _set_config)
    rpc.register("services.check", _check)
