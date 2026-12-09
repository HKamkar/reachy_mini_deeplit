"""Signature moves (safety first) and the privately bundled personalities that carry them."""

import json
import math
import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from reachy_mini_deeplit.deeplit_robotics import extras, signature_moves
from reachy_mini_deeplit.deeplit_robotics.signature_moves import REST, KeyframeMove, parse, problems


PRIVATE = Path(__file__).resolve().parents[4] / "services" / "deeplit_personalities" / "personalities"


def _move(*keyframes: dict, name: str = "test") -> dict:
    return {"name": name, "description": "A test move.", "keyframes": list(keyframes)}


SAFE = _move({"at": 0}, {"at": 1.0, "yaw": 20, "antennas": [0, 0]}, {"at": 2.0})


@pytest.mark.skipif(not PRIVATE.is_dir(), reason="the private personalities are not in this checkout")
def test_every_private_move_is_safe_and_every_private_personality_loads() -> None:
    """The owner's private personalities: each parses, has its picture, and every move passes every safety check."""
    from reachy_mini_deeplit.config import HF_AVAILABLE_VOICES
    from reachy_mini_deeplit.profile_store import read_profile_from_directory

    folders = sorted(p for p in PRIVATE.iterdir() if (p / "profile.md").is_file())
    assert folders
    for folder in folders:
        profile = read_profile_from_directory(f"user_personalities/{folder.name}", folder)
        assert profile.voice in HF_AVAILABLE_VOICES, folder.name
        assert "signature_move" in profile.default_tools, folder.name
        assert (folder / "avatar.webp").stat().st_size < 10_000, folder.name
        moves = json.loads((folder / "moves.json").read_text())["moves"]
        assert moves, folder.name
        for raw in moves:
            assert problems(parse(raw)) == [], f"{folder.name}/{raw['name']}"
        assert len(signature_moves.load_moves(folder)) == len(moves), folder.name


def test_unsafe_moves_are_refused(tmp_path: Path) -> None:
    """Past a limit, too fast, too sharp, not ending at rest, or a head motor near its end: the move never loads."""
    assert problems(parse(SAFE)) == []
    unsafe = {
        "pitch": _move({"at": 0}, {"at": 1.5, "pitch": 35}, {"at": 3}),
        "yaw minus body": _move({"at": 0}, {"at": 1.5, "yaw": 50, "body": -20}, {"at": 3}),
        "faster": _move({"at": 0}, {"at": 0.3, "yaw": 40}, {"at": 1}),
        "accelerates": _move({"at": 0}, {"at": 0.28, "pitch": 8}, {"at": 0.56}),  # slow enough, too sharp
        "rest": _move({"at": 0}, {"at": 1, "yaw": 10}),
        "motor": _move({"at": 0}, {"at": 2, "yaw": 30, "pitch": 15, "roll": 10, "z": 10}, {"at": 4}),
    }
    for expected, raw in unsafe.items():
        found = problems(parse(raw))
        assert any(expected in item for item in found), (expected, found)
    (tmp_path / "moves.json").write_text(
        json.dumps({"version": 1, "moves": [SAFE, {**unsafe["faster"], "name": "bad"}]})
    )
    assert list(signature_moves.load_moves(tmp_path)) == ["test"]


def test_a_move_eases_from_where_the_robot_is_and_ends_at_rest() -> None:
    """No jump at the start (the head may be anywhere), small steps throughout, and rest at the end."""
    from reachy_mini.utils import create_head_pose

    start = create_head_pose(0, 0, 0, 0, 10, 35, degrees=True)
    move = KeyframeMove(parse(SAFE), start, np.radians([-30, 30]), math.radians(5))
    first_head, first_antennas, first_body = move.evaluate(0.0)
    assert np.allclose(first_head, start, atol=1e-6)
    assert np.allclose(first_antennas, np.radians([-30, 30])) and math.isclose(first_body, math.radians(5))
    previous = first_head
    for t in np.arange(0.01, move.duration + 0.01, 0.01):
        head, _, _ = move.evaluate(float(t))
        step = math.degrees(math.acos(min(1.0, (np.trace(previous[:3, :3].T @ head[:3, :3]) - 1) / 2)))
        assert step < 1.2, f"{step:.2f} deg in 10 ms at {t:.2f} s"
        previous = head
    end_head, end_antennas, end_body = move.evaluate(move.duration)
    assert np.allclose(end_head, create_head_pose(0, 0, 0, 0, 0, 0, degrees=True), atol=1e-6)
    assert np.allclose(end_antennas, np.radians([REST.left, REST.right])) and end_body == 0


def test_the_tool_offers_and_plays_only_the_active_personalitys_moves(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The spec lists this personality's safe moves; a call queues one from the robot's current pose."""
    (tmp_path / "moves.json").write_text(json.dumps({"version": 1, "moves": [{**SAFE, "say": "Ta-da!"}]}))
    monkeypatch.setattr(signature_moves.config, "resolve_profile_dir", lambda _profile: tmp_path)
    tool = signature_moves.SignatureMove()
    assert tool.spec()["parameters"]["properties"]["move"]["enum"] == ["test"]
    assert 'say "Ta-da!"' in tool.spec()["description"]
    deps = MagicMock()
    deps.reachy_mini.get_current_head_pose.return_value = np.eye(4)
    deps.reachy_mini.get_current_joint_positions.return_value = (np.zeros(7), np.zeros(2))
    assert asyncio.run(tool(deps, move="test")) == {"status": "playing", "move": "test", "say": "Ta-da!"}
    queued = deps.movement_manager.queue_move.call_args.args[0]
    assert isinstance(queued, KeyframeMove) and queued.spec.name == "test"
    assert "error" in asyncio.run(tool(deps, move="dance"))


def test_bundled_personalities_install_once_and_the_owner_stays_in_charge(tmp_path: Path) -> None:
    """Installed once; deleted stays deleted; an unedited one updates whole, an edited one keeps the owner's words."""
    source, instance = tmp_path / "extras", tmp_path / "instance"
    (source / "hero").mkdir(parents=True)
    (source / "hero" / "profile.md").write_text("v1")
    (source / "hero" / "moves.json").write_text("m1")
    (instance / "user_personalities" / "mine").mkdir(parents=True)
    (instance / "user_personalities" / "mine" / "profile.md").write_text("the owner's")
    (source / "mine").mkdir()
    (source / "mine" / "profile.md").write_text("bundled")
    target = instance / "user_personalities" / "hero"

    assert extras.install_extras(instance, source) == ["hero"]
    assert (target / "profile.md").read_text() == "v1"
    assert (instance / "user_personalities" / "mine" / "profile.md").read_text() == "the owner's"
    assert extras.install_extras(instance, source) == []

    (source / "hero" / "profile.md").write_text("v2")
    assert extras.install_extras(instance, source) == ["hero"] and (target / "profile.md").read_text() == "v2"

    (target / "profile.md").write_text("edited")
    (source / "hero" / "profile.md").write_text("v3")
    (source / "hero" / "moves.json").write_text("m3")
    extras.install_extras(instance, source)
    assert (target / "profile.md").read_text() == "edited" and (target / "moves.json").read_text() == "m3"
    (source / "hero" / "moves.json").write_text("m4")
    extras.install_extras(instance, source)
    assert (target / "profile.md").read_text() == "edited"

    for path in target.iterdir():
        path.unlink()
    target.rmdir()
    (source / "hero" / "profile.md").write_text("v5")
    assert extras.install_extras(instance, source) == [] and not target.exists()
