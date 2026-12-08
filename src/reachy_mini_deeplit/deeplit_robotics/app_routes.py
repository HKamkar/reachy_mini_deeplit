"""The web app's own addresses beside its static files: the service worker at the site root.

A service worker controls only the pages under its own address, so the app's (static/deeplit_robotics/sw.js) is served
at /sw.js to cover the whole app. Its cache is named after the app version, so each release replaces the cached files.
"""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import Response


logger = logging.getLogger(__name__)

SERVICE_WORKER = Path(__file__).resolve().parents[1] / "static" / "deeplit_robotics" / "sw.js"
VERSION_MARK = "__APP_VERSION__"


def service_worker_source(app_version: str) -> str:
    """Return the service worker with this version in its cache name."""
    return SERVICE_WORKER.read_text(encoding="utf-8").replace(VERSION_MARK, app_version)


def register_app_routes(settings_app: FastAPI | None, app_version: str) -> None:
    """Serve the service worker at /sw.js, never cached by the browser itself (the worker updates on each release)."""
    if settings_app is None:
        return
    source = service_worker_source(app_version)

    def _service_worker() -> Response:
        return Response(
            source,
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    settings_app.add_api_route("/sw.js", _service_worker, methods=["GET"], include_in_schema=False)
