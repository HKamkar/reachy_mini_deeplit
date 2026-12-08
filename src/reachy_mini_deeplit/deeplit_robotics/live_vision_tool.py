"""Live vision as a passive ability: ticked in a personality's Tools, that personality sees (extension_tools.py).

Not a tool the model calls (the Deeplit Robotics handlers leave it out of the session's tools): a ticked personality
gets a note of what the camera sees before the user's words, and a prompt line about it (vision_scene.py). Live vision
itself runs while it is switched on on the Vision page.
"""

import logging
from typing import Any

from reachy_mini_deeplit.tools.core_tools import Tool, ToolDependencies
from reachy_mini_deeplit.deeplit_robotics.vision_scene import LIVE_VISION_TOOL, current_scene


logger = logging.getLogger(__name__)


class LiveVision(Tool):
    """Let this personality see: a passive ability, never offered to the model."""

    name = LIVE_VISION_TOOL
    description = (
        "Passive: this personality sees. Before each of the user's turns it gets a note of what the robot's camera "
        "sees (people, whether they look at it, things around, with directions), from Live vision on the robot's "
        "own processor. Switch Live vision on on the Vision page."
    )
    parameters_schema: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    async def __call__(self, deps: ToolDependencies, **kwargs: Any) -> dict[str, Any]:
        """Return the latest scene line (only reached if a session offered it anyway)."""
        scene = current_scene()
        return {"scene": scene} if scene is not None else {"error": "Live vision sees nothing right now"}
