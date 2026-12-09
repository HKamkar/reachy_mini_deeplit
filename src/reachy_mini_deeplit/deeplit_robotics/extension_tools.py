"""Deeplit Robotics' own tools: they live in the extension, and Pollen's tool loader and Tools catalog find them here."""

# Tool name to its module.
EXTENSION_TOOLS: dict[str, str] = {
    "live_vision": "reachy_mini_deeplit.deeplit_robotics.live_vision_tool",
    "signature_move": "reachy_mini_deeplit.deeplit_robotics.signature_moves",
    # Shadows Pollen's tools/move_head.py: the same tool, which holds and looks when the personality sees (look.py).
    "move_head": "reachy_mini_deeplit.deeplit_robotics.look",
}
