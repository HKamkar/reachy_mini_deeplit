"""Tests for each personality's saved conversation."""

import os
import stat
from pathlib import Path

import pytest

from reachy_mini_deeplit.deeplit_robotics import conversation_store as store


def test_turns_come_back_in_the_order_they_were_spoken(tmp_path: Path) -> None:
    """A user transcript that arrives after the reply still sits before it."""
    store.append_turn(tmp_path, "queen_antennette", "assistant", "We are pleased.", at=2_000)
    store.append_turn(tmp_path, "queen_antennette", "user", "Hello, Your Majesty", at=1_000)

    turns = store.recent_turns(tmp_path, "queen_antennette")

    assert [(turn.role, turn.text) for turn in turns] == [
        ("user", "Hello, Your Majesty"),
        ("assistant", "We are pleased."),
    ]


def test_each_personality_keeps_its_own_conversation(tmp_path: Path) -> None:
    """Captain Circuit never sees what was said to Queen Antennette."""
    store.append_turn(tmp_path, "queen_antennette", "user", "A royal secret", at=1)
    store.append_turn(tmp_path, "user_personalities/captain", "user", "Ahoy", at=2)

    assert [turn.text for turn in store.recent_turns(tmp_path, "user_personalities/captain")] == ["Ahoy"]
    assert store.count_turns(tmp_path, "default") == 0


def test_only_the_last_turns_are_replayed(tmp_path: Path) -> None:
    """A session gets the last KEEP_TURNS turns, word for word."""
    for index in range(store.KEEP_TURNS + 5):
        store.append_turn(tmp_path, "default", "user", f"turn {index}", at=index)

    turns = store.recent_turns(tmp_path, "default")

    assert len(turns) == store.KEEP_TURNS
    assert turns[0].text == "turn 5"


def test_older_turns_are_folded_into_the_summary_once_enough_are_saved(tmp_path: Path) -> None:
    """Below FOLD_AT nothing is folded; above it, everything but the last KEEP_TURNS is."""
    for index in range(store.FOLD_AT - 1):
        store.append_turn(tmp_path, "default", "user", f"turn {index}", at=index)
    assert store.turns_to_fold(tmp_path, "default") == []

    store.append_turn(tmp_path, "default", "assistant", "turn 39", at=store.FOLD_AT - 1)
    folded = store.turns_to_fold(tmp_path, "default")
    assert len(folded) == store.FOLD_AT - store.KEEP_TURNS

    # A turn saved while the summary was being written is kept.
    store.append_turn(tmp_path, "default", "user", "said meanwhile", at=1_000)
    store.save_folded_summary(tmp_path, "default", "They talked about turns 0 to 9.", folded)

    assert store.read_summary(tmp_path, "default") == "They talked about turns 0 to 9."
    assert store.count_turns(tmp_path, "default") == store.KEEP_TURNS + 1
    assert store.recent_turns(tmp_path, "default")[-1].text == "said meanwhile"


def test_forgetting_deletes_turns_and_summary(tmp_path: Path) -> None:
    """Forget conversation leaves nothing of it behind."""
    store.append_turn(tmp_path, "default", "user", "hello", at=1)
    store.save_folded_summary(tmp_path, "default", "A greeting.", [])

    store.forget_conversation(tmp_path, "default")

    assert store.recent_turns(tmp_path, "default") == []
    assert store.read_summary(tmp_path, "default") == ""


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX-only")
def test_conversation_files_are_readable_by_their_owner_only(tmp_path: Path) -> None:
    """Conversations in a living room are private to the robot."""
    store.append_turn(tmp_path, "default", "user", "hello", at=1)
    store.save_folded_summary(tmp_path, "default", "A greeting.", [])

    for path in (tmp_path / store.CONVERSATIONS_DIRNAME).iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name


def test_a_long_turn_is_capped_to_keep_replays_small(tmp_path: Path) -> None:
    """Thirty replayed turns must stay within a small deployment's tokens per minute."""
    store.append_turn(tmp_path, "default", "user", "word " * 1_000, at=1)

    assert len(store.recent_turns(tmp_path, "default")[0].text) == store.MAX_TURN_CHARS


def test_a_summary_written_after_a_forget_is_dropped(tmp_path: Path) -> None:
    """Forget conversation during a summary request: the summary of the forgotten turns never lands."""
    for index in range(store.FOLD_AT):
        store.append_turn(tmp_path, "default", "user", f"turn {index}", at=index)
    folded = store.turns_to_fold(tmp_path, "default")

    store.forget_conversation(tmp_path, "default")

    assert store.save_folded_summary(tmp_path, "default", "What was forgotten.", folded) is False
    assert store.read_summary(tmp_path, "default") == ""
    assert store.count_turns(tmp_path, "default") == 0


def test_a_long_backlog_is_folded_in_batches_of_bounded_size(tmp_path: Path) -> None:
    """Hundreds of turns are summarized a few thousand characters at a time, oldest first."""
    for index in range(500):
        store.append_turn(tmp_path, "default", "user", f"{index:03d} " + "x" * 500, at=index)

    batch = store.turns_to_fold(tmp_path, "default")

    assert 0 < sum(len(turn.text) for turn in batch) <= store.FOLD_BATCH_CHARS
    assert batch[0].text.startswith("000")


def test_replay_stays_within_its_character_budget(tmp_path: Path) -> None:
    """Thirty long turns would cost too much at every session start; the newest within the budget are kept."""
    for index in range(store.KEEP_TURNS):
        store.append_turn(tmp_path, "default", "user", f"{index:02d} " + "y" * 590, at=index)

    turns = store.recent_turns(tmp_path, "default")

    assert sum(len(turn.text) for turn in turns) <= store.REPLAY_CHARS
    assert turns[-1].text.startswith(f"{store.KEEP_TURNS - 1:02d}")


def test_a_line_cut_short_does_not_swallow_the_next_turn(tmp_path: Path) -> None:
    """After a power loss mid-write, the next turn still starts on its own line."""
    store.append_turn(tmp_path, "default", "user", "first", at=1)
    turns_path = tmp_path / store.CONVERSATIONS_DIRNAME / "default.jsonl"
    with turns_path.open("a", encoding="utf-8") as handle:
        handle.write('{"role": "user", "text": "cut')

    store.append_turn(tmp_path, "default", "assistant", "second", at=3)

    assert [turn.text for turn in store.recent_turns(tmp_path, "default")] == ["first", "second"]
