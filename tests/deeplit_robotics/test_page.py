"""deeplit® Robotics' own web app (static/deeplit_robotics/), served at / in place of Pollen's page.

The app is plain ES modules with no build step, so these tests stand in for a compiler: every import resolves to an
export, every script parses, every route has its page and its menu item, every CSS variable is defined, every RPC
method the app calls exists on the robot, and the page is the one served at /.
"""

import re
import json
import shutil
import subprocess
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reachy_mini_deeplit.console import LocalStream


STATIC = Path(__file__).resolve().parents[2] / "src" / "reachy_mini_deeplit" / "static"
APP = STATIC / "deeplit_robotics"
SCRIPTS = sorted(APP.rglob("*.js"))
STYLES = sorted(APP.rglob("*.css"))

IMPORT = re.compile(r'import\s*\{([^}]*)\}\s*from\s*"([^"]+)"')
DYNAMIC_IMPORT = re.compile(r'import\("([^"]+)"\)')
ROUTE = re.compile(r'\{ name: "([a-z]+)", path: "(#/[a-z]*)", load: \(\) => import\("\./pages/([a-z]+)\.js"\) \}')
MENU_ITEM = re.compile(r'name: "([a-z]+)",\s*path: "(#/[a-z]*)"')
CALL = re.compile(r'\bcall\(\s*"([a-z_]+\.[a-z_]+)"')
LISTEN = re.compile(r'\blisten\(\s*"([a-z_]+\.[a-z_]+)"')


def _resolve(script: Path, specifier: str) -> Path:
    if specifier.startswith("/static/"):
        return STATIC / specifier.removeprefix("/static/")
    return (script.parent / specifier).resolve()


def _exports(module: Path, name: str) -> bool:
    text = module.read_text(encoding="utf-8")
    declared = rf"export\s+(?:async\s+)?(?:function|const|let|class)\s+{re.escape(name)}(?![\w$])"
    listed = rf"export\s*\{{[^}}]*\b{re.escape(name)}\b"
    return re.search(declared, text) is not None or re.search(listed, text) is not None


def test_imports_resolve_to_exports_inside_the_app() -> None:
    """Each named import names a real export, and the app imports nothing of Pollen's page."""
    assert SCRIPTS
    for script in SCRIPTS:
        for names, specifier in IMPORT.findall(script.read_text(encoding="utf-8")):
            target = _resolve(script, specifier)
            assert target.is_relative_to(APP), f"{script.name} imports {specifier} from outside the app"
            assert target.is_file(), f"{script.name}: {specifier} does not exist"
            for name in (part.strip().split(" as ")[0] for part in names.split(",") if part.strip()):
                assert _exports(target, name), f"{script.name}: {target.name} has no export {name}"


