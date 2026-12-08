"""JSON-RPC methods for the Vision page: the Live vision switch, what the robot sees, and the debug log.

Named apart from Pollen's vision_routes.py, which switches the camera tool. Live vision needs that camera switch on.
"""

import asyncio
import logging
from typing import Any
from pathlib import Path

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.deeplit_robotics.settings import settings, save_settings
from reachy_mini_deeplit.deeplit_robotics.live_vision import VisionFeed


logger = logging.getLogger(__name__)


def register_live_vision_methods(rpc: JsonRpcServer, *, instance_path: str | Path | None, feed: VisionFeed) -> None:
    """Register live_vision.* methods, and start the feed if Live vision is on."""
    if settings.live_vision:
        feed.start()

    async def _config(_params: dict[str, Any]) -> dict[str, object]:
        return {"enabled": settings.live_vision, **feed.status()}

    async def _set_config(params: dict[str, Any]) -> dict[str, object]:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be a boolean", reason="invalid_params", code=-32602)
        await asyncio.to_thread(save_settings, instance_path, live_vision=enabled)
        await asyncio.to_thread(feed.start if enabled else feed.stop)
        logger.info("Live vision %s over /rpc", "on" if enabled else "off")
        return {"enabled": settings.live_vision, **feed.status()}

    async def _log(_params: dict[str, Any]) -> dict[str, object]:
        return {"jsonl": feed.debug_log()}

    rpc.register("live_vision.config", _config)
    rpc.register("live_vision.set_config", _set_config)
    rpc.register("live_vision.log", _log)
