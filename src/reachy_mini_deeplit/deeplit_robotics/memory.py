"""Deeplit Robotics' memory: each personality remembers on its own, and the household is known by all of them.

Each list is Pollen's memory file, kept by Pollen's functions, in its own folder: the default personality keeps
Pollen's file in the instance folder, the household's is in memory/household/, every other personality's in
memory/personalities/<name>/. Pass ``memory_dir(instance_path, scope)`` where Pollen's functions take the instance.
"""

import logging
from pathlib import Path

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.memory import (
    MAX_FACTS,
    _STORE_LOCK,
    MemoryFact,
    _read_memory_file,
    list_memory_facts,
    _write_memory_file,
    memory_path_for_instance,
)
from reachy_mini_deeplit.profile_store import DEFAULT_PROFILE_NAME, canonical_profile_name


logger = logging.getLogger(__name__)

HOUSEHOLD_SCOPE = "household"
MEMORY_DIRNAME = "memory"
# Facts given to a session, household first, newest first: about 1,500 tokens at most.
MEMORY_PROMPT_CHARS = 6_000

# The remember tool's addition to Pollen's: which list a fact goes to.
HOUSEHOLD_HINT = (
    " Set household to true for facts about the household or the people, pets and rules in it, so every "
    "personality knows them; leave it false for what only matters to you and your own conversations."
)
HOUSEHOLD_PARAM = {
    "type": "boolean",
    "description": "True when every personality should know this fact (household, its people, pets, rules).",
}


class MemoryListFullError(Exception):
    """A fact cannot be moved into a list that already holds ``MAX_FACTS``."""


def instance_data_root(instance_path: str | Path | None) -> Path:
    """Return the folder holding this app instance's memory and saved conversations."""
    return memory_path_for_instance(instance_path).parent


def active_memory_scope() -> str:
    """Return the memory scope of the active personality."""
    return canonical_profile_name(config.REACHY_MINI_CUSTOM_PROFILE)


def scope_file_stem(scope: str) -> str:
    """Return a file-name-safe form of a personality name (``user_personalities/x`` included)."""
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in scope.replace("/", "__"))


def memory_dir(instance_path: str | Path | None, scope: str | None = None) -> str | Path | None:
    """Return what Pollen's memory functions take for one list: the active personality's by default."""
    scope = canonical_profile_name(scope) if scope else active_memory_scope()
    if scope == DEFAULT_PROFILE_NAME:
        return instance_path
    lists = instance_data_root(instance_path) / MEMORY_DIRNAME
    return lists / HOUSEHOLD_SCOPE if scope == HOUSEHOLD_SCOPE else lists / "personalities" / scope_file_stem(scope)


def move_memory_fact(instance_path: str | Path | None, fact_id: str, *, source: str, target: str) -> MemoryFact | None:
    """Move one fact to another list, keeping its id and date; None when it is not in ``source``.

    Raises ``MemoryListFullError`` rather than push a fact out of a full list.
    """
    # Pollen's file helpers: its public functions would give the fact a new id and date.
    source_path = memory_path_for_instance(memory_dir(instance_path, source))
    target_path = memory_path_for_instance(memory_dir(instance_path, target))
    with _STORE_LOCK:
        source_facts = _read_memory_file(source_path)
        fact = next((candidate for candidate in source_facts if candidate.id == fact_id), None)
        if fact is None or source_path == target_path:
            return fact
        target_facts = [
            candidate for candidate in _read_memory_file(target_path) if candidate.text.lower() != fact.text.lower()
        ]
        if len(target_facts) >= MAX_FACTS:
            raise MemoryListFullError(f"{target} already holds {MAX_FACTS} facts")
        _write_memory_file(target_path, sorted([fact, *target_facts], key=lambda f: f.created_at, reverse=True))
        _write_memory_file(source_path, [candidate for candidate in source_facts if candidate.id != fact_id])
        return fact


def delete_memory_list(instance_path: str | Path | None, scope: str) -> None:
    """Delete one list's facts: those of a personality being deleted."""
    with _STORE_LOCK:
        memory_path_for_instance(memory_dir(instance_path, scope)).unlink(missing_ok=True)


def move_old_lists(instance_path: str | Path) -> None:
    """Move the lists of versions up to 1.2 (memory/<list>.v1.json) into their folders, keeping every fact."""
    lists = instance_data_root(instance_path) / MEMORY_DIRNAME
    for old in [lists / f"{HOUSEHOLD_SCOPE}.v1.json", *sorted((lists / "personalities").glob("*.v1.json"))]:
        if not old.is_file():
            continue
        new = memory_path_for_instance(old.with_name(old.name.removesuffix(".v1.json")))
        with _STORE_LOCK:
            new.parent.mkdir(parents=True, exist_ok=True)
            if new.exists():
                # An older version ran after this one: keep the facts of both, each once.
                facts = {fact.id: fact for fact in [*_read_memory_file(old), *_read_memory_file(new)]}
                _write_memory_file(new, sorted(facts.values(), key=lambda fact: fact.created_at, reverse=True))
                old.unlink()
            else:
                old.replace(new)
        logger.info("Moved %s to %s", old, new)


def memory_for_prompt(instance_path: str | Path | None) -> str:
    """Return the facts the active personality knows, household first, newest first within ``MEMORY_PROMPT_CHARS``."""
    if not config.MEMORY_ENABLED:
        return ""
    budget = MEMORY_PROMPT_CHARS
    lines: list[str] = []
    for title, scope in (
        ("About the household and the people in it, known by every personality:", HOUSEHOLD_SCOPE),
        ("From your own conversations:", None),
    ):
        kept = []
        for fact in list_memory_facts(memory_dir(instance_path, scope)):  # newest first: the budget drops the oldest
            if len(fact.text) > budget:
                break
            kept.append(f"- {fact.text}")
            budget -= len(fact.text)
        if kept:
            lines += [title, *kept]
    if not lines:
        return ""
    return "\n".join(
        ["Things you remember about the user (use this context naturally, do not recite the lists verbatim):", *lines]
    )
