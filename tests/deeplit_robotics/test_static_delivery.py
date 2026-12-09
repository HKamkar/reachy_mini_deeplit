"""The web app's files: cacheable with a check (not Pollen's no-store) and gzip-compressed; nothing else touched."""

import gzip
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from starlette.staticfiles import StaticFiles

from reachy_mini_deeplit.deeplit_robotics.static_delivery import AppDelivery, install_app_delivery


def _app(tmp_path: Path) -> FastAPI:
    """Build an app like the robot's: Pollen's no-store middleware, /static files, a page at /."""
    app = FastAPI()

    @app.middleware("http")
    async def no_store(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    folder = tmp_path / "static" / "deeplit_robotics"
    folder.mkdir(parents=True)
    (folder / "app.js").write_text("export const x = 1;\n" * 200)
    (folder / "tiny.css").write_text("a{}")
    (folder / "font.woff2").write_bytes(b"\x00" * 4000)
    (tmp_path / "static" / "pollen.js").write_text("pollen();\n" * 200)
    app.mount("/static", StaticFiles(directory=tmp_path / "static"), name="static")

    @app.get("/data")
    def data() -> Response:
        return Response("x" * 2000, media_type="text/plain")

    install_app_delivery(app)
    return app


def test_app_files_are_cacheable_and_compressed_once(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A script goes gzip-compressed (once per version), no-cache with a weak ETag; a repeat visit gets 304."""
    calls = []
    real = gzip.compress
    monkeypatch.setattr(gzip, "compress", lambda data, **kw: calls.append(1) or real(data, **kw))
    client = TestClient(_app(tmp_path))
    response = client.get("/static/deeplit_robotics/app.js", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["etag"].startswith('W/"')
    assert int(response.headers["content-length"]) < 200
    assert response.text == "export const x = 1;\n" * 200  # the client decoded it

    # The browser's check with the ETag answers 304 with no body.
    again = client.get(
        "/static/deeplit_robotics/app.js",
        headers={"Accept-Encoding": "gzip", "If-None-Match": response.headers["etag"]},
    )
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["cache-control"] == "no-cache"
    client.get("/static/deeplit_robotics/app.js", headers={"Accept-Encoding": "gzip"})
    assert len(calls) == 1  # the Pi compresses a file once per version, then answers from memory


def test_binary_small_uncompressed_and_pollens_requests_stay_as_they_are(tmp_path: Path) -> None:
    """Fonts, tiny files and clients without gzip get the plain file; Pollen's files and data keep no-store."""
    client = TestClient(_app(tmp_path))
    font = client.get("/static/deeplit_robotics/font.woff2", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in font.headers and font.headers["cache-control"] == "no-cache"
    tiny = client.get("/static/deeplit_robotics/tiny.css", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in tiny.headers and tiny.text == "a{}"
    plain = client.get("/static/deeplit_robotics/app.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.headers["cache-control"] == "no-cache"
    for path in ("/static/pollen.js", "/data"):
        response = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert response.headers["cache-control"] == "no-store", path
        assert "content-encoding" not in response.headers, path


def test_installing_twice_or_after_the_first_request_is_safe(tmp_path: Path) -> None:
    """The robot may have answered a request already: the stack is rebuilt, and installing again changes nothing."""
    app = _app(tmp_path)
    client = TestClient(app)
    client.get("/data")
    install_app_delivery(app)
    assert sum(getattr(m, "cls", None) is AppDelivery for m in app.user_middleware) == 1
    response = client.get("/static/deeplit_robotics/app.js", headers={"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    install_app_delivery(None)  # no web server: nothing to do
