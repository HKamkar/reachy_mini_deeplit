"""Live vision's debug-log events: kept only while Live vision runs, and never a user's words."""

import pytest

from reachy_mini_deeplit.deeplit_robotics import vision_log, vision_scene


def test_events_keep_move_arguments_only_and_nothing_without_live_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    """A move's arguments are kept, another tool's never; with Live vision off nothing is."""
    monkeypatch.setattr(vision_log, "_events", vision_log.deque(maxlen=10))
    vision_log.log_tool_call("move_head", {"direction": "right"})
    assert vision_log.events() == [], "nothing kept while Live vision is off"
    monkeypatch.setattr(vision_scene, "_scene_source", lambda: "Nothing in view.")
    vision_log.log_tool_call("move_head", {"direction": "right"})
    vision_log.log_tool_call("remember", {"fact": "Sam likes tea"})
    kept = [{k: v for k, v in event.items() if k != "at"} for event in vision_log.events()]
    assert kept == [
        {"event": "tool", "name": "move_head", "arguments": {"direction": "right"}},
        {"event": "tool", "name": "remember"},
    ]
