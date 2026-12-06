import os
import json
import stat
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import reachy_mini_deeplit.memory as memory_mod
import reachy_mini_deeplit.prompts as prompts_mod
from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import (
    MAX_FACTS,
    MAX_FACT_CHARS,
    MemoryFact,
    add_memory_fact,
    list_memory_facts,
    clear_memory_facts,
    forget_memory_fact,
    format_memory_for_prompt,
    memory_path_for_instance,
)
from reachy_mini_deeplit.tools.forget import Forget
from reachy_mini_deeplit.tools.remember import Remember
from reachy_mini_deeplit.tools.core_tools import ToolDependencies


def test_memory_store_adds_dedupes_caps_and_formats(tmp_path: Path) -> None:
    """Memory facts should be normalized, deduplicated, capped, and prompt-formatted."""
    first = add_memory_fact(tmp_path, "  Likes   jazz  ")
    duplicate = add_memory_fact(tmp_path, "likes jazz")

    assert first is not None
    assert duplicate == first
    assert [fact.text for fact in list_memory_facts(tmp_path)] == ["Likes jazz"]

    long_text = "x" * (MAX_FACT_CHARS + 20)
    stored_long = add_memory_fact(tmp_path, long_text)

    assert stored_long is not None
    assert len(stored_long.text) == MAX_FACT_CHARS
    assert stored_long.text.endswith("...")

    for index in range(MAX_FACTS + 5):
        add_memory_fact(tmp_path, f"Fact {index}")

    facts = list_memory_facts(tmp_path)
    assert len(facts) == MAX_FACTS
    assert facts[0].text == f"Fact {MAX_FACTS + 4}"
    assert "Likes jazz" not in [fact.text for fact in facts]

    prompt = format_memory_for_prompt(tmp_path)
    assert prompt.startswith("Things you remember")
    assert f"- Fact {MAX_FACTS + 4}" in prompt


def test_memory_store_reads_mobile_json_shape_and_forgets_by_query(tmp_path: Path) -> None:
    """The Python store should preserve the mobile app JSON envelope shape."""
    path = memory_path_for_instance(tmp_path)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "facts": [
                    {"id": "m_1", "text": "Likes jazz", "createdAt": 1000},
                    {"id": "m_2", "text": "Likes jazz piano", "createdAt": 900},
                    {"id": "bad"},
                ],
            }
        ),
        encoding="utf-8",
    )

    result = forget_memory_fact(tmp_path, query="jazz")

    assert result.removed == MemoryFact(id="m_1", text="Likes jazz", created_at=1000)
    assert [candidate.text for candidate in result.candidates] == ["Likes jazz", "Likes jazz piano"]
    assert [fact.text for fact in list_memory_facts(tmp_path)] == ["Likes jazz piano"]


@pytest.mark.asyncio
async def test_memory_tools_use_instance_storage(tmp_path: Path) -> None:
    """Remember and forget tools should read/write through ToolDependencies.instance_path."""
    deps = ToolDependencies(
        reachy_mini=MagicMock(),
        movement_manager=MagicMock(),
        instance_path=tmp_path,
    )

    remember_result = await Remember()(deps, fact="Has a dog named Mochi")
    forget_result = await Forget()(deps, query="Mochi")

    assert remember_result["saved"] == "Has a dog named Mochi"
    assert forget_result["removed"] == "Has a dog named Mochi"
    assert list_memory_facts(tmp_path) == []


def test_prompt_includes_memory_fragment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Session instructions should prepend saved memories for the active app instance."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    clear_memory_facts(tmp_path)
    add_memory_fact(tmp_path, "Prefers concise answers")

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    assert instructions.startswith("Things you remember")
    assert "- Prefers concise answers" in instructions
    assert "## IDENTITY" in instructions


