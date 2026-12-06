from __future__ import annotations
import os
import json
import time
import random
import string
import logging
import threading
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.profile_store import DEFAULT_PROFILE_NAME, canonical_profile_name


logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_FACTS = 60
MAX_FACT_CHARS = 280
MEMORY_FILENAME = "memory.v1.json"
# Each personality remembers on its own; the household list is known by all of them.
HOUSEHOLD_SCOPE = "household"
MEMORY_DIRNAME = "memory"
# Facts given to a session, household first, newest first: about 1,500 tokens at most.
MEMORY_PROMPT_CHARS = 6_000


class MemoryListFullError(Exception):
    """A fact cannot be moved into a list that already holds ``MAX_FACTS``."""


_STORE_LOCK = threading.Lock()


@dataclass(frozen=True)
class MemoryFact:
    """One short long-term memory fact."""

    id: str
    text: str
    created_at: int

    def to_json(self) -> dict[str, object]:
        """Return the persisted JSON shape used by the mobile app."""
        return {
            "id": self.id,
            "text": self.text,
            "createdAt": self.created_at,
        }


@dataclass(frozen=True)
class ForgetMemoryResult:
    """Result of removing a memory fact."""

    removed: MemoryFact | None
    candidates: tuple[MemoryFact, ...]


def instance_data_root(instance_path: str | Path | None = None) -> Path:
    """Return the directory holding this app instance's memory and conversations."""
    if instance_path is not None:
        return Path(instance_path).expanduser()

    data_home = os.getenv("XDG_DATA_HOME")
    data_root = Path(data_home).expanduser() if data_home else Path.home() / ".local" / "share"
    return data_root / "reachy_mini_deeplit"


def active_memory_scope() -> str:
    """Return the memory scope of the active personality."""
    return canonical_profile_name(config.REACHY_MINI_CUSTOM_PROFILE)


def scope_file_stem(scope: str) -> str:
    """Return a file-name-safe form of a personality name (``user_personalities/x`` included)."""
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in scope.replace("/", "__"))


def memory_path_for_instance(instance_path: str | Path | None = None, scope: str | None = None) -> Path:
    """Return the memory JSON path of one personality (the active one by default) or of the household."""
    root = instance_data_root(instance_path)
    scope = canonical_profile_name(scope) if scope else active_memory_scope()
    if scope == DEFAULT_PROFILE_NAME:
        # The default personality keeps the file every personality shared before memory was split.
        return root / MEMORY_FILENAME
    if scope == HOUSEHOLD_SCOPE:
        return root / MEMORY_DIRNAME / f"{HOUSEHOLD_SCOPE}.v1.json"
    return root / MEMORY_DIRNAME / "personalities" / f"{scope_file_stem(scope)}.v1.json"


def normalize_memory_text(text: str) -> str:
    """Collapse whitespace and enforce the fact length cap."""
    normalized = " ".join(text.split()).strip()
    if len(normalized) <= MAX_FACT_CHARS:
        return normalized
    return f"{normalized[: MAX_FACT_CHARS - 3]}..."


def _make_id() -> str:
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"m_{int(time.time() * 1000)}_{suffix}"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _fact_from_json(value: object) -> MemoryFact | None:
    if not isinstance(value, Mapping):
        return None

    fact_id = value.get("id")
    text = value.get("text")
    created_at = value.get("createdAt")

    if not isinstance(fact_id, str):
        return None
    if not isinstance(text, str):
        return None
    if not isinstance(created_at, (int, float)):
        return None

    normalized = normalize_memory_text(text)
    if not normalized:
        return None

    return MemoryFact(id=fact_id, text=normalized, created_at=int(created_at))


def _read_memory_file(path: Path) -> list[MemoryFact]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning("Failed to read memory store at %s: %s", path, exc)
        return []

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        # The next write would replace it: keep it aside, so the facts can still be recovered by hand.
        kept = path.with_name(f"{path.name}.corrupt")
        logger.warning("Failed to parse memory store at %s (%s); kept it as %s", path, exc, kept)
        try:
            path.replace(kept)
        except OSError as move_exc:
            logger.warning("Could not keep the unreadable memory store aside: %s", move_exc)
        return []

    if not isinstance(parsed, Mapping):
        return []

    facts_value = parsed.get("facts")
    if not isinstance(facts_value, list):
        return []

    facts: list[MemoryFact] = []
    for item in facts_value:
        fact = _fact_from_json(item)
        if fact is not None:
            facts.append(fact)
    return facts[:MAX_FACTS]


