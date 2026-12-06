"""JSON-RPC methods for long-term memory: each personality's facts, the household's, and saved conversations.

``scope`` names one list: ``"household"`` or a personality. Without it, the calls act on what the
active personality knows, its own facts and the household's, as the phone app expects:
``memory.list`` returns both, ``memory.forget`` finds an id or query in any list, ``memory.clear``
empties both.
"""

import asyncio
import logging
from typing import Any
from pathlib import Path
from collections.abc import Callable, Awaitable

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import (
    MAX_FACTS,
    HOUSEHOLD_SCOPE,
    MemoryFact,
    MemoryListFullError,
    move_memory_fact,
    list_memory_facts,
    clear_memory_facts,
    forget_memory_fact,
    active_memory_scope,
)
from reachy_mini_deeplit.personality import list_personalities
from reachy_mini_deeplit.profile_store import canonical_profile_name
from reachy_mini_deeplit.conversation_store import count_turns, read_summary, forget_conversation


logger = logging.getLogger(__name__)


def _str_param(params: dict[str, Any], name: str) -> str | None:
    value = params.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise JsonRpcError(f"{name} must be a non-empty string", reason="invalid_params", code=-32602)
    return value.strip()


def _scope_param(params: dict[str, Any], name: str = "scope") -> str | None:
    """Return a known list name: the household or an existing personality."""
    value = _str_param(params, name)
    if value is None:
        return None
    scope = canonical_profile_name(value)
    if scope not in _known_scopes():
        raise JsonRpcError(f"unknown memory scope {value!r}", reason="invalid_scope", code=-32602)
    return scope


def _known_scopes() -> list[str]:
    """Return the household and every personality, the active one included even when it is hidden."""
    personalities = list_personalities()
    active = active_memory_scope()
    return [HOUSEHOLD_SCOPE, *personalities, *([active] if active not in personalities else [])]


def _facts_json(facts: list[MemoryFact], scope: str) -> list[dict[str, object]]:
    return [{**fact.to_json(), "scope": scope} for fact in facts]


