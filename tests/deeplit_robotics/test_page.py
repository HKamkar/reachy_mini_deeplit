"""The Deeplit Robotics extension of the web page, loaded next to Pollen's page.

The extension adds itself to Pollen's DOM at run time, so a change in Pollen's files can silently drop a part of
it. These tests pin what it relies on: the files that load it, Pollen's DOM anchors and hook events, and the
exports it imports from Pollen's modules.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


STATIC = Path(__file__).resolve().parents[2] / "src" / "reachy_mini_deeplit" / "static"
EXTENSION = STATIC / "deeplit_robotics"
EXTENSION_SCRIPTS = sorted(EXTENSION.glob("*.js"))

IMPORT = re.compile(r'import\s*\{([^}]*)\}\s*from\s*"([^"]+)"')
LISTENED_EVENT = re.compile(r'addEventListener\(\s*"([a-z]+:[a-z]+)"')
DISPATCHED_EVENT = re.compile(r'new CustomEvent\(\s*"([^"]+)"')

# (Pollen's file, text that must be in it): the anchors behind the extension's selectors and hooks.
POLLEN_ANCHORS = [
    # Header links go before the conversation button; their routes find them in the header's actions.
    ("index.html", 'data-component="conversation-toggle"'),
    ("index.html", 'class="app-shell__actions"'),
    ("index.html", 'id="view-outlet"'),
    ("style.css", ".app-shell__tools {"),
    ("style.css", ".app-shell__icon-btn.is-active {"),
    # The Speakers page opens Settings through the gear, so closing Settings comes back.
    ("index.html", 'data-action="open-settings"'),
    ("js/main.js", "const gear = $('[data-action=\"open-settings\"]');"),
    # Settings: the connection form's select and local fields, the status rows, and the five hooks.
    ("js/views/settings.js", '{ class: "view view--settings" }'),
    ("js/views/settings.js", '{ class: "settings-select", name: "hf_mode" }'),
    ("js/views/settings.js", '"data-role": "hf-local-fields"'),
    ("js/views/settings.js", '{ class: "settings-section" }'),
    ("js/views/settings.js", 'h("dd", { class: "settings-status-value" }, value)'),
    ("js/views/settings.js", 'form.setAttribute("aria-busy", "true");'),
    (
        "js/views/settings.js",
        "[...hfModeSelect.options].some((option) => option.value === payload?.hf_connection_mode)",
    ),
    ("js/views/settings.js", "|| hfModeSelect.selectedOptions[0]?.dataset.hint ||"),
    ("js/views/settings.js", 'return mode || "-";'),
    # Talk: the conversation panel's title row takes the Clear button; the panel clears itself and shows speakers.
    ("js/views/talk.js", '{ class: "view view--talk" }'),
    ("js/components/conversation-panel.js", '{ id: "talk-log", class: "talk-log", "aria-label": "Conversation" }'),
    ("js/components/conversation-panel.js", 'h("h2", { class: "talk-log__title" }, "Conversation")'),
    ("js/components/conversation-panel.js", '"conversation.cleared": onCleared,'),
    ("js/components/conversation-panel.js", "speaker_reason: reason"),
    ("style.css", ".settings-status.is-error {"),
]


def _imports(script: Path) -> list[tuple[list[str], Path]]:
    """Each named import of a script, with the file it resolves to under static/."""
    imports = []
    for names, specifier in IMPORT.findall(script.read_text(encoding="utf-8")):
        if specifier.startswith("/static/"):
            target = STATIC / specifier.removeprefix("/static/")
        else:
            target = (script.parent / specifier).resolve()
        imports.append(([name.strip() for name in names.split(",") if name.strip()], target))
    return imports


def _exports(module: Path, name: str) -> bool:
    """Whether a module exports `name` with a declaration."""
    pattern = rf"export\s+(?:async\s+)?(?:function|const|let|class)\s+{re.escape(name)}(?![\w$])"
    return re.search(pattern, module.read_text(encoding="utf-8")) is not None


def test_extension_files_exist_and_are_loaded() -> None:
    """The page loads the extension's stylesheet, and main.js its routes and install call."""
    for name in ("deeplit_robotics.js", "deeplit_robotics.css", "memory.js", "speakers.js", "live_vision.js"):
        assert (EXTENSION / name).is_file(), name

    index = (STATIC / "index.html").read_text(encoding="utf-8")
    pollen_css = index.index('<link rel="stylesheet" href="/static/style.css" />')
    extension_css = index.index('<link rel="stylesheet" href="/static/deeplit_robotics/deeplit_robotics.css" />')
    assert pollen_css < extension_css, "the extension's rules must come after Pollen's"
    assert "<title>Reachy Mini Deeplit Robotics</title>" in index

    main = (STATIC / "js" / "main.js").read_text(encoding="utf-8")
    assert (
        'import { deeplitRoboticsRoutes, installDeeplitRobotics } from "../deeplit_robotics/deeplit_robotics.js";'
        in main
    )
    assert "      ...deeplitRoboticsRoutes,\n" in main
    assert "  startAccessoryTracking();\n  installDeeplitRobotics();\n" in main


