"""Each personality's saved conversation: its recent turns and a summary of older ones.

A personality's session replays its summary and last turns when it opens, so it carries on
after a switch or an app restart. Turns live in ``conversations/<personality>.jsonl`` until
they are folded into ``conversations/<personality>.summary.json``; both stay on the robot,
readable by their owner only.
"""

import os
import json
import time
import logging
import threading
from typing import Literal
from pathlib import Path
from dataclasses import asdict, dataclass

from reachy_mini_deeplit.memory import scope_file_stem, instance_data_root, active_memory_scope


logger = logging.getLogger(__name__)

CONVERSATIONS_DIRNAME = "conversations"
# Replayed word for word when a session opens: the last turns, up to this many and this much text
# (about 1,000 tokens), so a small deployment's tokens per minute are not spent on history.
KEEP_TURNS = 30
REPLAY_CHARS = 4_000
# Older turns are folded into the summary once this many wait, so a summary request is not made per turn.
FOLD_MIN_TURNS = 10
FOLD_AT = KEEP_TURNS + FOLD_MIN_TURNS
# At most this much transcript per summary request; a long backlog is folded over several requests.
FOLD_BATCH_CHARS = 6_000
MAX_TURN_CHARS = 600
MAX_SUMMARY_CHARS = 3_000

TurnRole = Literal["user", "assistant"]

_STORE_LOCK = threading.Lock()


@dataclass(frozen=True)
class Turn:
    """One finished utterance: what the user said or what the personality answered."""

    role: TurnRole
    text: str
    at: int  # ms since the epoch, when the utterance began: transcripts can arrive out of order


def _paths(instance_path: str | Path | None, scope: str | None) -> tuple[Path, Path]:
    directory = instance_data_root(instance_path) / CONVERSATIONS_DIRNAME
    stem = scope_file_stem(scope or active_memory_scope())
    return directory / f"{stem}.jsonl", directory / f"{stem}.summary.json"


def _write_private(path: Path, text: str) -> None:
    """Replace a file atomically, readable by its owner only from the moment it exists."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    temporary.replace(path)


def _read_turns_unlocked(path: Path) -> list[Turn]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning("Failed to read conversation at %s: %s", path, exc)
        return []
    turns: list[Turn] = []
    for line in lines:
        try:
            value = json.loads(line)
            role, text, at = value["role"], value["text"], value["at"]
        except (json.JSONDecodeError, KeyError, TypeError):
            logger.warning("Skipping an unreadable line in %s", path)
            continue
        if role in ("user", "assistant") and isinstance(text, str) and text and isinstance(at, int):
            turns.append(Turn(role=role, text=text, at=at))
    return sorted(turns, key=lambda turn: turn.at)


def _split_recent(turns: list[Turn]) -> tuple[list[Turn], list[Turn]]:
    """Split saved turns into the older ones and the ones a new session replays."""
    kept = 0
    chars = 0
    for turn in reversed(turns):
        if kept == KEEP_TURNS or (kept and chars + len(turn.text) > REPLAY_CHARS):
            break
        kept += 1
        chars += len(turn.text)
    return turns[: len(turns) - kept], turns[len(turns) - kept :]


def append_turn(instance_path: str | Path | None, scope: str | None, role: TurnRole, text: str, at: int) -> None:
    """Save one finished utterance of a personality's conversation."""
    text = " ".join(text.split())[:MAX_TURN_CHARS]
    if not text:
        return
    turns_path, _ = _paths(instance_path, scope)
    line = json.dumps(asdict(Turn(role=role, text=text, at=at)), ensure_ascii=False) + "\n"
    with _STORE_LOCK:
        turns_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(turns_path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "r+b") as handle:
            # A line cut short by a power loss must not swallow this one.
            size = handle.seek(0, os.SEEK_END)
            if size:
                handle.seek(size - 1)
                if handle.read(1) != b"\n":
                    line = "\n" + line
            handle.write(line.encode("utf-8"))


def recent_turns(instance_path: str | Path | None, scope: str | None) -> list[Turn]:
    """Return the turns a new session replays: the last ``KEEP_TURNS``, within ``REPLAY_CHARS``, oldest first."""
    turns_path, _ = _paths(instance_path, scope)
    with _STORE_LOCK:
        return _split_recent(_read_turns_unlocked(turns_path))[1]


def saved_turns(instance_path: str | Path | None, scope: str | None) -> list[Turn]:
    """Return every turn saved word for word (not yet folded into the summary), oldest first."""
    turns_path, _ = _paths(instance_path, scope)
    with _STORE_LOCK:
        return _read_turns_unlocked(turns_path)


def count_turns(instance_path: str | Path | None, scope: str | None) -> int:
    """Return how many turns are saved word for word."""
    return len(saved_turns(instance_path, scope))


def read_summary(instance_path: str | Path | None, scope: str | None) -> str:
    """Return the summary of a personality's older conversation, or ""."""
    _, summary_path = _paths(instance_path, scope)
    try:
        value = json.loads(summary_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read conversation summary at %s: %s", summary_path, exc)
        return ""
    summary = value.get("summary") if isinstance(value, dict) else None
    return summary.strip() if isinstance(summary, str) else ""


def turns_to_fold(instance_path: str | Path | None, scope: str | None) -> list[Turn]:
    """Return the next batch of turns to fold into the summary, oldest first, or [].

    Only turns no session replays any more are folded, once ``FOLD_MIN_TURNS`` of them wait or
    they reach ``FOLD_BATCH_CHARS``; a batch never exceeds ``FOLD_BATCH_CHARS``.
    """
    turns_path, _ = _paths(instance_path, scope)
    with _STORE_LOCK:
        older, _ = _split_recent(_read_turns_unlocked(turns_path))
    if len(older) < FOLD_MIN_TURNS and sum(len(turn.text) for turn in older) < FOLD_BATCH_CHARS:
        return []
    batch: list[Turn] = []
    chars = 0
    for turn in older:
        if batch and chars + len(turn.text) > FOLD_BATCH_CHARS:
            break
        batch.append(turn)
        chars += len(turn.text)
    return batch


def save_folded_summary(instance_path: str | Path | None, scope: str | None, summary: str, folded: list[Turn]) -> bool:
    """Store the new summary and drop the turns it covers; turns saved meanwhile are kept.

    Does nothing, and returns False, when those turns are no longer saved: the conversation was
    forgotten, or another fold took them, while this summary was being written.
    """
    turns_path, summary_path = _paths(instance_path, scope)
    folded_set = set(folded)
    with _STORE_LOCK:
        turns = _read_turns_unlocked(turns_path)
        if not folded_set or not folded_set.issubset(turns):
            return False
        _write_private(
            summary_path,
            json.dumps(
                {"summary": summary.strip()[:MAX_SUMMARY_CHARS], "updated_at": int(time.time() * 1000)},
                ensure_ascii=False,
            )
            + "\n",
        )
        remaining = [turn for turn in turns if turn not in folded_set]
        _write_private(turns_path, "".join(json.dumps(asdict(turn), ensure_ascii=False) + "\n" for turn in remaining))
        return True


def forget_conversation(instance_path: str | Path | None, scope: str | None) -> None:
    """Delete a personality's saved turns and summary."""
    with _STORE_LOCK:
        for path in _paths(instance_path, scope):
            path.unlink(missing_ok=True)
