import logging
from typing import Any

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import add_memory_fact
from reachy_mini_deeplit.tools.core_tools import Tool, ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.memory import HOUSEHOLD_HINT, HOUSEHOLD_PARAM, HOUSEHOLD_SCOPE, memory_dir


logger = logging.getLogger(__name__)


class Remember(Tool):
    """Save one short long-term memory fact about the user."""

    name = "remember"
    description = (
        "Save ONE short fact about the user to long-term memory so it is available in future sessions. "
        "Use this for stable user information they explicitly shared: name, preferences, hobbies, recurring projects, "
        "important people, or plans. Keep each fact atomic and under one sentence. Do not save sensitive data "
        "(passwords, addresses, payment info, health diagnoses) or fleeting details. Use this silently in the "
        'background; acknowledge naturally without saying "I will remember that".'
    ) + HOUSEHOLD_HINT
    parameters_schema = {
        "type": "object",
        "properties": {
            "fact": {
                "type": "string",
                "description": (
                    "A short, third-person statement about the user, such as "
                    '"Has a dog named Mochi" or "Prefers replies in French". One fact per call.'
                ),
            },
            "household": HOUSEHOLD_PARAM,
        },
        "required": ["fact"],
    }

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> dict[str, Any]:
        """Save one memory fact."""
        if not config.MEMORY_ENABLED:
            return {"error": "Memory is disabled"}

        fact = kwargs.get("fact")
        if not isinstance(fact, str) or not fact.strip():
            logger.warning("remember: empty fact")
            return {"error": "fact must be a non-empty string"}

        household = kwargs.get("household") is True
        stored = add_memory_fact(memory_dir(deps.instance_path, HOUSEHOLD_SCOPE if household else None), fact)
        if stored is None:
            return {"error": "fact was empty or invalid; nothing was saved"}

        logger.info("Tool call: remember fact=%s", stored.text[:120])
        return {"saved": stored.text, "memory_id": stored.id, "household": household}
