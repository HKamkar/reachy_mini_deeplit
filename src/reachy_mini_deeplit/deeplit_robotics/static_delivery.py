"""How the robot hands its web app to a browser: cached with a check, and compressed.

Pollen's SDK marks every answer of the app's web server `Cache-Control: no-store` (so apps sharing a port never mix
cached files). For the app's own files that means a phone downloads the whole app on every visit and the robot's
Raspberry Pi serves it every time. For the app (`/` and `/static/deeplit_robotics/`) this middleware says `no-cache`
instead: the browser keeps the files and asks each time whether they changed (an ETag check: a few hundred bytes
when nothing did), so a release is picked up at once. Text files (scripts, styles, SVG, the page) go gzip-compressed,
each compressed once and kept in memory, so the Pi's CPU is not spent on every request.
"""

import gzip
import logging
from typing import Any
from collections import OrderedDict
from collections.abc import Callable, Awaitable, MutableMapping

from starlette.middleware import Middleware


logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

APP_PREFIX = "/static/deeplit_robotics/"
COMPRESSIBLE = (
    "text/",
    "application/javascript",
    "application/json",
    "application/manifest+json",
    "image/svg+xml",
)
MIN_SIZE = 512
CACHE_ENTRIES = 256


def is_app_path(path: str) -> bool:
    """Return whether a path is the app's own: its page or a file under its static folder."""
    return path in ("/", "/index.html") or path.startswith((APP_PREFIX, "/deeplit_robotics/avatar/"))


class AppDelivery:
    """ASGI middleware for the app's own files: `no-cache` with an ETag check, and gzip for text."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the app; compressed bodies are kept per path and version (ETag) of the file."""
        self.app = app
        self._compressed: OrderedDict[tuple[str, str], bytes] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer the app's own files cacheable and compressed; pass everything else through untouched."""
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD") or not is_app_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        accepts_gzip = any(
            name == b"accept-encoding" and b"gzip" in value.lower() for name, value in scope.get("headers", [])
        )
        head = scope["method"] == "HEAD"
        start: Message | None = None
        body: list[bytes] = []

        async def wrapped_send(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                headers = [
                    (n, v) for n, v in message.get("headers", []) if n.lower() not in (b"cache-control", b"vary")
                ]
                headers += [(b"cache-control", b"no-cache"), (b"vary", b"Accept-Encoding")]
                message = {**message, "headers": headers}
                if message.get("status") == 200 and accepts_gzip and not head and _compressible(headers):
                    start = message  # held until the whole body is here
                    return
                await send(message)
                return
            if start is None or message["type"] != "http.response.body":
                await send(message)
                return
            body.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            await self._send_compressed(scope["path"], start, b"".join(body), send)

        await self.app(scope, receive, wrapped_send)

    async def _send_compressed(self, path: str, start: Message, raw: bytes, send: Send) -> None:
        headers = start["headers"]
        if len(raw) < MIN_SIZE:
            await send(start)
            await send({"type": "http.response.body", "body": raw})
            return
        etag = next((v.decode() for n, v in headers if n.lower() == b"etag"), "")
        key = (path, etag or str(hash(raw)))
        packed = self._compressed.get(key)
        if packed is None:
            packed = gzip.compress(raw, compresslevel=6, mtime=0)
            self._compressed[key] = packed
            while len(self._compressed) > CACHE_ENTRIES:
                self._compressed.popitem(last=False)
        else:
            self._compressed.move_to_end(key)
        headers = [(n, v) for n, v in headers if n.lower() not in (b"content-length", b"etag")]
        headers += [(b"content-encoding", b"gzip"), (b"content-length", str(len(packed)).encode())]
        if etag:
            # The compressed copy is another representation of the same file: a weak tag, still matched by the
            # server's If-None-Match check (Starlette compares tags without W/).
            headers.append((b"etag", (etag if etag.startswith("W/") else f"W/{etag}").encode()))
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": packed})


def _compressible(headers: list[tuple[bytes, bytes]]) -> bool:
    content_type = next((v.decode().lower() for n, v in headers if n.lower() == b"content-type"), "")
    already = any(n.lower() == b"content-encoding" for n, _ in headers)
    return not already and content_type.startswith(COMPRESSIBLE)


def install_app_delivery(settings_app: Any) -> None:
    """Put AppDelivery outside every other middleware of the app's web server (outside Pollen's no-store).

    Starlette builds its middleware stack on the first request and then refuses add_middleware; the robot may
    already have answered one by now, so the middleware goes into the list directly and the stack is rebuilt for
    the next request (requests in flight finish on the old one).
    """
    if settings_app is None or not hasattr(settings_app, "user_middleware"):
        return
    if any(getattr(m, "cls", None) is AppDelivery for m in settings_app.user_middleware):
        return
    settings_app.user_middleware.insert(0, Middleware(AppDelivery))
    settings_app.middleware_stack = None
    logger.info("The web app's files are served cacheable (no-cache with ETag) and gzip-compressed")