@pytest.mark.parametrize(("pollen_file", "anchor"), POLLEN_ANCHORS)
def test_pollen_anchor_exists(pollen_file: str, anchor: str) -> None:
    """Every DOM anchor and hook the extension relies on is still in Pollen's files."""
    assert anchor in (STATIC / pollen_file).read_text(encoding="utf-8")


@pytest.mark.parametrize("script", [*EXTENSION_SCRIPTS, STATIC / "js" / "main.js"], ids=lambda path: path.name)
def test_imports_resolve_to_exports(script: Path) -> None:
    """Each module the extension imports exists, and exports every name taken from it."""
    for names, target in _imports(script):
        assert target.is_file(), f"{script.name} imports missing {target}"
        # Pollen's modules by main.js's own URL (/static/js/...): another URL would load a second api.js and socket.
        assert target.is_relative_to(STATIC / "js") or target.is_relative_to(EXTENSION), target
        for name in names:
            assert _exports(target, name), f"{target.name} does not export {name} ({script.name})"


def test_listened_events_are_dispatched_by_pollen_settings() -> None:
    """The events the extension listens for are the ones Pollen's connection form dispatches."""
    listened = {
        event for script in EXTENSION_SCRIPTS for event in LISTENED_EVENT.findall(script.read_text(encoding="utf-8"))
    }
    dispatched = set(DISPATCHED_EVENT.findall((STATIC / "js" / "views" / "settings.js").read_text(encoding="utf-8")))
    assert listened == {"connection:payload", "connection:status"}
    assert listened <= dispatched


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", sorted(STATIC.rglob("*.js")), ids=lambda path: path.relative_to(STATIC).as_posix())
def test_script_parses(script: Path) -> None:
    """Every script parses: main.js imports the extension statically, so one syntax error blanks the page."""
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "--input-type=module", "--check"],
        input=script.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_the_page_can_be_added_to_a_phone_home_screen() -> None:
    """The manifest and icons exist and the page links them, so it opens full screen from a home-screen icon."""
    import json

    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/static/deeplit_robotics/manifest.webmanifest" />' in index
    assert '<link rel="apple-touch-icon" href="/static/deeplit_robotics/icon-180.png" />' in index
    assert '<meta name="apple-mobile-web-app-capable" content="yes" />' in index

    manifest = json.loads((EXTENSION / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
    assert (EXTENSION / "icon-180.png").read_bytes().startswith(b"\x89PNG")
    for icon in manifest["icons"]:
        assert (STATIC / icon["src"].removeprefix("/static/")).read_bytes().startswith(b"\x89PNG"), icon["src"]


def test_settings_get_the_start_with_the_robot_switch() -> None:
    """The Settings view adds the switch after the services section."""
    script = (EXTENSION / "deeplit_robotics.js").read_text(encoding="utf-8")
    assert 'addPart("start with the robot", () => addStartupSection(view));' in script
