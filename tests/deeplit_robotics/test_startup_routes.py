"""Start with the robot: the app as the daemon's startup app, through the daemon's REST API (a stand-in here)."""

import asyncio
from typing import Any

import pytest

from reachy_mini.io.jsonrpc import JsonRpcError
from reachy_mini.apps.jsonrpc_server import JsonRpcServer
from reachy_mini_deeplit.daemon_api import DaemonApiError
from reachy_mini_deeplit.deeplit_robotics import startup_routes
from reachy_mini_deeplit.deeplit_robotics.startup_routes import APP_NAME, STARTUP_APP_PATH


class FakeDaemon:
    """The daemon's /api/apps/startup-app: GET answers the current app, PUT sets it (None clears it)."""

    def __init__(self, startup_app: str | None, *, supported: bool = True) -> None:
        """Start with ``startup_app`` set; an old daemon (``supported`` False) answers 404."""
        self.startup_app, self.supported, self.puts = startup_app, supported, []

    def request(self, _robot: object, path: str, *, method: str = "GET", payload: Any = None, **_: Any) -> Any:
        """Answer one daemon_request call."""
        assert path == STARTUP_APP_PATH
        if not self.supported:
            raise DaemonApiError(f"{method} {path} failed: HTTP 404", status_code=404, detail="Not Found")
        if method == "PUT":
            self.puts.append(payload["startup_app"])
            self.startup_app = payload["startup_app"]
        return {"startup_app": self.startup_app}


def _methods(monkeypatch: pytest.MonkeyPatch, daemon: FakeDaemon) -> JsonRpcServer:
    monkeypatch.setattr(startup_routes, "daemon_request", daemon.request)
    rpc = JsonRpcServer()
    startup_routes.register_startup_methods(rpc, robot=object())
    return rpc


def _call(rpc: JsonRpcServer, method: str, params: dict[str, Any] | None = None) -> Any:
    return asyncio.run(rpc._methods[method](params or {}))


def test_the_app_name_is_the_one_the_daemon_knows() -> None:
    """The daemon names an app by its entry point in pyproject.toml."""
    from importlib.metadata import entry_points

    assert APP_NAME in {entry.name for entry in entry_points(group="reachy_mini_apps")}


@pytest.mark.parametrize(
    ("startup_app", "enabled"), [(None, False), (APP_NAME, True), ("reachy_mini_conversation_app", False)]
)
def test_the_switch_shows_whether_the_robot_starts_this_app(
    monkeypatch: pytest.MonkeyPatch, startup_app: str | None, enabled: bool
) -> None:
    """On only when this app is the startup app; another app shows its name."""
    rpc = _methods(monkeypatch, FakeDaemon(startup_app))
    assert _call(rpc, "startup.config") == {"available": True, "enabled": enabled, "startup_app": startup_app}


def test_on_makes_this_app_the_startup_app_in_place_of_pollens(monkeypatch: pytest.MonkeyPatch) -> None:
    """On replaces whatever the robot started before, Pollen's conversation app by default."""
    daemon = FakeDaemon("reachy_mini_conversation_app")
    rpc = _methods(monkeypatch, daemon)

    assert _call(rpc, "startup.set_enabled", {"enabled": True})["enabled"] is True
    assert daemon.puts == [APP_NAME]


def test_off_clears_only_this_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Off clears the startup app when it is this one; another app's choice is left alone."""
    ours = FakeDaemon(APP_NAME)
    assert _call(_methods(monkeypatch, ours), "startup.set_enabled", {"enabled": False})["enabled"] is False
    assert ours.puts == [None]

    pollens = FakeDaemon("reachy_mini_conversation_app")
    result = _call(_methods(monkeypatch, pollens), "startup.set_enabled", {"enabled": False})
    assert (result["startup_app"], pollens.puts) == ("reachy_mini_conversation_app", [])


def test_an_older_robot_without_a_startup_app_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """A daemon without the startup app answers 404: the switch is off and says to update the robot."""
    rpc = _methods(monkeypatch, FakeDaemon(None, supported=False))

    assert _call(rpc, "startup.config") == {"available": False, "enabled": False, "startup_app": None}
    with pytest.raises(JsonRpcError, match="update it first"):
        _call(rpc, "startup.set_enabled", {"enabled": True})


def test_enabled_must_be_true_or_false(monkeypatch: pytest.MonkeyPatch) -> None:
    """Anything but a boolean is refused."""
    rpc = _methods(monkeypatch, FakeDaemon(None))
    with pytest.raises(JsonRpcError, match="true or false"):
        _call(rpc, "startup.set_enabled", {"enabled": "yes"})
