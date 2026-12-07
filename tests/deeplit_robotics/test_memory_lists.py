"""Deeplit Robotics' memory: Pollen's memory files, one per personality and one for the household."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import (
    MAX_FACTS,
    MEMORY_FILENAME,
    MemoryFact,
    add_memory_fact,
    list_memory_facts,
    memory_path_for_instance,
)
from reachy_mini_deeplit.tools.forget import Forget
from reachy_mini_deeplit.settings_store import load_settings_into_runtime
from reachy_mini_deeplit.tools.remember import Remember
from reachy_mini_deeplit.tools.core_tools import ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.memory import (
    MEMORY_DIRNAME,
    HOUSEHOLD_SCOPE,
    MEMORY_PROMPT_CHARS,
    MemoryListFullError,
    memory_dir,
    move_memory_fact,
    memory_for_prompt,
)


@pytest.fixture(autouse=True)
def _memory_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)


def _texts(instance: Path, scope: str | None) -> list[str]:
    return [fact.text for fact in list_memory_facts(memory_dir(instance, scope))]


def test_each_personality_has_its_own_facts_and_all_share_the_household(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default personality keeps Pollen's own file; the others and the household get their own."""
    add_memory_fact(memory_dir(tmp_path, "default"), "Likes jazz")
    add_memory_fact(memory_dir(tmp_path, "queen_antennette"), "Promised a story")
    add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), "The dog is called Pashmak")

    assert _texts(tmp_path, None) == ["Likes jazz"]
    assert [fact.text for fact in list_memory_facts(tmp_path)] == ["Likes jazz"]  # Pollen's file
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    prompt = memory_for_prompt(tmp_path)
    assert "The dog is called Pashmak" in prompt and "Promised a story" in prompt
    assert "Likes jazz" not in prompt


def test_lists_live_in_their_own_folders(tmp_path: Path) -> None:
    """Personalities made in the app are named user_personalities/<name>: a safe folder name each."""
    lists = tmp_path / MEMORY_DIRNAME

    assert memory_path_for_instance(memory_dir(tmp_path, HOUSEHOLD_SCOPE)) == lists / "household" / MEMORY_FILENAME
    assert (
        memory_dir(tmp_path, "user_personalities/My Captain") == lists / "personalities/user_personalities__My_Captain"
    )
    assert memory_dir(tmp_path, "default") == tmp_path


def test_the_prompt_starts_with_pollens_words_and_stays_within_its_budget(tmp_path: Path) -> None:
    """Two full lists of long facts must not crowd a small deployment's tokens; the newest are the ones kept."""
    for index in range(MAX_FACTS):
        add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), f"{index:02d} " + "h" * 250)
        add_memory_fact(memory_dir(tmp_path, "default"), f"{index:02d} " + "o" * 250)

    prompt = memory_for_prompt(tmp_path)

    assert prompt.startswith("Things you remember about the user")
    assert len(prompt) < MEMORY_PROMPT_CHARS + 1_000
    assert f"{MAX_FACTS - 1:02d} " in prompt


def test_a_fact_moves_to_the_household_with_its_id_and_date(tmp_path: Path) -> None:
    """Moving keeps the fact itself, through Pollen's file helpers; it leaves the personality's list."""
    fact = add_memory_fact(memory_dir(tmp_path, "queen_antennette"), "The dog is called Pashmak")
    assert fact is not None

    moved = move_memory_fact(tmp_path, fact.id, source="queen_antennette", target=HOUSEHOLD_SCOPE)

    assert moved == fact
    assert list_memory_facts(memory_dir(tmp_path, "queen_antennette")) == []
    assert list_memory_facts(memory_dir(tmp_path, HOUSEHOLD_SCOPE)) == [fact]


def test_moving_into_a_full_list_is_refused_and_loses_nothing(tmp_path: Path) -> None:
    """A full household list does not silently push out a fact, nor swallow the moved one."""
    for index in range(MAX_FACTS):
        add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), f"Household fact {index}")
    fact = add_memory_fact(memory_dir(tmp_path, "queen_antennette"), "The dog is called Pashmak")
    assert fact is not None

    with pytest.raises(MemoryListFullError):
        move_memory_fact(tmp_path, fact.id, source="queen_antennette", target=HOUSEHOLD_SCOPE)

    assert list_memory_facts(memory_dir(tmp_path, "queen_antennette")) == [fact]
    assert len(list_memory_facts(memory_dir(tmp_path, HOUSEHOLD_SCOPE))) == MAX_FACTS


