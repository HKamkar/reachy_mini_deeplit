"""What the robot sees reaches the model: one scene note, replaced when the scene changes, for ticked personalities."""

from types import SimpleNamespace
from typing import Any

import pytest

import reachy_mini_deeplit.tools.core_tools as core_tools
import reachy_mini_deeplit.deeplit_robotics.vision_scene as vision_scene
from reachy_mini_deeplit.personality import available_tool_catalog
from reachy_mini_deeplit.deeplit_robotics.vision_scene import (
    LIVE_VISION_TOOL,
    SCENE_NOTE_PREFIX,
    SceneNotes,
    callable_tools,
    personality_sees,
    set_scene_source,
)
from reachy_mini_deeplit.deeplit_robotics.live_vision_tool import LiveVision


class FakeItems:
    """Records conversation.item calls."""

    def __init__(self) -> None:
        """No calls yet."""
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def create(self, **kwargs: Any) -> None:
        """Record a create."""
        self.calls.append(("create", kwargs))

    async def delete(self, **kwargs: Any) -> None:
        """Record a delete."""
        self.calls.append(("delete", kwargs))


def _notes(scene: list[str | None]) -> tuple[SceneNotes, FakeItems]:
    items = FakeItems()
    connection = SimpleNamespace(conversation=SimpleNamespace(item=items))
    return SceneNotes(lambda: connection, lambda: scene[0]), items  # type: ignore[arg-type, return-value]


@pytest.mark.asyncio
async def test_one_note_the_latest_and_only_when_the_scene_changes() -> None:
    """A new scene replaces the old note; the same scene adds nothing; no scene takes the note away."""
    scene: list[str | None] = ["In view: a person (ahead)."]
    notes, items = _notes(scene)

    await notes.update()
    await notes.update()
    assert [call for call, _ in items.calls] == ["create"]
    first = items.calls[0][1]
    assert first["item"]["role"] == "system" and first["item"]["id"] == "vision_1"
    assert first["item"]["content"][0]["text"] == SCENE_NOTE_PREFIX + "In view: a person (ahead)."
    assert first["event_id"].startswith("deeplit_vision_")

    scene[0] = "In view: 2 people (ahead; 30° left)."
    await notes.update()
    assert [call for call, _ in items.calls] == ["create", "delete", "create"]
    assert items.calls[1][1]["item_id"] == "vision_1" and items.calls[2][1]["item"]["id"] == "vision_2"

    scene[0] = None
    await notes.update()
    assert items.calls[-1] == ("delete", {"item_id": "vision_2", "event_id": "deeplit_vision_delete_3"})


@pytest.mark.asyncio
async def test_a_new_session_starts_without_a_note_and_a_refusing_server_gets_no_more() -> None:
    """The note of an earlier session is not deleted in the new one; a refused note stops the notes, quietly."""
    scene: list[str | None] = ["In view: a cup (ahead)."]
    notes, items = _notes(scene)
    await notes.update()
    notes.start_session()
    await notes.update()
    assert [call for call, _ in items.calls] == ["create", "create"]

    refused = SimpleNamespace(type="error", error=SimpleNamespace(event_id="deeplit_vision_2", message="no"))
    assert notes.on_event(refused) is True  # type: ignore[arg-type]
    scene[0] = "Nothing in view."
    await notes.update()
    assert len(items.calls) == 2


def test_live_vision_is_ticked_in_tools_but_never_offered_to_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """A personality sees only with Live vision running and the entry ticked; the model never gets it to call."""
    specs: list[Any] = [
        {"type": "function", "name": name, "description": "", "parameters": {}}
        for name in ("camera", LIVE_VISION_TOOL)
    ]
    assert [spec["name"] for spec in callable_tools(specs)] == ["camera"]

    monkeypatch.setattr(vision_scene, "get_tools", lambda: {LIVE_VISION_TOOL: LiveVision()})
    assert not personality_sees(), "Live vision is off"
    set_scene_source(lambda: "In view: a laptop (20° left low).")
    try:
        assert personality_sees()
        monkeypatch.setattr(vision_scene, "get_tools", lambda: {})
        assert not personality_sees(), "not ticked for this personality"
    finally:
        set_scene_source(None)


def test_the_live_vision_entry_is_in_the_tools_section_from_the_extension() -> None:
    """Pollen's Tools catalog lists it and the tool loader finds it in deeplit_robotics/, not in Pollen's tools/."""
    assert {
        "id": LIVE_VISION_TOOL,
        "kind": "shared",
        "source": "Built-in",
        "description": "",
    } in available_tool_catalog()
    classes = core_tools._load_enabled_tools([LIVE_VISION_TOOL], set())
    assert [cls.name for cls in classes] == [LIVE_VISION_TOOL]
    assert classes[0].__module__ == "reachy_mini_deeplit.deeplit_robotics.live_vision_tool"