def register_memory_methods(
    rpc: JsonRpcServer,
    *,
    instance_path: str | Path | None,
    set_enabled: Callable[[bool], None],
    refresh_instructions: Callable[[], Awaitable[bool]],
    forget_live_conversation: Callable[[str, Callable[[], None]], Awaitable[bool]],
) -> None:
    """Register memory.* methods for clients that manage stored facts and conversations."""

    async def _refresh() -> bool:
        # Facts live in the prompt, so the model only sees a change once its
        # instructions are replaced. Best-effort: the store is already written,
        # and the next session rebuilds them regardless.
        try:
            return await refresh_instructions()
        except Exception:
            logger.exception("Memory changed but the live session could not be refreshed")
            return False

    def _overview() -> dict[str, object]:
        active = active_memory_scope()
        personalities = [
            {
                "name": name,
                "facts": len(list_memory_facts(instance_path, name)),
                "turns": count_turns(instance_path, name),
                "has_summary": bool(read_summary(instance_path, name)),
                "active": name == active,
            }
            for name in _known_scopes()
            if name != HOUSEHOLD_SCOPE
        ]
        return {
            "household": {"facts": len(list_memory_facts(instance_path, HOUSEHOLD_SCOPE))},
            "personalities": personalities,
            "active": active,
            "max_facts": MAX_FACTS,
            "enabled": config.MEMORY_ENABLED,
        }

    async def _overview_method(_params: dict[str, Any]) -> dict[str, object]:
        try:
            return await asyncio.to_thread(_overview)
        except OSError as exc:
            logger.exception("Failed to read the memory overview")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc

    async def _list(params: dict[str, Any]) -> dict[str, object]:
        scope = _scope_param(params)

        def read() -> list[dict[str, object]]:
            if scope is not None:
                return _facts_json(list_memory_facts(instance_path, scope), scope)
            active = active_memory_scope()
            known = _facts_json(list_memory_facts(instance_path, active), active) + _facts_json(
                list_memory_facts(instance_path, HOUSEHOLD_SCOPE), HOUSEHOLD_SCOPE
            )
            return sorted(known, key=lambda fact: int(str(fact["createdAt"])), reverse=True)

        try:
            facts = await asyncio.to_thread(read)
        except OSError as exc:
            logger.exception("Failed to read memory facts")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc
        return {
            "facts": facts,
            "scope": scope,
            "max_facts": MAX_FACTS,
            "enabled": config.MEMORY_ENABLED,
        }

    async def _forget(params: dict[str, Any]) -> dict[str, object]:
        fact_id = _str_param(params, "id")
        query = _str_param(params, "query")
        scope = _scope_param(params)
        if fact_id is None and query is None:
            raise JsonRpcError("forget requires 'id' or 'query'", reason="invalid_params", code=-32602)
        # By id, the fact may sit in any list (the phone listed it before a switch); by query, only what is known now.
        if scope is not None:
            scopes = [scope]
        elif fact_id is not None:
            scopes = [active_memory_scope(), *(name for name in _known_scopes() if name != active_memory_scope())]
        else:
            scopes = [active_memory_scope(), HOUSEHOLD_SCOPE]
        try:
            for candidate in scopes:
                result = await asyncio.to_thread(
                    forget_memory_fact, instance_path, query=query, fact_id=fact_id, scope=candidate
                )
                if result.removed is not None:
                    break
        except OSError as exc:
            logger.exception("Failed to forget a memory fact")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc
        applied = await _refresh() if result.removed else False
        return {
            "ok": True,
            "removed": result.removed.to_json() if result.removed else None,
            "applied_live": applied,
        }

    async def _move(params: dict[str, Any]) -> dict[str, object]:
        fact_id = _str_param(params, "id")
        source = _scope_param(params, "from")
        target = _scope_param(params, "to")
        if fact_id is None or source is None or target is None:
            raise JsonRpcError("move requires 'id', 'from' and 'to'", reason="invalid_params", code=-32602)
        try:
            moved = await asyncio.to_thread(move_memory_fact, instance_path, fact_id, source=source, target=target)
        except MemoryListFullError as exc:
            raise JsonRpcError(str(exc), reason="list_full", code=-32602) from exc
        except OSError as exc:
            logger.exception("Failed to move a memory fact")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc
        if moved is None:
            raise JsonRpcError("no such fact in that list", reason="fact_not_found", code=-32602)
        return {"ok": True, "moved": moved.to_json(), "applied_live": await _refresh()}

    async def _clear(params: dict[str, Any]) -> dict[str, object]:
        scope = _scope_param(params)
        scopes = [scope] if scope is not None else [active_memory_scope(), HOUSEHOLD_SCOPE]
        try:
            for candidate in scopes:
                await asyncio.to_thread(clear_memory_facts, instance_path, candidate)
        except OSError as exc:
            logger.exception("Failed to clear memory facts")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc
        return {"ok": True, "applied_live": await _refresh()}

    async def _forget_conversation(params: dict[str, Any]) -> dict[str, object]:
        scope = _scope_param(params) or active_memory_scope()
        if scope == HOUSEHOLD_SCOPE:
            raise JsonRpcError("the household has no conversation", reason="invalid_scope", code=-32602)
        try:
            # The live session's own conversation is forgotten by its handler, which stops saving first.
            restarted = await forget_live_conversation(scope, lambda: forget_conversation(instance_path, scope))
            if not restarted:
                await asyncio.to_thread(forget_conversation, instance_path, scope)
        except OSError as exc:
            logger.exception("Failed to forget a conversation")
            raise JsonRpcError(str(exc), reason="memory_unavailable") from exc
        return {"ok": True, "restarted": restarted}

    async def _set_enabled(params: dict[str, Any]) -> dict[str, object]:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise JsonRpcError("enabled must be a boolean", reason="invalid_params", code=-32602)
        set_enabled(enabled)
        return {"enabled": config.MEMORY_ENABLED, "applied_live": await _refresh()}

    rpc.register("memory.overview", _overview_method)
    rpc.register("memory.list", _list)
    rpc.register("memory.forget", _forget)
    rpc.register("memory.move", _move)
    rpc.register("memory.clear", _clear)
    rpc.register("memory.forget_conversation", _forget_conversation)
    rpc.register("memory.set_enabled", _set_enabled)
