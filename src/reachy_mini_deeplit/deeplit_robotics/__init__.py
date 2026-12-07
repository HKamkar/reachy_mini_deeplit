"""Deeplit Robotics: the owner's extension of Pollen's conversation app; Pollen's files carry only small hooks to it.

Pollen's config reads this package's modes table while it loads, and the table imports from config. Importing config
here, before any module of the package, makes that work whichever of the two is imported first. As this package can
load while config does, ``load`` imports what it uses when it runs.
"""

from pathlib import Path

import reachy_mini_deeplit.config  # noqa: F401


def load(instance_path: str | Path | None) -> None:
    """Move this extension's data where this version keeps it, then load its settings (at start, from settings_store).

    It runs before Pollen's settings store first rewrites settings.json, which would drop the keys it does not know.
    """
    from reachy_mini_deeplit.deeplit_robotics.memory import move_old_lists
    from reachy_mini_deeplit.deeplit_robotics.settings import load_settings

    if instance_path is not None:
        move_old_lists(instance_path)
    load_settings(instance_path)