def _write_memory_file(path: Path, facts: list[MemoryFact]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "version": SCHEMA_VERSION,
        "facts": [fact.to_json() for fact in facts[:MAX_FACTS]],
    }
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        # Facts can be about the people in the house: readable by the app's own user only.
        descriptor = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        tmp_path.replace(path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def list_memory_facts(instance_path: str | Path | None = None, scope: str | None = None) -> list[MemoryFact]:
    """Return one list's facts (the active personality's by default), newest first."""
    with _STORE_LOCK:
        return list(_read_memory_file(memory_path_for_instance(instance_path, scope)))


def add_memory_fact(instance_path: str | Path | None, text: str, scope: str | None = None) -> MemoryFact | None:
    """Store one short fact, deduplicating exact case-insensitive matches."""
    normalized = normalize_memory_text(text)
    if not normalized:
        return None

    path = memory_path_for_instance(instance_path, scope)
    with _STORE_LOCK:
        facts = _read_memory_file(path)
        existing = next((fact for fact in facts if fact.text.lower() == normalized.lower()), None)
        if existing is not None:
            return existing

        fact = MemoryFact(id=_make_id(), text=normalized, created_at=_now_ms())
        _write_memory_file(path, [fact, *facts][:MAX_FACTS])
        return fact


def forget_memory_fact(
    instance_path: str | Path | None,
    *,
    query: str | None = None,
    fact_id: str | None = None,
    scope: str | None = None,
) -> ForgetMemoryResult:
    """Remove a fact by id, or by case-insensitive substring query."""
    path = memory_path_for_instance(instance_path, scope)
    with _STORE_LOCK:
        facts = _read_memory_file(path)

        if fact_id:
            candidates = tuple(fact for fact in facts if fact.id == fact_id)
        else:
            normalized_query = normalize_memory_text(query or "").lower()
            if not normalized_query:
                return ForgetMemoryResult(removed=None, candidates=())
            candidates = tuple(fact for fact in facts if normalized_query in fact.text.lower())

        if not candidates:
            return ForgetMemoryResult(removed=None, candidates=())

        removed = candidates[0]
        _write_memory_file(path, [fact for fact in facts if fact.id != removed.id])
        return ForgetMemoryResult(removed=removed, candidates=candidates)


def clear_memory_facts(instance_path: str | Path | None = None, scope: str | None = None) -> None:
    """Remove all facts of one list (the active personality's by default)."""
    path = memory_path_for_instance(instance_path, scope)
    with _STORE_LOCK:
        _write_memory_file(path, [])


def move_memory_fact(instance_path: str | Path | None, fact_id: str, *, source: str, target: str) -> MemoryFact | None:
    """Move one fact to another list, keeping its id and date; None when it is not in ``source``.

    Raises ``MemoryListFullError`` rather than push a fact out of a full list.
    """
    source_path = memory_path_for_instance(instance_path, source)
    target_path = memory_path_for_instance(instance_path, target)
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


def format_memory_for_prompt(instance_path: str | Path | None = None) -> str:
    """Return the prompt fragment injected before the session instructions."""
    if not config.MEMORY_ENABLED:
        return ""

    household = list_memory_facts(instance_path, HOUSEHOLD_SCOPE)
    own = list_memory_facts(instance_path)
    if not household and not own:
        return ""

    budget = MEMORY_PROMPT_CHARS
    sections: list[tuple[str, list[str]]] = []
    for title, facts in (
        ("About the household and the people in it, known by every personality:", household),
        ("From your own conversations:", own),
    ):
        kept = []
        for fact in facts:  # newest first, so the budget drops the oldest
            if len(fact.text) > budget:
                break
            kept.append(f"- {fact.text}")
            budget -= len(fact.text)
        if kept:
            sections.append((title, kept))

    lines = ["Things you remember (use this context naturally, do not recite the lists verbatim):"]
    for title, bullets in sections:
        lines.append(title)
        lines.extend(bullets)
    return "\n".join(lines)


def delete_memory_list(instance_path: str | Path | None, scope: str) -> None:
    """Delete one personality's facts file, when the personality itself is deleted."""
    with _STORE_LOCK:
        memory_path_for_instance(instance_path, scope).unlink(missing_ok=True)
