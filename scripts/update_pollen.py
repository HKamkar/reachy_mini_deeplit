#!/usr/bin/env python3
"""Bring a new version of Pollen's conversation app into Reachy Mini Deeplit.

    .venv/bin/python scripts/update_pollen.py              # Pollen's main
    .venv/bin/python scripts/update_pollen.py v1.4.0       # a tag or branch of Pollen's repository

Robot apps share one Python environment, so this app needs its own package name: Pollen's
`reachy_mini_conversation_app` becomes `reachy_mini_deeplit`. The rename is done here, by script, on the local branch
`pollen`: each commit there is one of Pollen's versions, renamed. Merging that branch into main then shows only what
Pollen changed against what Deeplit Robotics changed; the rename itself never conflicts. Deeplit Robotics' own code
lives in its own folders (deeplit_robotics), and Pollen's files carry only small hooks to it.

The first run records Pollen's version that main is built on (the merge base with Pollen) as merged, then updates.
After a merge with conflicts: resolve them, run the checks (scripts/release.py --dry-run), commit.
"""

import re
import sys
import shutil
import argparse
import tempfile
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRANCH = "pollen"
REMOTE = "upstream"
# Pollen's names -> ours. Links to Pollen's own repository and Space keep Pollen's name.
RENAMES = [
    (re.compile(r"(?<!pollen-robotics/)reachy_mini_conversation_app"), "reachy_mini_deeplit"),
    (re.compile(r"(?<!pollen-robotics/)reachy-mini-conversation-app"), "reachy-mini-deeplit"),
    (re.compile(r"reachy_talk_data"), "reachy_mini_deeplit_data"),
]
MOVES = [
    ("src/reachy_mini_conversation_app", "src/reachy_mini_deeplit"),
    ("src/reachy_talk_data", "src/reachy_mini_deeplit_data"),
]


def git(*args: str, cwd: Path = ROOT, check: bool = True) -> str:
    """Run git and return its output."""
    result = subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)
    return result.stdout.strip()


def rename(checkout: Path) -> None:
    """Rename Pollen's package in a checkout, then format it as the release checks expect."""
    for old, new in MOVES:
        if (checkout / old).exists():
            git("mv", old, new, cwd=checkout)
    for name in git("ls-files", "-z", cwd=checkout).split("\0"):
        path = checkout / name
        if not name or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        renamed = text
        for pattern, replacement in RENAMES:
            renamed = pattern.sub(replacement, renamed)
        if renamed != text:
            path.write_text(renamed, encoding="utf-8")
    # Shorter names make some wrapped lines fit on one: format with Pollen's own settings.
    subprocess.run([sys.executable, "-m", "ruff", "format", "-q", "."], cwd=checkout, check=True)


def renamed_commit(pollen_commit: str, parent: str | None) -> str:
    """Commit Pollen's version, renamed; its parents are the previous renamed version and Pollen's own commit."""
    with tempfile.TemporaryDirectory() as tmp:
        checkout = Path(tmp) / "pollen"
        git("worktree", "add", "--detach", str(checkout), pollen_commit)
        try:
            rename(checkout)
            git("add", "-A", cwd=checkout)
            tree = git("write-tree", cwd=checkout)
        finally:
            git("worktree", "remove", "--force", str(checkout))
    parents = ["-p", parent] if parent else []
    message = f"Pollen {git('rev-parse', '--short', pollen_commit)}, renamed for Reachy Mini Deeplit"
    return git("commit-tree", tree, *parents, "-p", pollen_commit, "-m", message)


def pollen_of(renamed: str) -> str:
    """Pollen's own commit behind a commit of the pollen branch: its last parent."""
    return git("rev-list", "--parents", "-n", "1", renamed).split()[-1]


def main() -> None:
    """Rename Pollen's version onto the pollen branch and merge it into main."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ref", nargs="?", default=f"{REMOTE}/main", help="Pollen's version (default: their main)")
    parser.add_argument("--no-fetch", action="store_true", help="do not fetch Pollen's repository first")
    args = parser.parse_args()

    if git("status", "--porcelain", "--untracked-files=no") or git("branch", "--show-current") != "main":
        sys.exit("Run from a clean main branch.")
    if not args.no_fetch:
        git("fetch", "--quiet", REMOTE)
    target = git("rev-parse", f"{args.ref}^{{commit}}")

    tip = git("rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}", check=False) or None
    if tip is None:
        base = git("merge-base", "HEAD", target)
        tip = renamed_commit(base, None)
        git("branch", BRANCH, tip)
        git("merge", "--quiet", "-s", "ours", BRANCH, "-m", f"Record Pollen {base[:7]}, renamed, as the base of main")
        print(f"Recorded Pollen {base[:7]} as the base of main (branch {BRANCH}).")

    if pollen_of(tip) == target:
        print(f"Already on Pollen {target[:7]}.")
        return
    tip = renamed_commit(target, tip)
    git("branch", "-f", BRANCH, tip)
    merged = (
        subprocess.run(
            ["git", "merge", "--no-ff", BRANCH, "-m", f"Merge Pollen {args.ref} ({target[:7]})"], cwd=ROOT
        ).returncode
        == 0
    )
    if not merged and "uv.lock" in git("diff", "--name-only", "--diff-filter=U").split():
        # The lock file is generated: keep ours and let uv merge Pollen's dependency changes in.
        git("checkout", "--ours", "uv.lock")
        subprocess.run([shutil.which("uv") or str(Path.home() / ".local/bin/uv"), "lock"], cwd=ROOT, check=True)
        git("add", "uv.lock")
    conflicts = git("diff", "--name-only", "--diff-filter=U")
    if conflicts:
        sys.exit(f"Merged Pollen {target[:7]} with conflicts; resolve them, run the checks, commit:\n{conflicts}")
    if not merged:
        git("commit", "--no-edit")
    print(f"Merged Pollen {target[:7]}. Run the checks: .venv/bin/python scripts/release.py current --dry-run")


if __name__ == "__main__":
    main()
