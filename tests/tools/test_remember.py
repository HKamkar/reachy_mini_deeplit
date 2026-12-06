"""Tests for the remember tool."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import HOUSEHOLD_SCOPE, list_memory_facts
from reachy_mini_deeplit.tools.remember import Remember
from reachy_mini_deeplit.tools.core_tools import ToolDependencies


@pytest.mark.asyncio
@pytest.mark.parametrize(("household", "scope"), [(True, HOUSEHOLD_SCOPE), (False, "queen_antennette")])
async def test_remember_saves_to_the_household_or_the_personality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, household: bool, scope: str
) -> None:
    """Household facts reach every personality; others stay with the one that heard them."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    deps = ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock(), instance_path=tmp_path)

    result = await Remember()(deps, fact="The dog is called Pashmak", household=household)

    assert result["household"] is household
    assert [fact.text for fact in list_memory_facts(tmp_path, scope)] == ["The dog is called Pashmak"]
