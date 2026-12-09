"""The web app's own addresses beside its static files: the service worker at the site root.

A service worker controls only the pages under its own address, so the app's (static/deeplit_robotics/sw.js) is served
at /sw.js to cover the whole app. Its cache is named after the app version, so each release replaces the cached files.
"""

import re
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import Response, FileResponse

from reachy_mini_deeplit.config import USER_PERSONALITIES_DIRNAME
from reachy_mini_deeplit.deeplit_robotics.extras import install_extras
from reachy_mini_deeplit.deeplit_robotics.static_delivery import install_app_delivery


logger = logging.getLogger(__name__)

SERVICE_WORKER = Path(__file__).resolve().parents[1] / "static" / "deeplit_robotics" / "sw.js"
VERSION_MARK = "__APP_VERSION__"
DEFAULT_AVATAR = SERVICE_WORKER.parent / "av" / "default.webp"
AVATAR_NAME = re.compile(r"^[a-z0-9_-]{1,64}$")


def service_worker_source(app_version: str) -> str:
    """Return the service worker with this version in its cache name."""
    return SERVICE_WORKER.read_text(encoding="utf-8").replace(VERSION_MARK, app_version)


def register_app_routes(
    settings_app: FastAPI | None, app_version: str, instance_path: str | Path | None = None
) -> None:
    """Serve the service worker at /sw.js, and the app's files cacheable and compressed (static_delivery.py).

    The worker itself is never cached by the browser: it updates on each release.
    """
    try:
        install_extras(instance_path)
    except OSError as exc:
        logger.warning("Bundled personalities not installed: %s", exc)
    if settings_app is None:
        return
    install_app_delivery(settings_app)

    def _avatar(name: str) -> FileResponse:
        """Serve a personality made on the robot: its avatar.webp if it has one, else the default drawing."""
        path = DEFAULT_AVATAR
        if instance_path is not None and AVATAR_NAME.match(name):
            own = Path(instance_path) / USER_PERSONALITIES_DIRNAME / name / "avatar.webp"
            if own.is_file():
                path = own
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "no-cache"})

    settings_app.add_api_route("/deeplit_robotics/avatar/{name}", _avatar, methods=["GET"], include_in_schema=False)
    source = service_worker_source(app_version)

    def _service_worker() -> Response:
        return Response(
            source,
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    settings_app.add_api_route("/sw.js", _service_worker, methods=["GET"], include_in_schema=False)
