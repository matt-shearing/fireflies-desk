"""Desktop notifications via notify-send, with clickable actions.

`notify-send -A` implies --wait: the process lives until the user clicks an
action or the notification expires, and prints the chosen action id. That is
why every send runs on its own thread with a hard timeout — a notification the
user ignores must never wedge the poll loop.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable

ICON = Path(__file__).resolve().parent.parent / "share" / "fireflies-desk.svg"
APP_NAME = "Fireflies"
ACTION_TIMEOUT_SEC = 900


def available() -> bool:
    return shutil.which("notify-send") is not None


def send(
    title: str,
    body: str = "",
    *,
    urgency: str = "normal",
    actions: dict[str, str] | None = None,
    on_action: Callable[[str], None] | None = None,
    timeout_ms: int = 0,
) -> None:
    """Fire and forget. `actions` maps action id -> button label."""
    if not available():
        return

    command = ["notify-send", "-a", APP_NAME, "-u", urgency]
    if ICON.is_file():
        command += ["-i", str(ICON)]
    if timeout_ms:
        command += ["-t", str(timeout_ms)]
    for action_id, label in (actions or {}).items():
        command += ["-A", f"{action_id}={label}"]
    command += [title, body]

    def run() -> None:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=ACTION_TIMEOUT_SEC if actions else 20,
            )
        except (subprocess.TimeoutExpired, OSError):
            return
        chosen = (result.stdout or "").strip()
        if chosen and on_action:
            try:
                on_action(chosen)
            except Exception:  # noqa: BLE001 — a bad handler must not kill the thread
                pass

    threading.Thread(target=run, daemon=True, name="fireflies-notify").start()