def test_every_route_has_a_page_and_a_menu_item_and_pollens_addresses_still_land() -> None:
    """The one menu lists every route in order, every page mounts, and links into Pollen's old page still land.

    Tools and Speakers, now sections of Settings, are sent there.
    """
    app = (APP / "app.js").read_text(encoding="utf-8")
    routes = ROUTE.findall(app)
    menu = MENU_ITEM.findall((APP / "ui" / "shell.js").read_text(encoding="utf-8"))
    assert routes and [(name, path) for name, path, _ in routes] == menu
    for _, _, page in routes:
        assert _exports(APP / "pages" / f"{page}.js", "mount"), page
    for specifier in DYNAMIC_IMPORT.findall(app):
        assert _resolve(APP / "app.js", specifier).is_file(), specifier
    paths = {path for _, path, _ in routes}
    assert {"#/", "#/personalities", "#/settings", "#/accessory"} <= paths
    for moved in ("#/tools", "#/speakers"):
        assert f'"{moved}": (' in app, moved  # createRouter's redirects


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_every_script_parses() -> None:
    """Every module parses: one syntax error would blank the page."""
    for script in SCRIPTS:
        result = subprocess.run(
            [shutil.which("node") or "node", "--input-type=module", "--check"],
            input=script.read_text(encoding="utf-8"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == 0, f"{script.relative_to(APP).as_posix()}: {result.stderr}"


def test_every_css_variable_used_is_defined() -> None:
    """Colours, sizes and durations come from tokens.css (or a variable the app sets itself)."""
    defined: set[str] = set()
    used: dict[str, str] = {}
    for path in [*STYLES, *SCRIPTS]:
        text = path.read_text(encoding="utf-8")
        defined |= set(re.findall(r"(--[a-z0-9-]+)\s*:", text))
        defined |= set(re.findall(r'setProperty\(\s*[`"\'](--[a-z0-9-]+)', text))
        defined |= set(re.findall(r'"(--[a-z0-9-]+)"\s*:', text))
        for name in re.findall(r"var\((--[a-z0-9-]+)", text):
            used.setdefault(name, path.name)
    missing = {name: where for name, where in used.items() if name not in defined}
    assert not missing, missing


def _console(tmp_path: Path) -> tuple[FastAPI, LocalStream]:
    app = FastAPI()
    robot = SimpleNamespace(media=SimpleNamespace(audio=None, backend=None))
    # With tool dependencies, as on the robot: the camera switch (vision.*) is registered only then.
    stream = LocalStream(MagicMock(), robot, settings_app=app, instance_path=str(tmp_path), tool_deps=MagicMock())
    stream._init_settings_ui_if_needed()
    return app, stream


def test_every_method_the_app_calls_or_event_it_listens_to_exists_on_the_robot(tmp_path: Path) -> None:
    """A renamed or removed method or pushed event would fail only on the robot; catch it here."""
    called = {method for script in SCRIPTS for method in CALL.findall(script.read_text(encoding="utf-8"))}
    assert len(called) > 20, "too few calls found: the pattern no longer matches the app's code"
    _, stream = _console(tmp_path)
    assert stream._rpc is not None
    missing = called - set(stream._rpc._methods)
    assert not missing, missing

    package = STATIC.parent
    sent: set[str] = set()
    for source in package.rglob("*.py"):
        sent |= set(re.findall(r'"((?:conversation|rfid)\.[a-z]+)"', source.read_text(encoding="utf-8")))
    listened = {method for script in SCRIPTS for method in LISTEN.findall(script.read_text(encoding="utf-8"))}
    assert listened and listened <= sent, listened - sent


def test_the_app_is_the_page_served_at_the_root(tmp_path: Path) -> None:
    """GET / serves deeplit® Robotics' app, and every file it links is served."""
    app, _ = _console(tmp_path)
    client = TestClient(app)

    page = client.get("/").text
    assert "<title>Reachy Mini · deeplit® Robotics</title>" in page
    assets = re.findall(r'(?:href|src)="(/static/deeplit_robotics/[^"]+)"', page)
    assert len(assets) > 8
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_the_page_can_be_added_to_a_phone_home_screen() -> None:
    """The manifest and icons exist and the page links them, so it opens full screen from a home-screen icon."""
    index = (APP / "index.html").read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/static/deeplit_robotics/manifest.webmanifest" />' in index
    assert '<link rel="apple-touch-icon" href="/static/deeplit_robotics/img/icon-180.png" />' in index
    manifest = json.loads((APP / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
    assert manifest["name"] == "deeplit® Robotics"
    for icon in manifest["icons"]:
        assert (STATIC / icon["src"].removeprefix("/static/")).is_file(), icon["src"]


def test_nothing_is_loaded_from_outside_the_robot() -> None:
    """Fonts and images are served by the robot itself: the page works without the internet."""
    for path in [*STYLES, APP / "index.html"]:
        text = path.read_text(encoding="utf-8")
        assert "googleapis" not in text and "gstatic" not in text, path.name
        for url in re.findall(r'url\("?([^")]+)"?\)', text):
            assert not url.startswith("http"), (path.name, url)


def test_the_service_worker_is_served_at_the_root_with_the_app_version(tmp_path: Path) -> None:
    """At /sw.js it covers the whole app, its cache is named after the version, and every file it caches exists."""
    from reachy_mini_deeplit.deeplit_robotics.routes import APP_VERSION

    app, _ = _console(tmp_path)
    response = TestClient(app).get("/sw.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")
    assert f'const VERSION = "{APP_VERSION}";' in response.text
    # One missing cached file would make the whole install fail (cache.addAll is all or nothing).
    source = (APP / "sw.js").read_text(encoding="utf-8")
    for path in re.findall(r"`\$\{APP\}([^`]+)`", source):
        assert (APP / path).is_file(), path


def _selectors(css: str) -> list[list[str]]:
    """Return the classes and ids named in each selector of a stylesheet.

    `.radar__label:hover, #v > .y` gives [[".radar__label"], ["#v", ".y"]].
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found = []
    for selectors in re.findall(r"([^{};]+)\{", css):
        for selector in selectors.split(","):
            classes = re.findall(r"[.#][a-z][a-z0-9_-]*", selector)
            if classes:
                found.append(classes)
    return found


def test_page_styles_never_restyle_shared_components_or_other_pages() -> None:
    """A page rule names a class of its own page; shared classes appear only inside it.

    A page's stylesheet stays loaded after the visitor leaves the page, so a page that names its own block like a
    shared component (Vision's `.field` once turned every text box in the app into a large square) or like another
    page's block changes the whole app.
    """
    shared = set()
    for name in ("components.css", "shell.css", "base.css"):
        shared |= {cls for classes in _selectors((APP / "styles" / name).read_text()) for cls in classes}
    owner: dict[str, str] = {}
    for sheet in sorted((APP / "pages").glob("*.css")):
        for classes in _selectors(sheet.read_text()):
            own = [cls for cls in classes if cls not in shared]
            assert own, f"{sheet.name} restyles the shared {classes[-1]} everywhere: scope it inside the page"
            root = re.split(r"__|--", classes[0])[0]
            if root in shared:
                continue  # scoped by a page class further on, or a page modifier of a shared block (.page--talk)
            assert owner.setdefault(root, sheet.name) == sheet.name, (
                f"{root} is styled in {owner[root]} and {sheet.name}"
            )


def test_the_component_library_shows_every_shared_component() -> None:
    """library.html draws every component and layout of ui/ live: a new export must be added to it too."""
    library = (APP / "pages" / "library.js").read_text(encoding="utf-8")
    exported = set()
    for module in ("controls.js", "layout.js", "overlay.js"):
        exported |= set(re.findall(r"^export function (\w+)", (APP / "ui" / module).read_text(encoding="utf-8"), re.M))
    missing = sorted(name for name in exported if not re.search(rf"\b{name}\(", library))
    assert not missing, f"not in pages/library.js: {missing}"
    assert (
        '<script type="module" src="/static/deeplit_robotics/pages/library.js">' in (APP / "library.html").read_text()
    )


def test_styles_ask_only_for_font_weights_the_fonts_carry() -> None:
    """The fonts are cut to weights 400 and 500 (fonts/LICENSE.md): another weight would be a faked bold."""
    weights: set[str] = set()
    for sheet in STYLES:
        css = re.sub(r"@font-face\s*\{[^}]*\}", "", sheet.read_text(encoding="utf-8"))
        weights |= set(re.findall(r"font-weight:\s*([\w-]+)", css))
        weights |= set(re.findall(r"\bfont:\s*(\d{3})\b", css))
    assert weights <= {"400", "500", "inherit"}, weights
