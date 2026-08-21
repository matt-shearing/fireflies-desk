"""Command line for fireflies-desk — also the bar applet's back end.

Anything that changes state prefers the running daemon (so its poll timer,
notification actions, and in-memory config stay in step) and falls back to
doing the work in-process when the daemon is not running.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import api, config, core, render, server, store


# ------------------------------------------------------------------ daemon IPC


def daemon_call(path: str, payload: dict[str, Any] | None = None, *, timeout: float = 90.0) -> dict[str, Any] | None:
    cfg = config.load()
    url = f"http://127.0.0.1:{int(cfg['port'])}{path}"
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{int(cfg['port'])}"},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def daemon_running() -> bool:
    return daemon_call("/api/health", timeout=2.0) is not None


# --------------------------------------------------------------------- helpers


def resolve_id(token: str) -> str:
    """Accept a full id, an unambiguous prefix, or 'latest'."""
    token = (token or "").strip()
    ledger = store.load_ledger()
    meetings = store.sorted_meetings(ledger)
    if not token or token == "latest":
        if not meetings:
            raise SystemExit("no meetings known yet — run: fireflies-desk poll")
        return meetings[0]["meeting"]["id"]
    if token in ledger["meetings"]:
        return token
    matches = [e["meeting"]["id"] for e in meetings if e["meeting"]["id"].startswith(token)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise SystemExit(f"'{token}' matches {len(matches)} meetings — use a longer id")
    return token  # let the API decide; it may be newer than the ledger


def print_meetings(entries: list[dict[str, Any]], limit: int) -> None:
    if not entries:
        print("No meetings in the ledger yet. Run: fireflies-desk poll")
        return
    for entry in entries[:limit]:
        meeting = entry["meeting"]
        got = store.downloaded_kinds(entry)
        marks = ("T" if got["transcript"] else "·") + ("S" if got["summary"] else "·")
        flag = " " if entry.get("seen") else "*"
        print(
            f"{flag} {meeting['id'][:12]}  {meeting['date_local']}  [{marks}]  "
            f"{meeting['duration']:>8}  {meeting['title']}"
        )
    if not any(e.get("seen") for e in entries[:limit]):
        pass
    print("\n* = unseen   [T]ranscript / [S]ummary already downloaded", file=sys.stderr)


# -------------------------------------------------------------------- commands


def cmd_serve(args: argparse.Namespace) -> int:
    cfg = config.load()
    if args.port:
        cfg["port"] = config.coerce("port", args.port)
    server.serve(cfg, poll=not args.no_poll, verbose=args.verbose)
    return 0


def cmd_poll(args: argparse.Namespace) -> int:
    if not args.local:
        response = daemon_call("/api/refresh", {"notify": not args.quiet})
        if response is not None:
            if response.get("error"):
                print(f"poll failed: {response['error']}", file=sys.stderr)
                return 1
            print(f"listed {response.get('listed', 0)}, new {response.get('new', 0)}")
            return 0
    result = core.poll(notify_user=not args.quiet)
    if result["error"]:
        print(f"poll failed: {result['error']}", file=sys.stderr)
        return 1
    print(f"listed {result['listed']}, new {len(result['new'])}, "
          f"summaries ready {len(result['summaries_ready'])}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ledger = store.load_ledger()
    entries = store.sorted_meetings(ledger)
    if args.unseen:
        entries = [e for e in entries if not e.get("seen")]
    if args.json:
        print(json.dumps([e["meeting"] | {"seen": e.get("seen", False)} for e in entries[: args.limit]], indent=2))
        return 0
    print_meetings(entries, args.limit)
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    kinds = []
    if args.transcript:
        kinds.append("transcript")
    if args.summary:
        kinds.append("summary")
    kinds = kinds or list(render.KINDS)
    meeting_id = resolve_id(args.id)

    payload = {"id": meeting_id, "kinds": kinds}
    if args.dir:
        payload["dir"] = str(Path(args.dir).expanduser())

    response = None if args.local else daemon_call("/api/download", payload)
    if response is None:
        try:
            result = core.download(
                meeting_id, kinds, directory=payload.get("dir")
            )
        except (core.NoKey, api.FirefliesError, OSError) as exc:
            print(f"download failed: {exc}", file=sys.stderr)
            return 1
    else:
        if not response.get("ok"):
            print(f"download failed: {response.get('error', 'unknown error')}", file=sys.stderr)
            return 1
        result = response

    for path in result.get("written", []):
        print(path)
    return 0


def cmd_seen(args: argparse.Namespace) -> int:
    payload = {"all": True} if args.all else {"id": resolve_id(args.id or "latest")}
    if daemon_call("/api/seen", payload) is None:
        touched = core.mark_seen(payload.get("id", ""), all_meetings=args.all)
    else:
        touched = -1
    print("marked seen" if touched != 0 else "nothing to mark")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = config.load()
    core.refresh_state(cfg)
    state = store.read_state()
    state["daemon_running"] = daemon_running()
    if args.json:
        print(json.dumps(state, indent=2))
        return 0
    key = "configured" if state.get("key_configured") else "MISSING"
    print(f"daemon      : {'running' if state['daemon_running'] else 'stopped'}")
    print(f"web app     : {state.get('url', '')}")
    print(f"api key     : {key} ({config.masked_key() or 'none'})")
    print(f"unseen      : {state.get('unseen', 0)} of {state.get('total', 0)} meetings")
    if state.get("last_error") == "no-api-key":
        print("last poll   : waiting for an API key")
    else:
        print(f"last poll   : {state.get('last_poll') or 'never'}"
              f"{'' if state.get('last_poll_ok') in (True, None) else '  (FAILED)'}")
        if state.get("last_error"):
            print(f"last error  : {state['last_error']}")
    print(f"downloads to: {state.get('download_dir', '')}")
    print(f"poll every  : {state.get('poll_interval_minutes', '?')} min")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    meeting_id = resolve_id(args.id) if args.id else ""
    core.open_webapp(meeting_id=meeting_id)
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    key = args.key
    if key == "-":
        key = sys.stdin.read().strip()
    if not key:
        try:
            import getpass

            key = getpass.getpass("Fireflies API key (app.fireflies.ai → Integrations): ").strip()
        except (EOFError, KeyboardInterrupt):
            return 1
    try:
        path = core.set_key(key)
    except api.FirefliesError as exc:
        print(f"key rejected by Fireflies: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"key verified and saved to {path}")
    core.refresh_state()
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    cfg = config.load()
    if not args.set:
        print(json.dumps(cfg, indent=2))
        return 0
    for pair in args.set:
        if "=" not in pair:
            print(f"expected key=value, got '{pair}'", file=sys.stderr)
            return 1
        key, value = pair.split("=", 1)
        key = key.strip()
        if key not in config.DEFAULTS:
            print(f"unknown setting '{key}'. Known: {', '.join(sorted(config.DEFAULTS))}", file=sys.stderr)
            return 1
        cfg[key] = config.coerce(key, value)
    saved = config.save(cfg)
    daemon_call("/api/config", {"config": saved}, timeout=5.0)
    core.refresh_state(saved)
    print(json.dumps(saved, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fireflies-desk",
        description="Local Fireflies meeting inbox: watch for new recordings, "
        "save Markdown transcripts and summaries where you want them.",
    )
    subs = parser.add_subparsers(dest="command", required=True)

    p = subs.add_parser("serve", help="run the daemon (web app + poller)")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--no-poll", action="store_true", help="serve the UI without polling")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = subs.add_parser("poll", help="check Fireflies for new recordings now")
    p.add_argument("--quiet", action="store_true", help="do not send desktop notifications")
    p.add_argument("--local", action="store_true", help="poll in this process, not via the daemon")
    p.set_defaults(func=cmd_poll)

    p = subs.add_parser("list", help="list known meetings, newest first")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--unseen", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = subs.add_parser("download", help="save Markdown for a meeting")
    p.add_argument("id", nargs="?", default="latest", help="meeting id, id prefix, or 'latest'")
    p.add_argument("--transcript", action="store_true", help="transcript only")
    p.add_argument("--summary", action="store_true", help="summary only")
    p.add_argument("--dir", help="override the destination folder for this download")
    p.add_argument("--local", action="store_true")
    p.set_defaults(func=cmd_download)

    p = subs.add_parser("seen", help="clear the new-recording badge")
    p.add_argument("id", nargs="?")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_seen)

    p = subs.add_parser("status", help="what the daemon knows right now")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = subs.add_parser("open", help="open the web app (optionally on one meeting)")
    p.add_argument("id", nargs="?")
    p.set_defaults(func=cmd_open)

    p = subs.add_parser("setup", help="store and verify the Fireflies API key")
    p.add_argument("--key", default="", help="the key, or - to read stdin")
    p.set_defaults(func=cmd_setup)

    p = subs.add_parser("config", help="show or change settings")
    p.add_argument("--set", action="append", metavar="KEY=VALUE")
    p.set_defaults(func=cmd_config)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except core.NoKey as exc:
        print(str(exc), file=sys.stderr)
        return 2
