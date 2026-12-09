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


def test_forgetting_deletes_turns_and_summary_and_drops_a_summary_written_after(tmp_path: Path) -> None:
    """Forget conversation leaves nothing behind, even a summary of the forgotten turns that lands later."""
    store.append_turn(tmp_path, "default", "user", "hello", at=1)
    store.save_folded_summary(tmp_path, "default", "A greeting.", [])

    store.forget_conversation(tmp_path, "default")

    assert store.recent_turns(tmp_path, "default") == []
    assert store.read_summary(tmp_path, "default") == ""

    for index in range(store.FOLD_AT):
        store.append_turn(tmp_path, "default", "user", f"turn {index}", at=index)
    folded = store.turns_to_fold(tmp_path, "default")

    store.forget_conversation(tmp_path, "default")

    assert store.save_folded_summary(tmp_path, "default", "What was forgotten.", folded) is False
    assert store.read_summary(tmp_path, "default") == ""
    assert store.count_turns(tmp_path, "default") == 0


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX-only")
def test_conversation_files_are_readable_by_their_owner_only(tmp_path: Path) -> None:
    """Conversations in a living room are private to the robot."""
    store.append_turn(tmp_path, "default", "user", "hello", at=1)
    store.save_folded_summary(tmp_path, "default", "A greeting.", [])

    for path in (tmp_path / store.CONVERSATIONS_DIRNAME).iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name
