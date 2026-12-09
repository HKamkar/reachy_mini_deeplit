"""Tests for scripts/release.py: version bumps, changelog entries, Pollen's version and the secret guard."""

import datetime
import importlib.util
from pathlib import Path

import pytest


_SPEC = importlib.util.spec_from_file_location("release", Path(__file__).parents[2] / "scripts" / "release.py")
assert _SPEC is not None and _SPEC.loader is not None
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)


def test_next_version_moves_the_right_number_and_never_goes_back() -> None:
    """Fixes, features and breaking changes move the right number; an exact version must be higher."""
    for bump, expected in (
        ("patch", "1.0.1"),
        ("minor", "1.1.0"),
        ("major", "2.0.0"),
        ("current", "1.0.0"),
        ("1.2.0", "1.2.0"),
    ):
        assert release.next_version("1.0.0", bump) == expected, bump
    for bump in ("0.9.0", "1.0.0", "1.0", "big"):  # a release never reuses or lowers a version
        with pytest.raises(SystemExit):
            release.next_version("1.0.0", bump)


def test_changelog_entry_goes_first_with_its_base() -> None:
    """The newest release sits right under the marker and says what it builds on."""
    changelog = "# Changelog\n\n<!-- releases -->\n\n## 1.0.0 (2026-12-06)\n"

    updated = release.changelog_with_entry(
        changelog, "1.1.0", ["Added X", " "], "Pollen 1.3.0", datetime.date(2026, 12, 24)
    )

    assert updated.index("## 1.1.0 (2026-12-24)") < updated.index("## 1.0.0")
    assert "Built on Pollen 1.3.0.\n\n- Added X\n" in updated


def test_local_secrets_are_read_from_the_env_file(tmp_path: Path) -> None:
    """The Azure and services keys and a Hugging Face token are what the export is scanned for."""
    env = tmp_path / ".env"
    env.write_text(
        'AZURE_OPENAI_API_KEY="abcdefgh12345"\nHF_TOKEN=\nAZURE_OPENAI_ENDPOINT=https://x\n'
        "DEEPLIT_SERVICES_URL=https://services.example.net\nDEEPLIT_SERVICES_API_KEY=services-secret-1234\n"
    )

    assert release.local_secrets(env) == ["abcdefgh12345", "services-secret-1234"]
    assert release.local_secrets(tmp_path / "missing") == []


def test_the_release_names_pollens_version_from_the_pollen_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pollen's commit is the last parent of the pollen branch's tip; its version is in that tree's pyproject."""
    answers = {
        ("git", "rev-list", "--parents", "-n", "1", "pollen"): "563cf06b6d52 46482a3a768c\n",
        ("git", "show", "pollen:pyproject.toml"): '[project]\nname = "reachy_mini_deeplit"\nversion = "1.3.0"\n',
    }
    monkeypatch.setattr(release, "run", lambda *command, capture=False: answers[command])

    assert release.pollen_base() == "Pollen Robotics' Reachy Mini conversation app 1.3.0 (commit 46482a3)"


def test_private_vision_goes_into_the_space_upload_only(tmp_path: Path) -> None:
    """The release adds Live vision's package and model to the export, without caches; missing, it stops."""
    repo = tmp_path / "deeplit_vision"
    (repo / "src" / "deeplit_vision" / "__pycache__").mkdir(parents=True)
    (repo / "src" / "deeplit_vision" / "vision.py").write_text("x = 1\n")
    (repo / "src" / "deeplit_vision" / "__pycache__" / "vision.cpython-312.pyc").write_bytes(b"\0")
    (repo / "models").mkdir()
    (repo / "models" / release.VISION_MODEL).write_bytes(b"onnx")
    export = tmp_path / "export"
    export.mkdir()

    release.add_private_vision(export, repo)

    package = export / "src" / "deeplit_vision"
    assert (package / "vision.py").read_text() == "x = 1\n"
    assert (package / "models" / release.VISION_MODEL).read_bytes() == b"onnx"
    assert not (package / "__pycache__").exists()
    with pytest.raises(SystemExit):
        release.add_private_vision(tmp_path / "other", tmp_path / "nowhere")


def test_tests_and_development_files_never_go_to_the_robot(tmp_path: Path) -> None:
    """The robot downloads the whole Space on every update: only what builds the app goes there, or the release stops."""
    release.export_tracked_files(tmp_path, release.SPACE_LEAVES_OUT)
    assert not (tmp_path / "tests").exists()
    assert not [path for path in tmp_path.rglob("test_*") if path.is_file()]
    for gone in ("docs", "scripts", ".github", "uv.lock", "AGENTS.md"):
        assert not (tmp_path / gone).exists(), gone
    for kept in (
        "pyproject.toml",
        "setup.py",
        "MANIFEST.in",
        "README.md",
        "LICENSE",
        "src/reachy_mini_deeplit/main.py",
    ):
        assert (tmp_path / kept).is_file(), kept
    assert list((tmp_path / "profiles").glob("*/profile.md"))
    release.check_robot_upload(tmp_path)

    # A test file in the robot's upload stops the release before anything is published.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("x")
    with pytest.raises(SystemExit, match="tests would go to the robot"):
        release.check_robot_upload(tmp_path)


def test_private_personalities_go_into_the_space_upload_only(tmp_path: Path) -> None:
    """Each personality's profile, moves and picture land in the upload's extras; a missing repo stops the release."""
    repo = tmp_path / "personalities_repo"
    (repo / "personalities" / "hero").mkdir(parents=True)
    for name in ("profile.md", "moves.json", "avatar.webp", "avatar.svg"):
        (repo / "personalities" / "hero" / name).write_text(name)
    export = tmp_path / "export"
    assert release.add_private_personalities(export, repo) == ["hero"]
    landed = export / "src" / "reachy_mini_deeplit" / "deeplit_robotics" / "extras" / "hero"
    assert sorted(p.name for p in landed.iterdir()) == ["avatar.webp", "moves.json", "profile.md"]
    with pytest.raises(SystemExit, match="private personalities are missing"):
        release.add_private_personalities(export, tmp_path / "nowhere")
