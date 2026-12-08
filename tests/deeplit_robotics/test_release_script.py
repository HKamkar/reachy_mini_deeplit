"""Tests for scripts/release.py: version bumps, changelog entries, Pollen's version and the secret guard."""

import datetime
import importlib.util
from pathlib import Path

import pytest


_SPEC = importlib.util.spec_from_file_location("release", Path(__file__).parents[2] / "scripts" / "release.py")
assert _SPEC is not None and _SPEC.loader is not None
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)


@pytest.mark.parametrize(
    ("bump", "expected"),
    [("patch", "1.0.1"), ("minor", "1.1.0"), ("major", "2.0.0"), ("current", "1.0.0"), ("1.2.0", "1.2.0")],
)
def test_next_version(bump: str, expected: str) -> None:
    """Fixes, features and breaking changes move the right number; an exact version must be higher."""
    assert release.next_version("1.0.0", bump) == expected


@pytest.mark.parametrize("bump", ["0.9.0", "1.0.0", "1.0", "big"])
def test_next_version_refuses_going_back_or_nonsense(bump: str) -> None:
    """A release never reuses or lowers a version."""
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
