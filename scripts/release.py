#!/usr/bin/env python3
"""Release Reachy Mini Deeplit: checks, version, changelog, git tag, GitHub, Hugging Face Space.

    .venv/bin/python scripts/release.py patch "Fixed the summary of long conversations"
    .venv/bin/python scripts/release.py minor "Added X" "Changed Y"
    .venv/bin/python scripts/release.py 2.0.0 "..."      # an exact version
    .venv/bin/python scripts/release.py current          # the version in pyproject.toml, already in CHANGELOG.md
    .venv/bin/python scripts/release.py minor "..." --dry-run

Refuses to release from a dirty tree or another branch, when a check fails, or when a key from the
local .env would be published. The robot sees every Space upload as an update.
"""

import re
import sys
import shutil
import tomllib
import argparse
import datetime
import tempfile
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
CHANGELOG = ROOT / "CHANGELOG.md"
CHANGELOG_MARKER = "<!-- releases -->"
VERSION_LINE = re.compile(r'^version = "(\d+)\.(\d+)\.(\d+)"$', re.MULTILINE)
SECRET_ENV_NAMES = ("AZURE_OPENAI_API_KEY", "DEEPLIT_SERVICES_API_KEY", "HF_TOKEN")
# Where a release goes: GitHub (from this branch) and the robot's Hugging Face Space.
GITHUB_BRANCH = "main"
SPACE = "HKamkar/reachy_mini_deeplit"
# Pollen's versions, renamed, one commit each (scripts/update_pollen.py): what a release builds on.
POLLEN_BRANCH = "pollen"
# Pollen's own release tags (v1.0.0...) come with every fetch of their repository: ours are prefixed.
TAG_PREFIX = "deeplit-v"
# Live vision's private package, from the workspace: it goes into the private Space's upload, never into git.
VISION_REPO = Path(__file__).resolve().parents[3] / "services" / "deeplit_vision"
VISION_MODEL = "yolo26n_dynamic.onnx"
# The owner's private personalities (their words, signature moves and drawings), from the workspace: into the private
# Space's upload only (deeplit_robotics/extras.py installs them on the robot), never into git (owner, 2026-12-09).
PERSONALITIES_REPO = Path(__file__).resolve().parents[3] / "services" / "deeplit_personalities"
EXTRAS_FILES = ("profile.md", "moves.json", "avatar.webp")
# The robot downloads the whole Space to its SD card on every update and installs from that copy (Pollen's
# reachy_mini/apps/sources/local_common_venv.py: snapshot_download, then uv pip install). It needs only what builds
# the package: these development files stay on GitHub and never go to the Space or the robot (owner, 2026-12-09:
# "make sure the tests are not going to robot raspberry pie board").
SPACE_LEAVES_OUT = (
    "tests/",
    "docs/",
    "scripts/",
    "utils/",
    ".github/",
    ".impeccable/",
    ".opencode/",
    "uv.lock",
    "allurerc.mjs",
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "RELEASE.md",
    "DESIGN.md",
    "PRODUCT.md",
    "DEEPLIT_ROBOTICS.md",
)


def next_version(current: str, bump: str) -> str:
    """Return the version after ``current`` for "patch", "minor", "major", "current" or an exact X.Y.Z."""
    major, minor, patch = (int(part) for part in current.split("."))
    if bump == "current":
        return current
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "major":
        return f"{major + 1}.0.0"
    if re.fullmatch(r"\d+\.\d+\.\d+", bump) and tuple(map(int, bump.split("."))) > (major, minor, patch):
        return bump
    raise SystemExit(f"Version must be patch, minor, major, current or an X.Y.Z above {current}, not {bump!r}")


