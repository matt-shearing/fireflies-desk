"""Loopback web app: static files plus a small JSON API.

Bound to 127.0.0.1 and Host-checked, because a browser on this machine is the
only thing that should ever reach it.
"""

from __future__ import annotations

import json
import os
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import api, config, core, render, store

WEB_DIR = Path(__file__).resolve().parent / "web"
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


def api_state(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the web UI renders, in one request."""
    cfg = cfg or config.load()
    ledger = store.load_ledger()
    key = config.api_key()

    meetings = []
    for entry in store.sorted_meetings(ledger):
        meeting = dict(entry["meeting"])
        downloads = entry.get("downloads") or {}
        meeting["seen"] = bool(entry.get("seen"))
        meeting["first_seen"] = entry.get("first_seen", "")
        meeting["downloads"] = {
            kind: {
                "path": info.get("path", ""),
                "at": info.get("at", ""),
                "exists": bool(info.get("path")) and Path(info["path"]).exists(),
            }
            for kind, info in downloads.items()
            if isinstance(info, dict)
        }
        meetings.append(meeting)

    return {
        "meetings": meetings,
        "config": cfg,
        "presets": config.presets(cfg),
        "status": {
            "key_configured": bool(key),
            "key_masked": config.masked_key(key),
            "key_file": str(config.key_path(cfg)),
            "last_poll": ledger.get("last_poll", ""),
            "last_poll_ok": ledger.get("last_poll_ok"),
            "last_error": ledger.get("last_error", ""),
            "unseen": store.unseen_count(ledger),
            "transcript_dir": str(config.dir_for(cfg, "transcript")),
            "summary_dir": str(config.dir_for(cfg, "summary")),
            "version": VERSION,
        },
    }


VERSION = "1.0.0"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fireflies-desk/" + VERSION

    # ------------------------------------------------------------- plumbing

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if self.server.verbose:  # type: ignore[attr-defined]
            store.log("http " + (fmt % args))

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host in ALLOWED_HOSTS or host == "":
            return True
        extra = {
            h.strip().lower()
            for h in os.environ.get("FIREFLIES_DESK_ALLOWED_HOSTS", "").split(",")
            if h.strip()
        }
        cfg_hosts = config.load().get("allowed_hosts") or []
        if isinstance(cfg_hosts, list):
            extra.update(str(h).strip().lower() for h in cfg_hosts if str(h).strip())
        return host.lower() in extra

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: Any, status: int = 200) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400) -> None:
        self._json({"ok": False, "error": message}, status)

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 1_000_000:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    # ----------------------------------------------------------------- GET

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._error("bad host", HTTPStatus.FORBIDDEN)
        path = self.path.split("?", 1)[0]

        if path == "/api/state":
            return self._json(api_state())
        if path == "/api/health":
            return self._json({"ok": True, "version": VERSION})
        if path.startswith("/api/"):
            return self._error("unknown endpoint", HTTPStatus.NOT_FOUND)

        name = "index.html" if path == "/" else path.lstrip("/")
        target = (WEB_DIR / name).resolve()
        if not target.is_file() or WEB_DIR.resolve() not in target.parents:
            return self._error("not found", HTTPStatus.NOT_FOUND)
        content_type = CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        return self._send(HTTPStatus.OK, target.read_bytes(), content_type)

    do_HEAD = do_GET

    # ---------------------------------------------------------------- POST

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._error("bad host", HTTPStatus.FORBIDDEN)
        path = self.path.split("?", 1)[0]
        body = self._body()
        cfg = config.load()

        try:
            if path == "/api/refresh":
                result = core.poll(cfg, notify_user=bool(body.get("notify", True)))
                payload = {
                    "ok": not result["error"],
                    "new": len(result["new"]),
                    "summaries": len(result["summaries_ready"]),
                    "listed": result["listed"],
                    "error": result["error"],
                    "state": api_state(cfg),
                }
                return self._json(payload, 200 if not result["error"] else 502)

            if path == "/api/download":
                meeting_id = str(body.get("id") or "").strip()
                if not meeting_id:
                    return self._error("missing meeting id")
                kinds = body.get("kinds") or list(render.KINDS)
                directory = str(body.get("dir") or "").strip() or None
                result = core.download(meeting_id, list(kinds), cfg=cfg, directory=directory)
                return self._json({"ok": True, **result, "state": api_state(cfg)})

            if path == "/api/seen":
                if body.get("all"):
                    touched = core.mark_seen(all_meetings=True, cfg=cfg)
                else:
                    touched = core.mark_seen(str(body.get("id") or ""), cfg=cfg)
                return self._json({"ok": True, "touched": touched, "state": api_state(cfg)})

            if path == "/api/config":
                updates = body.get("config") if isinstance(body.get("config"), dict) else body
                for key, value in list(updates.items()):
                    if key in config.DEFAULTS:
                        cfg[key] = config.coerce(key, value)
                saved = config.save(cfg)
                core.refresh_state(saved)
                self.server.reload_config()  # type: ignore[attr-defined]
                return self._json({"ok": True, "state": api_state(saved)})

            if path == "/api/key":
                key = str(body.get("key") or "").strip()
                if not key:
                    return self._error("missing key")
                core.set_key(key)
                core.refresh_state(cfg)
                return self._json({"ok": True, "state": api_state(cfg)})

            if path == "/api/reveal":
                core.reveal(str(body.get("path") or ""))
                return self._json({"ok": True})

            return self._error("unknown endpoint", HTTPStatus.NOT_FOUND)

        except core.NoKey as exc:
            return self._error(str(exc), HTTPStatus.PRECONDITION_REQUIRED)
        except api.FirefliesError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.auth else HTTPStatus.BAD_GATEWAY
            return self._error(str(exc), status)
        except (ValueError, OSError) as exc:
            return self._error(str(exc), HTTPStatus.BAD_REQUEST)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], *, verbose: bool = False):
        super().__init__(address, Handler)
        self.verbose = verbose
        self._config_dirty = threading.Event()

    def reload_config(self) -> None:
        self._config_dirty.set()

    def take_config_reload(self) -> bool:
        if self._config_dirty.is_set():
            self._config_dirty.clear()
            return True
        return False


def poll_loop(server: Server, stop: threading.Event) -> None:
    """Poll on the configured interval, waking early when settings change."""
    cfg = config.load()
    core.refresh_state(cfg)
    first = True
    while not stop.is_set():
        if first:
            first = False
        else:
            interval = max(60, int(cfg["poll_interval_minutes"]) * 60)
            deadline = time.monotonic() + interval
            while not stop.is_set() and time.monotonic() < deadline:
                stop.wait(2)
                if server.take_config_reload():
                    cfg = config.load()
                    break
        if stop.is_set():
            return
        cfg = config.load()
        try:
            core.poll(cfg)
        except Exception as exc:  # noqa: BLE001 — the loop outlives any single failure
            store.log(f"poll loop error: {exc}")


def serve(cfg: dict[str, Any] | None = None, *, poll: bool = True, verbose: bool = False) -> None:
    cfg = cfg or config.load()
    server = Server(("127.0.0.1", int(cfg["port"])), verbose=verbose)
    stop = threading.Event()
    if poll:
        threading.Thread(
            target=poll_loop, args=(server, stop), daemon=True, name="fireflies-poll"
        ).start()
    store.log(f"serving on http://127.0.0.1:{int(cfg['port'])}/")
    print(f"fireflies-desk listening on http://127.0.0.1:{int(cfg['port'])}/", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.shutdown()
        server.server_close()
