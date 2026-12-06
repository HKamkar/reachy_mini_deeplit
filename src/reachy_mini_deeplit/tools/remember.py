import logging
from typing import Any

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import HOUSEHOLD_SCOPE, add_memory_fact
from reachy_mini_deeplit.tools.core_tools import Tool, ToolDependencies


logger = logging.getLogger(__name__)


class Remember(Tool):
    """Save one short long-term memory fact about the user."""

    name = "remember"
    description = (
        "Save ONE short fact about the user to long-term memory so it is available in future sessions. "
        "Use this for stable user information they explicitly shared: name, preferences, hobbies, recurring projects, "
        "important people, or plans. Keep each fact atomic and under one sentence. Do not save sensitive data "
        "(passwords, addresses, payment info, health diagnoses) or fleeting details. Use this silently in the "
        'background; acknowledge naturally without saying "I will remember that". '
        "Set household to true for facts about the household or the people, pets and rules in it, so every "
        "personality knows them; leave it false for what only matters to you and your own conversations."
    )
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
            "household": {
                "type": "boolean",
                "description": "True when every personality should know this fact (household, its people, pets, rules).",
            },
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
        stored = add_memory_fact(deps.instance_path, fact, HOUSEHOLD_SCOPE if household else None)
        if stored is None:
            return {"error": "fact was empty or invalid; nothing was saved"}

        logger.info("Tool call: remember household=%s fact=%s", household, stored.text[:120])
        return {"saved": stored.text, "memory_id": stored.id, "household": household}
