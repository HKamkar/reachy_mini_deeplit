"""Deeplit Robotics' part of the session prompt: memory, who is speaking, what the robot sees, a mode's frame."""

from pathlib import Path

from reachy_mini_deeplit.config import config
from reachy_mini_deeplit.deeplit_robotics.modes import current_mode
from reachy_mini_deeplit.deeplit_robotics.memory import memory_for_prompt, active_memory_scope
from reachy_mini_deeplit.deeplit_robotics.settings import speakers_active
from reachy_mini_deeplit.deeplit_robotics.vision_scene import personality_sees
from reachy_mini_deeplit.deeplit_robotics.conversation_store import read_summary


# With the voice-print service on, a system note after the user's words says which voice spoke them.
PEOPLE_RULE = (
    "Several people may talk in this room. A short system note after the user's words says which voice spoke "
    'them, for example "Speaker 2 is speaking." Use it to keep track of who said what and not to mix people '
    "up. The numbers only tell voices apart: never call anyone by a number, and do not guess names. With no "
    "note, you do not know which voice spoke."
)

# With Live vision on and ticked in the personality's Tools, a system note before the user's words says what
# the camera sees (vision_scene.py).
SEEING_RULE = (
    "You can see: live vision runs on your own processor. Before the user's words, a system note starting "
    '"What your camera sees now" lists the people and things around you, with directions from your body (ahead, '
    '30° left, behind right) and whether someone is looking at you; "out of view" means seen earlier where your '
    "camera no longer looks. Use it when it matters or when asked what you see, and speak of it naturally: never "
    "read the note out, and do not mention notes or live vision unless asked. It can be wrong or miss small things, "
    "so do not insist on it. With no note, you cannot see anything right now."
)


def session_instructions(character: str, instructions: str, instance_path: str | Path | None) -> str:
    """Return the session prompt from Pollen's: the ``character``, followed in ``instructions`` by its language rule.

    What the personality remembers comes first, then the character and the language rule, then the people rule when
    voices are told apart, the seeing rule when Live vision is on, then the mode's movement rule. A mode with a frame
    puts it first, and each part under its own heading.
    """
    remembered = [memory_for_prompt(instance_path)]
    if config.MEMORY_ENABLED:
        summary = read_summary(instance_path, active_memory_scope())
        if summary:
            remembered.append(
                f"Summary of your earlier conversations here, older than the turns you can see:\n{summary}"
            )
    memory_prompt = "\n\n".join(part for part in remembered if part)
    people_rule = PEOPLE_RULE if speakers_active() else ""
    seeing_rule = SEEING_RULE if personality_sees() else ""
    mode = current_mode()
    movement_rule = mode.movement_rule if mode is not None else ""
    if mode is not None and mode.character_frame:
        language_rule = instructions.removeprefix(character).strip()
        sections = [
            mode.character_frame,
            memory_prompt,
            f"# Character\n{character}",
            f"# Language\n{language_rule}" if language_rule else "",
            f"# People\n{people_rule}" if people_rule else "",
            f"# Seeing\n{seeing_rule}" if seeing_rule else "",
            f"# Movement\n{movement_rule}" if movement_rule else "",
        ]
    else:
        sections = [memory_prompt, instructions, people_rule, seeing_rule, movement_rule]
    return "\n\n".join(section for section in sections if section)
