"""Personalities bundled privately with the app: installed on the robot as the owner's own personalities.

The private Space's upload carries them in `deeplit_robotics/extras/<name>/` (scripts/release.py,
`add_private_personalities`; never in git or on GitHub): `profile.md`, and optionally `moves.json` (signature moves)
and `avatar.webp`. At start the app copies each into `<instance>/user_personalities/<name>/`, where Pollen's
personality code finds it like any personality made on the robot.

The owner stays in charge: a personality they deleted is not brought back, one of their own with the same name is
never overwritten, and a new release updates a bundled one's moves and picture but its words only if the owner has
not edited them. `deeplit_extras.json` in the instance folder remembers what was installed.
"""

import json
import shutil
import hashlib
import logging
from typing import Any
from pathlib import Path

from reachy_mini_deeplit.config import USER_PERSONALITIES_DIRNAME


logger = logging.getLogger(__name__)

EXTRAS_DIR = Path(__file__).resolve().parent / "extras"
RECORD_FILENAME = "deeplit_extras.json"
FILES = ("profile.md", "moves.json", "avatar.webp")


def _digest(*paths: Path) -> str:
    hasher = hashlib.sha256()
    for path in paths:
        if path.is_file():
            hasher.update(path.name.encode())
            hasher.update(path.read_bytes())
    return hasher.hexdigest()


def install_extras(instance_path: str | Path | None, source: Path = EXTRAS_DIR) -> list[str]:
    """Install or update the bundled personalities; return the names installed or updated now."""
    if instance_path is None or not source.is_dir():
        return []
    root = Path(instance_path) / USER_PERSONALITIES_DIRNAME
    record_path = Path(instance_path) / RECORD_FILENAME
    try:
        record: dict[str, Any] = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    changed: list[str] = []
    for bundle in sorted(p for p in source.iterdir() if (p / "profile.md").is_file()):
        name = bundle.name
        target = root / name
        bundled = _digest(*(bundle / f for f in FILES))
        seen = record.get(name)
        copy: tuple[str, ...]
        if not target.exists():
            if seen is not None:
                continue  # the owner deleted it
            copy = FILES
        elif seen is None:
            continue  # the owner's own personality of that name
        elif seen.get("bundle") == bundled:
            continue  # up to date
        elif _digest(target / "profile.md") == seen.get("profile"):
            copy = FILES  # unedited: take the new release whole
        else:
            copy = ("moves.json", "avatar.webp")  # edited by the owner: keep their words
        target.mkdir(parents=True, exist_ok=True)
        for filename in copy:
            if (bundle / filename).is_file():
                shutil.copy2(bundle / filename, target / filename)
        # What the bundle wrote, so the owner's own edits are recognised as theirs next time too.
        written = _digest(target / "profile.md") if "profile.md" in copy else seen["profile"]  # type: ignore[index]
        record[name] = {"bundle": bundled, "profile": written}
        changed.append(name)
    if changed:
        record_path.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")
        logger.info("Bundled personalities installed or updated: %s", ", ".join(changed))
    return changed
