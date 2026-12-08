"""JSON-RPC methods for "Start with the robot": Reachy Mini Deeplit Robotics as the daemon's startup app.

Pollen's daemon starts its startup app when the robot wakes up after booting, and when an antenna of an idle robot is
touched. So the conversation needs no Reachy Mini app (desktop or phone) open: while one is, the robot streams video and
audio to it, about 40% of a core and 300 kB/s of Wi-Fi (measured 2026-12-07). The choice is kept by the daemon, across
reboots and app updates, not in this app's settings.
"""

import asyncio
import logging
from typing import Any

from reachy_mini import ReachyMini
from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.daemon_api import DaemonApiError, daemon_request


logger = logging.getLogger(__name__)

# The name the daemon knows this app by: its entry point in pyproject.toml.
APP_NAME = "reachy_mini_deeplit"
STARTUP_APP_PATH = "/api/apps/startup-app"


def _state(startup_app: object) -> dict[str, object]:
    current = startup_app if isinstance(startup_app, str) and startup_app else None
    return {"available": True, "enabled": current == APP_NAME, "startup_app": current}


def register_startup_methods(rpc: JsonRpcServer, *, robot: ReachyMini) -> None:
    """Register startup.config and startup.set_enabled."""

    async def _get_config(_params: dict[str, Any]) -> dict[str, object]:
        try:
            body = await asyncio.to_thread(daemon_request, robot, STARTUP_APP_PATH)
        except DaemonApiError as exc:
            if exc.status_code == 404:
                # A daemon older than the startup app: the page says to update the robot.
                return {"available": False, "enabled": False, "startup_app": None}
            raise JsonRpcError(f"The robot did not answer: {exc}", reason="daemon_unavailable") from exc
        return _state(body.get("startup_app") if isinstance(body, dict) else None)

    async def _set_enabled(params: dict[str, Any]) -> dict[str, object]:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be true or false", reason="invalid_params", code=-32602)
        current = await _get_config({})
        if not current["available"]:
            raise JsonRpcError("This robot's software has no startup app: update it first.", reason="unsupported")
        if enabled == current["enabled"]:
            # Nothing to change. Off with another app as the startup app is already off: its choice stays.
            return current
        try:
            body = await asyncio.to_thread(
                daemon_request,
                robot,
                STARTUP_APP_PATH,
                method="PUT",
                payload={"startup_app": APP_NAME if enabled else None},
            )
        except DaemonApiError as exc:
            raise JsonRpcError(f"The robot refused: {exc.detail or exc}", reason="daemon_refused") from exc
        logger.info("Start with the robot %s", "on" if enabled else "off")
        return _state(body.get("startup_app") if isinstance(body, dict) else None)

    rpc.register("startup.config", _get_config)
    rpc.register("startup.set_enabled", _set_enabled)
