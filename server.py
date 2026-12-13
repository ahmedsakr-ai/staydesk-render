"""Host glue for the StayDesk demo on a host that keeps one process alive.

The app's own code is not touched: this file sits beside a checkout of the app
in ./app (see build.sh) and serves it the way the Vercel deployment does, with
one difference that the demo bar already promises: each visitor gets their own
copy of the seeded SQLite database.

    cookie sd_sid  ->  <STATE_DIR>/v-<sid>.db   (a copy of the seeded template)

Because the process stays up, a visitor's copy stays put between requests and
the in-memory hub for that visitor is reused. A cold start (first request after
a restart) rebuilds the template; visitor copies from before the restart are
gone, so a visitor simply gets a fresh copy.
"""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(HERE, "app")
sys.path.insert(0, APP_DIR)

from data.database import Database            # noqa: E402
from data.seed import seed                    # noqa: E402
from logic.exceptions import ValidationError  # noqa: E402
from logic.hub import StayHub                 # noqa: E402
from ui.api import build_routes               # noqa: E402

WEB_DIR = os.path.join(APP_DIR, "web")
STATE_DIR = os.environ.get("STATE_DIR") or os.path.join(tempfile.gettempdir(), "staydesk")
TEMPLATE = os.path.join(STATE_DIR, "template.db")
COOKIE = "sd_sid"
MAX_VISITORS = 400

BAR = ('<div id="demo-copy-bar" style="position:fixed;left:0;right:0;bottom:0;z-index:2147483000;'
       'background:#4f46e5;color:#fff;font:600 13px/1.45 system-ui,-apple-system,'
       '&quot;Segoe UI&quot;,sans-serif;padding:9px 14px;text-align:center">Demo copy: every room, '
       'guest, booking and price here is made up. Each visitor gets their own copy, what you enter '
       'stays in that copy only and is not shared, and it can reset at any time.</div>'
       '<style>body{padding-bottom:66px}#toasts{bottom:86px}</style>')

_LOCK = threading.Lock()
_HUBS: dict = {}


def build_template() -> None:
    """Create the seeded database every visitor's copy starts from."""
    os.makedirs(STATE_DIR, exist_ok=True)
    if os.path.exists(TEMPLATE):
        return
    tmp = TEMPLATE + ".%d.tmp" % os.getpid()
    seed(tmp)
    os.replace(tmp, TEMPLATE)


def visitor_path(sid: str) -> str:
    path = os.path.join(STATE_DIR, "v-%s.db" % sid)
    if not os.path.exists(path):
        build_template()
        shutil.copyfile(TEMPLATE, path)
    return path


def hub_for(sid: str) -> StayHub:
    hub = _HUBS.get(sid)
    if hub is None:
        if len(_HUBS) >= MAX_VISITORS:
            _HUBS.clear()
        hub = StayHub(Database(visitor_path(sid)))
        _HUBS[sid] = hub
    return hub


class Handler(BaseHTTPRequestHandler):
    server_version = "StayDesk/1.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # ---------------------------------------------------------------- output
    def _send(self, status: int, payload: bytes, ctype: str, cookie: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, data, cookie: str | None = None) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", cookie)

    # ------------------------------------------------------------- visitors
    def _sid(self) -> tuple:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and value:
                return value, None
        sid = secrets.token_hex(16)
        return sid, "%s=%s; Path=/; Max-Age=604800; HttpOnly; SameSite=Lax" % (COOKIE, sid)

    # ---------------------------------------------------------------- routes
    def _api(self, method: str) -> None:
        sid, cookie = self._sid()
        url = urlparse(self.path)
        hub = hub_for(sid)
        handler = build_routes(hub).get(url.path)
        if handler is None:
            self._json(404, {"error": "Unknown action"}, cookie)
            return
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body: dict = {}
        if method == "POST":
            size = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(size) if size else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                self._json(400, {"error": "Bad request body"}, cookie)
                return
        try:
            with _LOCK:
                result = handler(query, body)
        except ValidationError as exc:
            self._json(400, {"error": str(exc), "rule": getattr(exc, "rule", "")}, cookie)
            return
        except Exception as exc:  # noqa: BLE001 - same shape as the app's own server
            self._json(500, {"error": "Something went wrong: %s" % exc}, cookie)
            return
        self._json(200, result, cookie)

    def _static(self) -> None:
        path = urlparse(self.path).path
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(WEB_DIR, path.lstrip("/")))
        if not full.startswith(WEB_DIR) or not os.path.isfile(full):
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            data = fh.read()
        if os.path.basename(full) == "index.html":
            data = data.decode("utf-8").replace("<body>", "<body>" + BAR, 1).encode("utf-8")
        self._send(200, data, ctype)

    def do_GET(self) -> None:
        if urlparse(self.path).path.startswith("/api/"):
            self._api("GET")
        elif urlparse(self.path).path == "/healthz":
            self._send(200, b"ok", "text/plain; charset=utf-8")
        else:
            self._static()

    def do_POST(self) -> None:
        if urlparse(self.path).path.startswith("/api/"):
            self._api("POST")
        else:
            self._send(404, b"Not found", "text/plain; charset=utf-8")


def main() -> int:
    build_template()
    port = int(os.environ.get("PORT") or 10000)
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("StayDesk demo on 0.0.0.0:%d, visitor copies in %s" % (port, STATE_DIR), flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