def changelog_with_entry(changelog: str, version: str, notes: list[str], upstream: str, today: datetime.date) -> str:
    """Return the changelog with this release's entry first, below the marker."""
    if CHANGELOG_MARKER not in changelog:
        raise SystemExit(f"CHANGELOG.md has no {CHANGELOG_MARKER} line to add the release under")
    bullets = "\n".join(f"- {note.strip()}" for note in notes if note.strip())
    entry = f"## {version} ({today.isoformat()})\n\nBuilt on {upstream}.\n\n{bullets}\n"
    return changelog.replace(CHANGELOG_MARKER, f"{CHANGELOG_MARKER}\n\n{entry}", 1)


def pollen_base() -> str:
    """Return the version of Pollen's app this builds on, from the tip of the pollen branch."""
    # A renamed version's last parent is Pollen's own commit.
    commit = run("git", "rev-list", "--parents", "-n", "1", POLLEN_BRANCH, capture=True).split()[-1]
    pyproject = tomllib.loads(run("git", "show", f"{POLLEN_BRANCH}:pyproject.toml", capture=True))
    return f"Pollen Robotics' Reachy Mini conversation app {pyproject['project']['version']} (commit {commit[:7]})"


def local_secrets(env_path: Path) -> list[str]:
    """Return the secret values set in the local .env, which must never be published."""
    if not env_path.is_file():
        return []
    secrets = []
    for line in env_path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() in SECRET_ENV_NAMES and len(value.strip().strip("\"'")) >= 8:
            secrets.append(value.strip().strip("\"'"))
    return secrets


def run(*command: str, capture: bool = False) -> str:
    """Run a command from the repository root; stop the release if it fails."""
    print("$", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=capture)
    if result.returncode != 0:
        if capture:
            print(result.stdout, result.stderr, sep="\n")
        raise SystemExit(f"Stopped: {' '.join(command)} failed")
    return result.stdout if capture else ""


def export_tracked_files(destination: Path, leave_out: tuple[str, ...] = ()) -> None:
    """Copy exactly the files git tracks, less `leave_out` (folders end with /).

    The working tree is clean, so they match HEAD.
    """
    names = run("git", "ls-files", "-z", capture=True).split("\0")
    for name in filter(None, names):
        if any(name.startswith(item) if item.endswith("/") else name == item for item in leave_out):
            continue
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)


def add_private_personalities(destination: Path, repo: Path = PERSONALITIES_REPO) -> list[str]:
    """Add the private personalities to an export bound for the private Space (src/.../deeplit_robotics/extras)."""
    source = repo / "personalities"
    if not source.is_dir():
        raise SystemExit(f"Stopped: the private personalities are missing under {repo}")
    target_root = destination / "src" / "reachy_mini_deeplit" / "deeplit_robotics" / "extras"
    names = []
    for folder in sorted(p for p in source.iterdir() if (p / "profile.md").is_file()):
        target = target_root / folder.name
        target.mkdir(parents=True, exist_ok=True)
        for name in EXTRAS_FILES:
            if (folder / name).is_file():
                shutil.copy2(folder / name, target / name)
        names.append(folder.name)
    return names


def check_robot_upload(export: Path) -> None:
    """Stop when a test, or nothing to build the app from, would go to the robot."""
    tests = [
        path
        for path in export.rglob("*")
        if path.is_file() and (path.name.startswith("test_") or "tests" in path.parts)
    ]
    if tests:
        raise SystemExit(
            f"Stopped: tests would go to the robot: {tests[0].relative_to(export)}; nothing was published"
        )
    for needed in ("pyproject.toml", "setup.py", "README.md", "src/reachy_mini_deeplit/main.py", "profiles"):
        if not (export / needed).exists():
            raise SystemExit(f"Stopped: {needed} is missing from the robot's upload; nothing was published")


