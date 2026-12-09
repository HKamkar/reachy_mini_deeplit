"""Deeplit Robotics' JSON-RPC methods, added after Pollen's, and its wrappers around three of Pollen's.

The SDK's server keeps one handler per method name: registering a name again replaces Pollen's handler, and a
wrapper calls the one it replaces. conversation.status gains the version, backend.config takes
Deeplit Robotics' connection modes, and personalities.delete also deletes what the personality remembered and said.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from collections.abc import Callable, Awaitable
from importlib.metadata import PackageNotFoundError, version

from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.profile_store import canonical_profile_name
from reachy_mini_deeplit.settings_store import AppSettings
from reachy_mini_deeplit.deeplit_robotics.modes import MODES
from reachy_mini_deeplit.deeplit_robotics.glance import Glancer
from reachy_mini_deeplit.deeplit_robotics.memory import delete_memory_list
from reachy_mini_deeplit.deeplit_robotics.settings import settings
from reachy_mini_deeplit.deeplit_robotics.app_routes import register_app_routes
from reachy_mini_deeplit.deeplit_robotics.live_vision import VisionFeed, current_move_name
from reachy_mini_deeplit.deeplit_robotics.vision_scene import personality_sees
from reachy_mini_deeplit.deeplit_robotics.memory_routes import register_memory_methods
from reachy_mini_deeplit.deeplit_robotics.speaker_routes import register_speaker_methods
from reachy_mini_deeplit.deeplit_robotics.startup_routes import register_startup_methods
from reachy_mini_deeplit.deeplit_robotics.services_routes import register_services_methods
from reachy_mini_deeplit.deeplit_robotics.conversation_store import forget_conversation
from reachy_mini_deeplit.deeplit_robotics.live_vision_routes import register_live_vision_methods


if TYPE_CHECKING:
    from reachy_mini_deeplit.console import LocalStream


logger = logging.getLogger(__name__)

try:
    APP_VERSION = version("reachy_mini_deeplit")
except PackageNotFoundError:  # running from a source tree that was never installed
    APP_VERSION = "unknown"

RpcMethod = Callable[[dict[str, Any]], Any]


async def _call(method: RpcMethod, params: dict[str, Any]) -> Any:
    """Call a JSON-RPC method, sync or async, as the SDK's server does."""
    result = method(params)
    return await result if asyncio.iscoroutine(result) else result


def _wrap(rpc: JsonRpcServer, name: str, wrapper: Callable[[RpcMethod, dict[str, Any]], Awaitable[Any]]) -> None:
    """Replace method ``name`` with ``wrapper``, which gets the replaced method and the call's params."""
    replaced: RpcMethod | None = rpc._methods.get(name)  # the SDK's registry; test_routes.py guards it
    if replaced is None:
        logger.warning("%s is not registered, so Deeplit Robotics cannot extend it", name)
        return

    async def _method(params: dict[str, Any]) -> Any:
        return await wrapper(replaced, params)

    rpc.register(name, _method)


def _status() -> dict[str, object]:
    return {"app_version": APP_VERSION}


def register_deeplit_robotics_methods(console: "LocalStream", rpc: JsonRpcServer) -> None:
    """Add Deeplit Robotics' methods to the console's JSON-RPC server, and wrap Pollen's where it extends them."""
    instance_path = console._instance_path

    async def _conversation_status(pollens: RpcMethod, params: dict[str, Any]) -> dict[str, object]:
        return {**await _call(pollens, params), **_status()}

    async def _backend_config(pollens: RpcMethod, params: dict[str, Any]) -> dict[str, object]:
        name = str(params.get("hf_mode") or config.HF_REALTIME_CONNECTION_MODE).strip().lower()
        mode = MODES.get(name)
        if mode is None:
            return {**await _call(pollens, params), **_status()}
        await asyncio.to_thread(mode.save, params, instance_path)
        console._save_settings(AppSettings(hf_connection_mode=name))
        if console._can_rebuild_handler():
            console._mark_restart_requested("backend_config_changed")
            message = "Connection saved. Reconnecting backend."
        else:
            message = "Connection saved. Restart Reachy Mini Deeplit from the desktop app to apply it."
        return {"ok": True, "message": message, **await _call(rpc._methods["conversation.status"], {})}

    async def _delete_personality(pollens: RpcMethod, params: dict[str, Any]) -> object:
        result = await _call(pollens, params)
        # Deleted: a personality created later under the same name must not inherit what this one remembered.
        name = canonical_profile_name(str(params["name"]))
        try:
            delete_memory_list(instance_path, name)
            forget_conversation(instance_path, name)
        except OSError as exc:
            logger.warning("Deleted personality %r but could not remove its memory: %s", name, exc)
        return result

    try:
        _wrap(rpc, "conversation.status", _conversation_status)
        _wrap(rpc, "backend.config", _backend_config)
        _wrap(rpc, "personalities.delete", _delete_personality)
        register_memory_methods(
            rpc,
            instance_path=instance_path,
            set_enabled=console._set_memory_enabled,
            refresh_instructions=console._refresh_instructions,
            forget_live_conversation=console._conversation_panel.forget,
        )
        register_app_routes(console._settings_app, APP_VERSION, instance_path)
        register_services_methods(rpc, instance_path=instance_path, restart=console.request_backend_restart)
        register_startup_methods(rpc, robot=console._robot)
        register_speaker_methods(
            rpc,
            instance_path=instance_path,
            get_handler=lambda: console.handler,
            restart=console.request_backend_restart,
        )
        tool_deps = console._tool_deps
        glancer = Glancer(
            console._robot,
            tool_deps.movement_manager if tool_deps is not None else None,
            allowed=lambda: settings.vision_glances and personality_sees(),
        )
        feed = VisionFeed(
            console._robot,
            camera_enabled=lambda: tool_deps is not None and tool_deps.camera_enabled,
            seconds_since_activity=console.seconds_since_activity,
            app_stopping=console._stop_event.is_set,
            on_update=glancer.on_update,
            current_move=(
                (lambda: current_move_name(tool_deps.movement_manager))
                if tool_deps is not None and tool_deps.movement_manager is not None
                else None
            ),
        )
        register_live_vision_methods(
            rpc,
            instance_path=instance_path,
            feed=feed,
            settings_app=console._settings_app,
            refresh_instructions=console._refresh_instructions,
            last_glance=glancer.last,
        )
    except Exception:
        logger.exception("Failed to register Deeplit Robotics' methods; its pages will be unavailable")
    logger.info("Reachy Mini Deeplit %s", APP_VERSION)
