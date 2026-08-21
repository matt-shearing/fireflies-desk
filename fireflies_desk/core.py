"""What the daemon, the CLI, and the web API all actually do.

Everything here is safe to call from either process: ledger mutations happen
inside `store.locked_ledger()`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import api, config, notify, render, store

# Matched against window class OR title by omarchy-launch-or-focus. Plain
# "Fireflies" also matches any browser tab about fireflies.ai, so the match
# has to be the app window's own title.
WEBAPP_WINDOW_PATTERN = "Fireflies Desk"


class NoKey(RuntimeError):
    pass


# --------------------------------------------------------------------------- key


def require_key() -> str:
    key = config.api_key()
    if not key:
        raise NoKey(
            "No Fireflies API key configured. Open the web app and paste one, "
            "or run: fireflies-desk setup --key <KEY>"
        )
    return key


def set_key(key: str) -> Path:
    """Validate against the real API before writing anything to disk."""
    key = key.strip()
    if not key:
        raise ValueError("empty API key")
    api.verify_key(key)
    return config.save_api_key(key)


# ------------------------------------------------------------------------- poll


def poll(cfg: dict[str, Any] | None = None, *, notify_user: bool = True) -> dict[str, Any]:
    """One list request. Returns what changed."""
    cfg = cfg or config.load()
    result: dict[str, Any] = {"new": [], "summaries_ready": [], "error": "", "listed": 0}

    try:
        key = require_key()
    except NoKey as exc:
        result["error"] = str(exc)
        with store.locked_ledger() as ledger:
            ledger["last_poll"] = store.now_iso()
            ledger["last_poll_ok"] = False
            ledger["last_error"] = "no-api-key"
            store.write_state(cfg, ledger, key_configured=False)
        return result

    try:
        records = api.list_transcripts(key, days=int(cfg["lookback_days"]))
    except api.FirefliesError as exc:
        result["error"] = str(exc)
        with store.locked_ledger() as ledger:
            ledger["last_poll"] = store.now_iso()
            ledger["last_poll_ok"] = False
            ledger["last_error"] = str(exc)
            store.write_state(cfg, ledger, key_configured=True)
        store.log(f"poll failed: {exc}")
        return result

    result["listed"] = len(records)
    fresh: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    with store.locked_ledger() as ledger:
        for record in records:
            meeting = render.normalize(record)
            if not meeting["id"]:
                continue
            if meeting["silent"] and cfg["skip_silent"]:
                # Recorded, but nobody spoke — keep it in the ledger so it is
                # never announced twice, and never announce it once.
                entry = store.entry_for(ledger, meeting["id"]) or store.new_entry(meeting)
                entry["meeting"] = meeting
                entry["notified"] = True
                entry["seen"] = True
                ledger["meetings"][meeting["id"]] = entry
                continue

            entry = store.entry_for(ledger, meeting["id"])
            if entry is None:
                entry = store.new_entry(meeting)
                ledger["meetings"][meeting["id"]] = entry
                entry["notified"] = True
                fresh.append(meeting)
            else:
                was_ready = bool(entry["meeting"].get("summary_ready"))
                entry["meeting"] = meeting
                if meeting["summary_ready"] and not was_ready and not entry.get("summary_notified"):
                    entry["summary_notified"] = True
                    summaries.append(meeting)

        ledger["last_poll"] = store.now_iso()
        ledger["last_poll_ok"] = True
        ledger["last_error"] = ""
        store.write_state(cfg, ledger, key_configured=True)

    result["new"] = fresh
    result["summaries_ready"] = summaries

    if fresh or summaries:
        store.log(f"poll: {len(fresh)} new, {len(summaries)} summaries ready")

    if cfg["auto_download"]:
        for meeting in fresh + summaries:
            try:
                download(meeting["id"], cfg=cfg)
            except Exception as exc:  # noqa: BLE001 — one bad meeting must not stop the rest
                store.log(f"auto-download {meeting['id']} failed: {exc}")

    if notify_user and cfg["notify"]:
        for meeting in fresh:
            _notify_new(meeting, cfg)
        for meeting in summaries:
            _notify_summary(meeting, cfg)

    return result


def _notify_new(meeting: dict[str, Any], cfg: dict[str, Any]) -> None:
    body = f"{meeting['when']} · {meeting['duration']}"
    if cfg["auto_download"]:
        notify.send("New Fireflies recording", f"{meeting['title']}\n{body}\nSaved to your folder.")
        return

    actions = {"download": "Download", "open": "Open"} if cfg["notify_actions"] else None
    notify.send(
        "New Fireflies recording",
        f"{meeting['title']}\n{body}",
        actions=actions,
        on_action=lambda chosen: _handle_action(chosen, meeting["id"], cfg),
    )


def _notify_summary(meeting: dict[str, Any], cfg: dict[str, Any]) -> None:
    if cfg["auto_download"]:
        return
    actions = {"download": "Download", "open": "Open"} if cfg["notify_actions"] else None
    notify.send(
        "Fireflies summary ready",
        f"{meeting['title']}\n{meeting['when']}",
        actions=actions,
        on_action=lambda chosen: _handle_action(chosen, meeting["id"], cfg),
    )


def _handle_action(chosen: str, meeting_id: str, cfg: dict[str, Any]) -> None:
    if chosen == "download":
        try:
            written = download(meeting_id, cfg=cfg)["written"]
            names = "\n".join(Path(p).name for p in written)
            notify.send("Saved from Fireflies", names or "Nothing to save")
        except Exception as exc:  # noqa: BLE001
            notify.send("Fireflies download failed", str(exc), urgency="critical")
    elif chosen == "open":
        open_webapp(cfg, meeting_id=meeting_id)


# --------------------------------------------------------------------- download


def _unique_path(directory: Path, name: str, meeting_id: str, kind: str) -> Path:
    """Never clobber a file this meeting does not already own."""
    path = directory / name
    if not path.exists():
        return path
    ledger = store.load_ledger()
    entry = store.entry_for(ledger, meeting_id) or {}
    owned = (entry.get("downloads") or {}).get(kind, {}).get("path")
    if owned and Path(owned) == path:
        return path
    stem = path.stem
    return directory / f"{stem}-{meeting_id[:8]}{path.suffix}"


def download(
    meeting_id: str,
    kinds: list[str] | None = None,
    *,
    cfg: dict[str, Any] | None = None,
    directory: str | Path | None = None,
) -> dict[str, Any]:
    cfg = cfg or config.load()
    kinds = [k for k in (kinds or list(render.KINDS)) if k in render.KINDS]
    if not kinds:
        raise ValueError("nothing to download")

    key = require_key()
    detail = api.get_transcript(key, meeting_id)
    meeting = render.normalize(detail)
    template = str(cfg["filename_template"])
    transcript_name = render.filename(meeting, "transcript", template)

    written: list[str] = []
    for kind in kinds:
        target_dir = Path(directory).expanduser() if directory else config.dir_for(cfg, kind)
        target_dir.mkdir(parents=True, exist_ok=True)
        name = render.filename(meeting, kind, template)
        path = _unique_path(target_dir, name, meeting["id"], kind)

        if kind == "transcript":
            text = render.render_transcript(
                detail,
                include_timestamps=bool(cfg["include_timestamps"]),
                with_front_matter=bool(cfg["front_matter"]),
            )
        else:
            text = render.render_summary(
                detail,
                transcript_link=Path(transcript_name).stem,
                with_front_matter=bool(cfg["front_matter"]),
            )
        path.write_text(text, encoding="utf-8")
        written.append(str(path))

        with store.locked_ledger() as ledger:
            entry = store.entry_for(ledger, meeting["id"]) or store.new_entry(meeting)
            entry["meeting"] = meeting
            entry["seen"] = True
            entry.setdefault("downloads", {})[kind] = {
                "path": str(path),
                "at": store.now_iso(),
            }
            ledger["meetings"][meeting["id"]] = entry
            store.write_state(cfg, ledger, key_configured=True)

    store.log(f"downloaded {meeting['id']} -> {', '.join(written)}")
    return {"id": meeting["id"], "title": meeting["title"], "written": written}


# ------------------------------------------------------------------------- misc


def mark_seen(meeting_id: str = "", *, all_meetings: bool = False, cfg: dict[str, Any] | None = None) -> int:
    cfg = cfg or config.load()
    touched = 0
    with store.locked_ledger() as ledger:
        for mid, entry in ledger["meetings"].items():
            if not isinstance(entry, dict):
                continue
            if all_meetings or mid == meeting_id:
                if not entry.get("seen"):
                    entry["seen"] = True
                    touched += 1
        store.write_state(cfg, ledger, key_configured=bool(config.api_key()))
    return touched


def refresh_state(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or config.load()
    with store.locked_ledger() as ledger:
        return store.write_state(cfg, ledger, key_configured=bool(config.api_key()))


def webapp_url(cfg: dict[str, Any], meeting_id: str = "") -> str:
    url = f"http://127.0.0.1:{int(cfg['port'])}/"
    return f"{url}#meeting={meeting_id}" if meeting_id else url


def open_webapp(cfg: dict[str, Any] | None = None, *, meeting_id: str = "") -> None:
    cfg = cfg or config.load()
    url = webapp_url(cfg, meeting_id)
    if shutil.which("omarchy-launch-or-focus-webapp"):
        command = ["omarchy-launch-or-focus-webapp", WEBAPP_WINDOW_PATTERN, url]
    elif shutil.which("xdg-open"):
        command = ["xdg-open", url]
    else:
        return
    try:
        subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        store.log(f"open webapp failed: {exc}")


def reveal(path: str) -> None:
    """Open a downloaded file's folder in the file manager."""
    target = Path(path).expanduser()
    folder = target.parent if target.is_file() else target
    if shutil.which("xdg-open"):
        subprocess.Popen(
            ["xdg-open", str(folder)],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