def add_private_vision(destination: Path, vision_repo: Path = VISION_REPO) -> None:
    """Add Live vision's package and model to an export bound for the private Space (src/deeplit_vision)."""
    package, model = vision_repo / "src" / "deeplit_vision", vision_repo / "models" / VISION_MODEL
    if not package.is_dir() or not model.is_file():
        raise SystemExit(f"Stopped: Live vision's package or model is missing under {vision_repo}")
    target = destination / "src" / "deeplit_vision"
    shutil.copytree(package, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (target / "models").mkdir(exist_ok=True)
    shutil.copy2(model, target / "models" / VISION_MODEL)


def main() -> None:
    """Release a new version."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bump", help="patch, minor, major, current, or an exact X.Y.Z")
    parser.add_argument("notes", nargs="*", help="one changelog line per argument")
    parser.add_argument("--dry-run", action="store_true", help="run the checks and show the release, change nothing")
    args = parser.parse_args()

    current = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]
    version = next_version(current, args.bump)
    if args.bump != "current" and not args.notes:
        raise SystemExit("Say what changed: one or more changelog lines after the version")
    if args.bump == "current" and f"## {version} " not in CHANGELOG.read_text(encoding="utf-8"):
        raise SystemExit(f"CHANGELOG.md has no entry for {version}")

    if run("git", "status", "--porcelain", capture=True).strip():
        raise SystemExit("Commit or stash your changes first: the release must be exactly what git holds")
    branch = run("git", "branch", "--show-current", capture=True).strip()
    if branch != GITHUB_BRANCH:
        raise SystemExit(f"Release from {GITHUB_BRANCH}, not {branch}")
    tag = f"{TAG_PREFIX}{version}"
    if run("git", "tag", "--list", tag, capture=True).strip():
        raise SystemExit(f"{tag} is already released")

    from huggingface_hub import HfApi

    api = HfApi()
    print(f"Hugging Face login: {api.whoami()['name']}")

    uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
    run(sys.executable, "-m", "ruff", "check", ".")
    run(sys.executable, "-m", "ruff", "format", "--check", ".")
    run(sys.executable, "-m", "mypy")
    run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")  # the testpaths in pyproject.toml
    run(uv, "lock", "--check")

    today = datetime.date.today()
    upstream = pollen_base()
    if args.dry_run:
        print(f"\nDry run: would release {version} to GitHub ({GITHUB_BRANCH}) and {SPACE}")
        if args.bump != "current":
            print(changelog_with_entry(CHANGELOG_MARKER, version, args.notes, upstream, today))
        return

    if version != current:
        PYPROJECT.write_text(VERSION_LINE.sub(f'version = "{version}"', PYPROJECT.read_text(encoding="utf-8"), 1))
        CHANGELOG.write_text(
            changelog_with_entry(CHANGELOG.read_text(encoding="utf-8"), version, args.notes, upstream, today)
        )
        run(uv, "lock")
        run("git", "add", "pyproject.toml", "uv.lock", "CHANGELOG.md")
        run("git", "commit", "-m", f"release: {version}")
    run("git", "tag", "-a", tag, "-m", f"Reachy Mini Deeplit {version}")

    with tempfile.TemporaryDirectory() as folder:
        export = Path(folder)
        export_tracked_files(export, SPACE_LEAVES_OUT)
        add_private_vision(export)
        add_private_personalities(export)
        check_robot_upload(export)
        secrets = local_secrets(ROOT / ".env")
        for path in export.rglob("*"):
            if path.name == ".env" or (
                path.is_file() and any(secret in path.read_text(errors="ignore") for secret in secrets)
            ):
                raise SystemExit(f"Stopped: {path.relative_to(export)} holds a secret; nothing was published")

        run("git", "push", "origin", GITHUB_BRANCH)
        run("git", "push", "origin", tag)
        # A static Space: the robot installs from its files; the default Gradio SDK would need a paid plan.
        api.create_repo(SPACE, repo_type="space", space_sdk="static", private=True, exist_ok=True)
        commit = api.upload_folder(
            repo_id=SPACE,
            repo_type="space",
            folder_path=export,
            commit_message=f"Reachy Mini Deeplit {version}",
            delete_patterns=["*", "**/*"],
        )

    print(f"\nReleased Reachy Mini Deeplit {version}")
    print(f"  git tag:  {tag}")
    print(f"  Space:    {commit.commit_url}")
    print("  Reachy Mini Control now offers it as an update.")


if __name__ == "__main__":
    main()