def test_each_personality_has_its_own_facts_and_all_share_the_household(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default personality keeps today's file; the others and the household get their own."""
    memory_mod.add_memory_fact(tmp_path, "Likes jazz", "default")
    memory_mod.add_memory_fact(tmp_path, "Promised a story", "queen_antennette")
    memory_mod.add_memory_fact(tmp_path, "The dog is called Pashmak", memory_mod.HOUSEHOLD_SCOPE)

    assert memory_mod.memory_path_for_instance(tmp_path, "default") == tmp_path / memory_mod.MEMORY_FILENAME
    assert [fact.text for fact in memory_mod.list_memory_facts(tmp_path, "queen_antennette")] == ["Promised a story"]
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    prompt = memory_mod.format_memory_for_prompt(tmp_path)
    assert "The dog is called Pashmak" in prompt and "Promised a story" in prompt
    assert "Likes jazz" not in prompt


def test_a_user_personality_name_becomes_a_safe_file_name(tmp_path: Path) -> None:
    """Personalities made in the app are named user_personalities/<name>."""
    path = memory_mod.memory_path_for_instance(tmp_path, "user_personalities/My Captain")

    assert path.parent == tmp_path / memory_mod.MEMORY_DIRNAME / "personalities"
    assert path.name == "user_personalities__My_Captain.v1.json"


def test_a_fact_moves_to_the_household_with_its_id_and_date(tmp_path: Path) -> None:
    """Moving keeps the fact itself; it leaves the personality's list."""
    fact = memory_mod.add_memory_fact(tmp_path, "The dog is called Pashmak", "queen_antennette")
    assert fact is not None

    moved = memory_mod.move_memory_fact(
        tmp_path, fact.id, source="queen_antennette", target=memory_mod.HOUSEHOLD_SCOPE
    )

    assert moved == fact
    assert memory_mod.list_memory_facts(tmp_path, "queen_antennette") == []
    assert memory_mod.list_memory_facts(tmp_path, memory_mod.HOUSEHOLD_SCOPE) == [fact]


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX-only")
def test_fact_files_are_readable_by_their_owner_only(tmp_path: Path) -> None:
    """Facts can be about the people in the house."""
    memory_mod.add_memory_fact(tmp_path, "The dog is called Pashmak", memory_mod.HOUSEHOLD_SCOPE)

    path = memory_mod.memory_path_for_instance(tmp_path, memory_mod.HOUSEHOLD_SCOPE)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_moving_into_a_full_list_is_refused_and_loses_nothing(tmp_path: Path) -> None:
    """A full household list does not silently push out a fact, nor swallow the moved one."""
    for index in range(memory_mod.MAX_FACTS):
        memory_mod.add_memory_fact(tmp_path, f"Household fact {index}", memory_mod.HOUSEHOLD_SCOPE)
    fact = memory_mod.add_memory_fact(tmp_path, "The dog is called Pashmak", "queen_antennette")
    assert fact is not None

    with pytest.raises(memory_mod.MemoryListFullError):
        memory_mod.move_memory_fact(tmp_path, fact.id, source="queen_antennette", target=memory_mod.HOUSEHOLD_SCOPE)

    assert memory_mod.list_memory_facts(tmp_path, "queen_antennette") == [fact]
    assert len(memory_mod.list_memory_facts(tmp_path, memory_mod.HOUSEHOLD_SCOPE)) == memory_mod.MAX_FACTS


def test_an_unreadable_facts_file_is_kept_aside_not_overwritten(tmp_path: Path) -> None:
    """The next write would replace it; the old content stays recoverable."""
    path = memory_mod.memory_path_for_instance(tmp_path, memory_mod.HOUSEHOLD_SCOPE)
    path.parent.mkdir(parents=True)
    path.write_text('{"facts": [ broken')

    assert memory_mod.list_memory_facts(tmp_path, memory_mod.HOUSEHOLD_SCOPE) == []
    memory_mod.add_memory_fact(tmp_path, "New fact", memory_mod.HOUSEHOLD_SCOPE)

    assert path.with_name(f"{path.name}.corrupt").read_text() == '{"facts": [ broken'


def test_the_facts_given_to_a_session_stay_within_their_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two full lists of long facts must not crowd a small deployment's tokens."""
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    for index in range(memory_mod.MAX_FACTS):
        memory_mod.add_memory_fact(tmp_path, f"{index:02d} " + "h" * 250, memory_mod.HOUSEHOLD_SCOPE)
        memory_mod.add_memory_fact(tmp_path, f"{index:02d} " + "o" * 250, "default")

    prompt = memory_mod.format_memory_for_prompt(tmp_path)

    assert len(prompt) < memory_mod.MEMORY_PROMPT_CHARS + 1_000
    assert f"{memory_mod.MAX_FACTS - 1:02d} " in prompt  # the newest are the ones kept