def _facts_file(path: Path, *facts: tuple[str, str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = [{"id": fact_id, "text": text, "createdAt": at} for fact_id, text, at in facts]
    path.write_text(json.dumps({"version": 1, "facts": entries}, ensure_ascii=False, indent=2) + "\n")


def test_the_first_start_moves_the_lists_of_1_2_into_their_folders(tmp_path: Path) -> None:
    """Every fact keeps its id and date; the default personality's file, Pollen's, stays where it is."""
    lists = tmp_path / MEMORY_DIRNAME
    _facts_file(tmp_path / MEMORY_FILENAME, ("m_1", "Likes jazz", 1_000))
    _facts_file(lists / "household.v1.json", ("m_2", "The dog is called Pashmak", 2_000))
    _facts_file(lists / "personalities" / "queen_antennette.v1.json", ("m_3", "Promised a story", 3_000))
    _facts_file(lists / "personalities" / "user_personalities__guide.v1.json", ("m_4", "Showed the garden", 4_000))

    load_settings_into_runtime(tmp_path)
    load_settings_into_runtime(tmp_path)  # the next start finds nothing left to move

    assert list_memory_facts(memory_dir(tmp_path, "default")) == [MemoryFact("m_1", "Likes jazz", 1_000)]
    assert list_memory_facts(memory_dir(tmp_path, HOUSEHOLD_SCOPE)) == [
        MemoryFact("m_2", "The dog is called Pashmak", 2_000)
    ]
    assert list_memory_facts(memory_dir(tmp_path, "queen_antennette")) == [
        MemoryFact("m_3", "Promised a story", 3_000)
    ]
    assert _texts(tmp_path, "user_personalities/guide") == ["Showed the garden"]
    assert sorted(path.name for path in lists.rglob("*.json")) == [MEMORY_FILENAME] * 3


def test_lists_of_both_layouts_are_merged(tmp_path: Path) -> None:
    """After an older version ran again, its facts join this version's, each once."""
    lists = tmp_path / MEMORY_DIRNAME
    _facts_file(lists / "household.v1.json", ("m_1", "Old fact", 1_000), ("m_2", "Shared fact", 2_000))
    _facts_file(lists / "household" / MEMORY_FILENAME, ("m_2", "Shared fact", 2_000), ("m_3", "New fact", 3_000))

    load_settings_into_runtime(tmp_path)

    assert [fact.id for fact in list_memory_facts(memory_dir(tmp_path, HOUSEHOLD_SCOPE))] == ["m_3", "m_2", "m_1"]
    assert not (lists / "household.v1.json").exists()


def _deps(instance: Path) -> ToolDependencies:
    return ToolDependencies(reachy_mini=MagicMock(), movement_manager=MagicMock(), instance_path=instance)


@pytest.mark.asyncio
@pytest.mark.parametrize(("household", "scope"), [(True, HOUSEHOLD_SCOPE), (False, "queen_antennette")])
async def test_remember_saves_to_the_household_or_the_personality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, household: bool, scope: str
) -> None:
    """Household facts reach every personality; others stay with the one that heard them."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")

    result = await Remember()(_deps(tmp_path), fact="The dog is called Pashmak", household=household)

    assert result["household"] is household
    assert _texts(tmp_path, scope) == ["The dog is called Pashmak"]
    assert "household" in Remember.parameters_schema["properties"]
    assert "Set household to true" in Remember.description


@pytest.mark.asyncio
async def test_forget_looks_in_the_household_when_the_personality_has_no_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked to forget the dog's name, any personality can drop the household fact."""
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "queen_antennette")
    add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), "The dog is called Pashmak")
    add_memory_fact(memory_dir(tmp_path, "default"), "Pashmak is a good boy")

    result = await Forget()(_deps(tmp_path), query="Pashmak")

    assert result["removed"] == "The dog is called Pashmak"
    assert _texts(tmp_path, "default") == ["Pashmak is a good boy"]  # another personality's own
