"""Ledger (what we know) and state (what the applet reads).

The CLI can run while the daemon is running, so every read-modify-write of the
ledger takes an flock on a sidecar lock file and every write is atomic.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config, render

LEDGER_VERSION = 1
STATE_MEETING_LIMIT = 25


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def empty_ledger() -> dict[str, Any]:
    return {
        "version": LEDGER_VERSION,
        "meetings": {},
        "last_poll": "",
        "last_poll_ok": None,
        "last_error": "",
    }


def load_ledger() -> dict[str, Any]:
    if not config.LEDGER_PATH.is_file():
        return empty_ledger()
    try:
        data = json.loads(config.LEDGER_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return empty_ledger()
    if not isinstance(data, dict) or not isinstance(data.get("meetings"), dict):
        return empty_ledger()
    base = empty_ledger()
    base.update(data)
    return base


def save_ledger(ledger: dict[str, Any]) -> None:
    _write_atomic(config.LEDGER_PATH, json.dumps(ledger, indent=2, ensure_ascii=False) + "\n")


@contextmanager
def locked_ledger() -> Iterator[dict[str, Any]]:
    """Read-modify-write the ledger under an exclusive lock."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = config.DATA_DIR / "ledger.lock"
    with open(lock_path, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            ledger = load_ledger()
            yield ledger
            save_ledger(ledger)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def entry_for(ledger: dict[str, Any], meeting_id: str) -> dict[str, Any] | None:
    entry = ledger["meetings"].get(meeting_id)
    return entry if isinstance(entry, dict) else None


def new_entry(meeting: dict[str, Any]) -> dict[str, Any]:
    return {
        "meeting": meeting,
        "first_seen": now_iso(),
        "seen": False,
        "notified": False,
        "summary_notified": False,
        "downloads": {},
    }


def downloaded_kinds(entry: dict[str, Any]) -> dict[str, bool]:
    downloads = entry.get("downloads") or {}
    return {
        kind: bool(downloads.get(kind, {}).get("path")) and Path(downloads[kind]["path"]).exists()
        for kind in render.KINDS
    }


def sorted_meetings(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Newest first, silent/skipped ones included — the UI filters, not the store."""
    entries = [e for e in ledger["meetings"].values() if isinstance(e, dict) and e.get("meeting")]
    return sorted(entries, key=lambda e: (e["meeting"].get("date_ms") or 0), reverse=True)


def unseen_count(ledger: dict[str, Any]) -> int:
    return sum(1 for entry in sorted_meetings(ledger) if not entry.get("seen"))


def build_state(cfg: dict[str, Any], ledger: dict[str, Any], *, key_configured: bool) -> dict[str, Any]:
    meetings = []
    for entry in sorted_meetings(ledger)[:STATE_MEETING_LIMIT]:
        meeting = entry["meeting"]
        meetings.append(
            {
                "id": meeting["id"],
                "title": meeting["title"],
                "when": meeting["when"],
                "date_local": meeting["date_local"],
                "date_ms": meeting.get("date_ms") or 0,
                "duration": meeting["duration"],
                "url": meeting["url"],
                "seen": bool(entry.get("seen")),
                "silent": bool(meeting.get("silent")),
                "summary_ready": bool(meeting.get("summary_ready")),
                "downloaded": downloaded_kinds(entry),
            }
        )
    unseen = sum(1 for m in meetings if not m["seen"])
    return {
        "updated_at": now_iso(),
        "unseen": unseen,
        "total": len(ledger["meetings"]),
        "last_poll": ledger.get("last_poll", ""),
        "last_poll_ok": ledger.get("last_poll_ok"),
        "last_error": ledger.get("last_error", ""),
        "key_configured": key_configured,
        "port": int(cfg["port"]),
        "url": f"http://127.0.0.1:{int(cfg['port'])}/",
        "download_dir": str(config.dir_for(cfg, "transcript")),
        "poll_interval_minutes": int(cfg["poll_interval_minutes"]),
        "meetings": meetings,
    }


def write_state(cfg: dict[str, Any], ledger: dict[str, Any], *, key_configured: bool) -> dict[str, Any]:
    state = build_state(cfg, ledger, key_configured=key_configured)
    _write_atomic(config.STATE_PATH, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    return state


def read_state() -> dict[str, Any]:
    if not config.STATE_PATH.is_file():
        return {}
    try:
        return json.loads(config.STATE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        if config.LOG_PATH.exists() and config.LOG_PATH.stat().st_size > 1_000_000:
            config.LOG_PATH.replace(config.LOG_PATH.with_suffix(".log.1"))
        with config.LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass
