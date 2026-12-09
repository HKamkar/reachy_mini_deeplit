"""The Vision page's methods: the Live vision switch, what the robot sees and the debug log.

Named apart from Pollen's vision_routes.py, which switches the camera tool. Live vision needs that camera switch on.
The debug log comes over JSON-RPC for the page's button, and at a plain address for windows that ignore downloads
made in the page (the Reachy Mini app's).
"""

import asyncio
import logging
import datetime
from typing import Any
from pathlib import Path
from collections.abc import Callable, Awaitable

from fastapi import FastAPI
from fastapi.responses import Response

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.deeplit_robotics.settings import settings, save_settings
from reachy_mini_deeplit.deeplit_robotics.vision_log import log_event
from reachy_mini_deeplit.deeplit_robotics.live_vision import VisionFeed
from reachy_mini_deeplit.deeplit_robotics.vision_scene import seeing


logger = logging.getLogger(__name__)


LOG_PATH = "/deeplit_robotics/live_vision.jsonl"
MARK_MAX_CHARS = 200


def register_live_vision_methods(
    rpc: JsonRpcServer,
    *,
    instance_path: str | Path | None,
    feed: VisionFeed,
    settings_app: FastAPI | None,
    refresh_instructions: Callable[[], Awaitable[bool]],
    last_glance: Callable[[], dict[str, float] | None] = lambda: None,
) -> None:
    """Register live_vision.* methods and the debug log's address, and start the feed if Live vision is on."""
    if settings.live_vision:
        feed.start()

    async def _config(_params: dict[str, Any]) -> dict[str, object]:
        return {
            "enabled": settings.live_vision,
            "glances": settings.vision_glances,
            **feed.status(),
            "last_glance": last_glance(),
        }

    async def _set_config(params: dict[str, Any]) -> dict[str, object]:
        glances = params.get("glances")
        if glances is not None:
            if not isinstance(glances, bool):
                raise JsonRpcError("glances must be a boolean", reason="invalid_params", code=-32602)
            await asyncio.to_thread(save_settings, instance_path, vision_glances=glances)
            if "enabled" not in params:
                return await _config({})
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be a boolean", reason="invalid_params", code=-32602)
        await asyncio.to_thread(save_settings, instance_path, live_vision=enabled)
        await asyncio.to_thread(feed.start if enabled else feed.stop)
        # The prompt says whether the robot can see: the live session gets it at once.
        await refresh_instructions()
        logger.info("Live vision %s over /rpc", "on" if enabled else "off")
        return await _config({})

    async def _mark(params: dict[str, Any]) -> dict[str, object]:
        # The owner's note of what is really happening, stamped into the debug log (ground truth for tuning).
        text = str(params.get("text") or "").strip()[:MARK_MAX_CHARS]
        if not text or not seeing():
            return {"kept": False}
        log_event("mark", text=text)
        return {"kept": True}

    async def _log(_params: dict[str, Any]) -> dict[str, object]:
        return {"jsonl": feed.debug_log()}

    def _log_download() -> Response:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
        return Response(
            feed.debug_log(),
            media_type="application/x-ndjson",
            headers={
                "Content-Disposition": f'attachment; filename="live-vision-{stamp}.jsonl"',
                "Cache-Control": "no-store",
            },
        )

    rpc.register("live_vision.config", _config)
    rpc.register("live_vision.set_config", _set_config)
    rpc.register("live_vision.log", _log)
    rpc.register("live_vision.mark", _mark)
    if settings_app is not None:
        settings_app.add_api_route(LOG_PATH, _log_download, methods=["GET"], include_in_schema=False)
