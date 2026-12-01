"""Paths, defaults, config file, and Fireflies API key handling.

Every path can be redirected with an environment variable so the test suite
can run the whole daemon against a throwaway HOME-like tree.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

APP = "fireflies-desk"


def _dir(env: str, default: Path) -> Path:
    override = os.environ.get(env, "").strip()
    return Path(override).expanduser() if override else default


CONFIG_DIR = _dir("FIREFLIES_DESK_CONFIG_DIR", Path.home() / ".config" / APP)
DATA_DIR = _dir("FIREFLIES_DESK_DATA_DIR", Path.home() / ".local" / "share" / APP)
STATE_DIR = _dir("FIREFLIES_DESK_STATE_DIR", Path.home() / ".local" / "state" / APP)

CONFIG_PATH = CONFIG_DIR / "config.json"
LEDGER_PATH = DATA_DIR / "ledger.json"
STATE_PATH = STATE_DIR / "state.json"
LOG_PATH = STATE_DIR / "daemon.log"

# Where the API key lives. `key_file` in config.json points at an existing
# env-style file instead, for people who already keep the key somewhere.
KEY_ENV_FILE = _dir("FIREFLIES_DESK_KEY_ENV", CONFIG_DIR / "env")
KEY_RAW_FILE = _dir("FIREFLIES_DESK_KEY_FILE", CONFIG_DIR / "api_key")

API_URL = os.environ.get("FIREFLIES_DESK_API_URL", "https://api.fireflies.ai/graphql")

DEFAULTS: dict[str, Any] = {
    # Where downloads land. Blank transcript_dir/summary_dir means "use download_dir".
    "download_dir": "~/Documents/Meetings",
    "transcript_dir": "",
    "summary_dir": "",
    "filename_template": "{date}-{slug}-{kind}",
    "port": 8787,
    "poll_interval_minutes": 10,
    "lookback_days": 30,
    "auto_download": False,
    "notify": True,
    "notify_actions": True,
    "skip_silent": True,
    "include_timestamps": True,
    "front_matter": True,
    # Read the key from an env-style file you already have, e.g. one your other
    # tooling reads. Blank means use this app's own key file.
    "key_file": "",
    # Extra one-click destinations in the web app. [{"label": ..., "path": ...}]
    "dir_presets": [],
    # Extra Host header values allowed beyond loopback (e.g. a Tailscale Serve hostname).
    "allowed_hosts": [],
}

# Offered as one-click destinations in the web UI unless config supplies its own.
DIR_PRESETS = [
    {"label": "Documents · Meetings", "path": "~/Documents/Meetings"},
    {"label": "Notes · Meetings", "path": "~/Notes/Meetings"},
    {"label": "Downloads", "path": "~/Downloads"},
]

_KEY_LINE = re.compile(r"^\s*(?:export\s+)?FIREFLIES_API_KEY\s*=\s*(.*?)\s*$")


def load() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.is_file():
        try:
            stored = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                for key, value in stored.items():
                    if key in DEFAULTS:
                        cfg[key] = value
        except (json.JSONDecodeError, OSError):
            pass
    return cfg


def save(cfg: dict[str, Any]) -> dict[str, Any]:
    clean = {k: cfg[k] for k in DEFAULTS if k in cfg}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    return clean


def coerce(key: str, raw: Any) -> Any:
    """Coerce a value from JSON/CLI text into the type the default declares."""
    default = DEFAULTS[key]
    if isinstance(default, list):
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return default
        if not isinstance(raw, list):
            return default
        return [
            {"label": str(item.get("label", "")), "path": str(item.get("path", ""))}
            for item in raw
            if isinstance(item, dict) and item.get("path")
        ]
    if isinstance(default, bool):
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        value = int(raw)
        if key == "port":
            return min(65535, max(1024, value))
        if key == "poll_interval_minutes":
            return min(1440, max(1, value))
        if key == "lookback_days":
            return min(365, max(1, value))
        return value
    return str(raw).strip()


def expand(path_str: str) -> Path:
    return Path(os.path.expandvars(str(path_str))).expanduser()


def dir_for(cfg: dict[str, Any], kind: str) -> Path:
    """Destination directory for 'transcript' or 'summary'."""
    specific = str(cfg.get(f"{kind}_dir", "") or "").strip()
    return expand(specific or cfg["download_dir"])


def key_path(cfg: dict[str, Any] | None = None) -> Path:
    """The env-style file the key is read from and written to."""
    cfg = cfg if cfg is not None else load()
    configured = str(cfg.get("key_file", "") or "").strip()
    return expand(configured) if configured else KEY_ENV_FILE


def presets(cfg: dict[str, Any] | None = None) -> list[dict[str, str]]:
    cfg = cfg if cfg is not None else load()
    return list(cfg.get("dir_presets") or []) or DIR_PRESETS


def _key_from(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("#"):
                continue
            if match := _KEY_LINE.match(line):
                return match.group(1).strip().strip("'\"")
    except OSError:
        pass
    return ""


def api_key() -> str:
    """First match wins: env var, the configured key file, this app's own files."""
    if key := os.environ.get("FIREFLIES_API_KEY", "").strip():
        return key
    if key := _key_from(key_path()):
        return key
    if KEY_ENV_FILE.is_file():
        try:
            for line in KEY_ENV_FILE.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("#"):
                    continue
                if match := _KEY_LINE.match(line):
                    return match.group(1).strip().strip("'\"")
        except OSError:
            pass
    if KEY_RAW_FILE.is_file():
        try:
            return KEY_RAW_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return ""


def save_api_key(key: str) -> Path:
    """Write the key into the key file, preserving any other variables in it."""
    key = key.strip()
    if not key:
        raise ValueError("empty API key")

    target = key_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target.parent, 0o700)

    lines: list[str] = []
    if target.is_file():
        lines = target.read_text(encoding="utf-8").splitlines()

    replaced = False
    for i, line in enumerate(lines):
        if _KEY_LINE.match(line) and not line.strip().startswith("#"):
            lines[i] = f"FIREFLIES_API_KEY={key}"
            replaced = True
            break
    if not replaced:
        lines.append(f"FIREFLIES_API_KEY={key}")

    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(target)
    return target


def masked_key(key: str = "") -> str:
    key = key or api_key()
    if not key:
        return ""
    return f"{key[:4]}…{key[-4:]}" if len(key) > 12 else "…"
