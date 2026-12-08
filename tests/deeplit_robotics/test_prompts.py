"""The session prompt Pollen's prompts.py composes through Deeplit Robotics' hook, for each connection mode."""

from pathlib import Path

import pytest

import reachy_mini_deeplit.prompts as prompts_mod
import reachy_mini_deeplit.deeplit_robotics.vision_scene as vision_scene
from reachy_mini_deeplit.config import DEFAULT_PROFILES_DIRECTORY, config
from reachy_mini_deeplit.memory import add_memory_fact
from reachy_mini_deeplit.profile_store import read_profile_from_directory
from reachy_mini_deeplit.deeplit_robotics.modes import MOVE_ONLY_WHEN_ASKED, AZURE_CHARACTER_FRAME
from reachy_mini_deeplit.deeplit_robotics.memory import HOUSEHOLD_SCOPE, memory_dir
from reachy_mini_deeplit.deeplit_robotics.prompts import PEOPLE_RULE, SEEING_RULE
from reachy_mini_deeplit.deeplit_robotics.settings import settings
from reachy_mini_deeplit.deeplit_robotics.vision_scene import LIVE_VISION_TOOL, set_scene_source
from reachy_mini_deeplit.deeplit_robotics.conversation_store import Turn, append_turn, save_folded_summary


@pytest.fixture(autouse=True)
def _session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", None)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "auto")
    monkeypatch.setattr(config, "PROFILE_LANGUAGES", {})
    monkeypatch.setattr(config, "MEMORY_ENABLED", True)
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "deployed")
    settings.speakers_enabled, settings.services_url, settings.services_api_key = False, None, None


def _character(name: str) -> str:
    return read_profile_from_directory(name, DEFAULT_PROFILES_DIRECTORY / name).instructions


def test_azure_frames_the_personality_so_gpt_realtime_plays_it_like_pollens_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Azure the character comes after a short frame (brief, in character, habits now and then), untouched."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "azure")
    monkeypatch.setattr(config, "REACHY_MINI_CUSTOM_PROFILE", "victorian_butler")
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "fa")

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    assert instructions == (
        f"{AZURE_CHARACTER_FRAME}\n\n# Character\n{_character('victorian_butler')}\n\n"
        "# Language\nSpeak only Persian, starting with your first greeting, "
        "whatever language these instructions are written in."
    )


def test_azure_puts_what_the_robot_remembers_between_the_frame_and_the_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remembered facts and the summary stay in the prompt on Azure, after the frame and before the character."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", "azure")
    settings.speakers_enabled, settings.services_url, settings.services_api_key = True, "https://r", "k" * 32
    add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), "The family has a cat called Pishi.")
    turns = [Turn("user", f"turn {index}", index) for index in range(3)]
    for turn in turns:
        append_turn(tmp_path, "default", turn.role, turn.text, turn.at)
    save_folded_summary(tmp_path, "default", "They talked about the cat.", turns)

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    frame_end = len(AZURE_CHARACTER_FRAME)
    assert instructions.startswith(AZURE_CHARACTER_FRAME)
    assert frame_end < instructions.index("Pishi") < instructions.index("They talked about the cat.")
    assert instructions.index("They talked about the cat.") < instructions.index("# Character\n")
    assert "# Language" not in instructions
    assert instructions.endswith(f"# People\n{PEOPLE_RULE}")


def test_hugging_face_mode_keeps_pollens_prompt_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pollen's servers get the personality exactly as before: no frame, the language rule appended."""
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "fr")

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    assert instructions == (
        f"{_character('default')}\n\nSpeak only French, starting with your first greeting, "
        "whatever language these instructions are written in."
    )


@pytest.mark.parametrize("mode", ["deployed", "local"])
def test_other_modes_put_memory_first_and_the_people_rule_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Without a frame: what the robot remembers, the character and its language rule, then who is speaking."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", mode)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "de")
    settings.speakers_enabled, settings.services_url, settings.services_api_key = True, "https://r", "k" * 32
    add_memory_fact(memory_dir(tmp_path, HOUSEHOLD_SCOPE), "The family has a cat called Pishi.")

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    assert instructions.startswith("Things you remember about the user")
    assert instructions.index("Pishi") < instructions.index(_character("default")) < instructions.index("German")
    assert instructions.endswith(f"\n\n{PEOPLE_RULE}")
    assert "# Character" not in instructions


@pytest.mark.parametrize(
    ("mode", "has_rule"), [("deeplit", True), ("deployed", False), ("local", False), ("azure", False)]
)
def test_deeplit_voice_tells_the_model_to_move_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, has_rule: bool
) -> None:
    """DeepSeek moves the robot unasked: its mode ends the prompt with the rule, where the model follows it best."""
    monkeypatch.setattr(config, "HF_REALTIME_CONNECTION_MODE", mode)
    monkeypatch.setattr(config, "REALTIME_TRANSCRIPTION_LANGUAGE", "de")
    settings.speakers_enabled, settings.services_url, settings.services_api_key = True, "https://r", "k" * 32

    instructions = prompts_mod.get_session_instructions(instance_path=tmp_path)

    assert (MOVE_ONLY_WHEN_ASKED in instructions) is has_rule
    if has_rule:
        assert instructions.index("German") < instructions.index(PEOPLE_RULE)
        assert instructions.endswith(f"{PEOPLE_RULE}\n\n{MOVE_ONLY_WHEN_ASKED}")


def test_the_seeing_rule_is_there_only_while_the_personality_sees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With Live vision running and ticked in the Tools, the prompt explains the scene note; otherwise it is absent."""
    monkeypatch.setattr(vision_scene, "get_tools", lambda: {LIVE_VISION_TOOL: object()})
    assert SEEING_RULE not in prompts_mod.get_session_instructions(instance_path=tmp_path)
    set_scene_source(lambda: "In view: a person (ahead).")
    try:
        assert SEEING_RULE in prompts_mod.get_session_instructions(instance_path=tmp_path)
    finally:
        set_scene_source(None)
