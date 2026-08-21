"""Normalise Fireflies records and render them as Markdown.

Two files per meeting, both Obsidian-friendly: a summary that links to its
transcript, and a transcript with consecutive sentences from one speaker
folded into readable paragraphs.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

KINDS = ("transcript", "summary")

_SUMMARY_SECTIONS = (
    ("overview", "Overview"),
    ("short_overview", "Short overview"),
    ("short_summary", "Short summary"),
    ("gist", "Gist"),
    ("bullet_gist", "Bullet gist"),
    ("shorthand_bullet", "Shorthand"),
    ("outline", "Outline"),
    ("topics_discussed", "Topics discussed"),
    ("action_items", "Action items"),
    ("keywords", "Keywords"),
)


def slugify(title: str, max_len: int = 60) -> str:
    text = re.sub(r"[^\w\s-]", "", title or "", flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text.strip())
    text = re.sub(r"-+", "-", text).strip("-").lower()
    return (text[:max_len].rstrip("-")) or "untitled-meeting"


def _dt(date_ms: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(date_ms) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def iso_utc(date_ms: Any) -> str:
    moment = _dt(date_ms)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else ""


def local_date(date_ms: Any) -> str:
    moment = _dt(date_ms)
    return moment.astimezone().strftime("%Y-%m-%d") if moment else "undated"


def local_stamp(date_ms: Any) -> str:
    moment = _dt(date_ms)
    return moment.astimezone().strftime("%a %d %b %Y, %H:%M") if moment else "unknown date"


def attendees(record: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for person in record.get("meeting_attendees") or []:
        if not isinstance(person, dict):
            continue
        name = (person.get("displayName") or person.get("name") or "").strip()
        email = (person.get("email") or "").strip()
        if name and email and name.lower() != email.lower():
            out.append(f"{name} <{email}>")
        elif name or email:
            out.append(name or email)
    if not out:
        out = [str(p) for p in (record.get("participants") or []) if p]
    return out


def duration_text(minutes: Any) -> str:
    try:
        total = float(minutes)
    except (TypeError, ValueError):
        return "unknown"
    if total <= 0:
        return "0 min"
    hours, mins = divmod(int(round(total)), 60)
    return f"{hours}h {mins:02d}m" if hours else f"{mins} min"


def normalize(record: dict[str, Any]) -> dict[str, Any]:
    """The shape the ledger, the web app, and the applet all speak."""
    info = record.get("meeting_info") or {}
    status = str(info.get("summary_status") or "").strip()
    return {
        "id": str(record.get("id") or ""),
        "title": (record.get("title") or "Untitled meeting").strip(),
        "date_ms": record.get("date"),
        "date_iso": iso_utc(record.get("date")),
        "date_local": local_date(record.get("date")),
        "when": local_stamp(record.get("date")),
        "duration": duration_text(record.get("duration")),
        "duration_minutes": record.get("duration"),
        "host": (record.get("host_email") or "").strip(),
        "organizer": (record.get("organizer_email") or "").strip(),
        "attendees": attendees(record),
        "url": (record.get("transcript_url") or "").strip(),
        "summary_status": status,
        "summary_ready": bool(record.get("summary")) or status.lower() in ("processed", "skipped"),
        "silent": bool(info.get("silent_meeting")),
    }


def timecode(seconds: Any) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(max(0, total), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _yaml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_yaml_value(str(v)) for v in value) + "]"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def front_matter(meeting: dict[str, Any], kind: str, extra: dict[str, Any] | None = None) -> str:
    fields: dict[str, Any] = {
        "title": meeting["title"],
        "date": meeting["date_iso"] or meeting["date_local"],
        "kind": f"meeting-{kind}",
        "source": "fireflies",
        "meeting_id": meeting["id"],
        "duration": meeting["duration"],
    }
    if meeting["host"]:
        fields["host"] = meeting["host"]
    if meeting["attendees"]:
        fields["attendees"] = meeting["attendees"]
    if meeting["url"]:
        fields["fireflies_url"] = meeting["url"]
    fields.update(extra or {})
    lines = [f"{key}: {_yaml_value(value)}" for key, value in fields.items()]
    return "---\n" + "\n".join(lines) + "\n---\n"


def _header_block(meeting: dict[str, Any]) -> list[str]:
    lines = [
        f"**When:** {meeting['when']}",
        f"**Duration:** {meeting['duration']}",
    ]
    if meeting["attendees"]:
        lines.append("**Attendees:** " + ", ".join(meeting["attendees"]))
    if meeting["host"]:
        lines.append(f"**Host:** {meeting['host']}")
    if meeting["url"]:
        lines.append(f"**Fireflies:** {meeting['url']}")
    lines.append(f"**Meeting ID:** `{meeting['id']}`")
    return lines


def _paragraphs(sentences: list[dict[str, Any]] | None) -> list[tuple[str, str, str]]:
    """Fold consecutive sentences by the same speaker into (start, speaker, text)."""
    blocks: list[tuple[str, str, list[str]]] = []
    for sentence in sentences or []:
        text = (sentence.get("text") or sentence.get("raw_text") or "").strip()
        if not text:
            continue
        speaker = (sentence.get("speaker_name") or "Unknown").strip() or "Unknown"
        start = timecode(sentence.get("start_time"))
        if blocks and blocks[-1][1] == speaker:
            blocks[-1][2].append(text)
        else:
            blocks.append((start, speaker, [text]))
    return [(start, speaker, " ".join(parts)) for start, speaker, parts in blocks]


def _missing(kind: str, status: str) -> str:
    """Say which of the two reasons produced an empty file — they need
    different things from the reader. 'skipped' is Fireflies declining to
    process a meeting, usually a short one, and no amount of waiting fixes it."""
    state = (status or "").strip().lower()
    if state == "skipped":
        return (
            f"_Fireflies skipped this meeting, so there is no {kind}. That "
            f"usually means it was too short to process. The recording itself "
            f"is still in Fireflies._\n"
        )
    if state in ("processing", "pending", ""):
        return (
            f"_Fireflies is still processing this meeting, so the {kind} is "
            f"not ready yet. Download it again in a few minutes._\n"
        )
    return f"_Fireflies returned no {kind} for this meeting (status: {status})._\n"


def render_transcript(
    detail: dict[str, Any], *, include_timestamps: bool = True, with_front_matter: bool = True
) -> str:
    meeting = normalize(detail)
    parts: list[str] = []
    if with_front_matter:
        parts.append(front_matter(meeting, "transcript"))
    parts.append(f"# {meeting['title']} — Transcript\n")
    parts.append("\n".join(_header_block(meeting)) + "\n")
    parts.append("---\n")

    blocks = _paragraphs(detail.get("sentences"))
    if not blocks:
        parts.append(_missing("transcript", meeting["summary_status"]))
    else:
        body = []
        for start, speaker, text in blocks:
            prefix = f"`[{start}]` " if include_timestamps and start else ""
            body.append(f"{prefix}**{speaker}:** {text}")
        parts.append("\n\n".join(body) + "\n")
    return "\n".join(parts)


def render_summary(
    detail: dict[str, Any],
    *,
    transcript_link: str = "",
    with_front_matter: bool = True,
) -> str:
    meeting = normalize(detail)
    parts: list[str] = []
    if with_front_matter:
        parts.append(front_matter(meeting, "summary"))
    parts.append(f"# {meeting['title']} — Summary\n")
    parts.append("\n".join(_header_block(meeting)) + "\n")
    if transcript_link:
        parts.append(f"**Transcript:** [[{transcript_link}]]\n")
    parts.append("---\n")

    summary = detail.get("summary") or {}
    sections: list[str] = []
    for key, label in _SUMMARY_SECTIONS:
        value = summary.get(key)
        if not value:
            continue
        if isinstance(value, list):
            text = "\n".join(f"- {item}" for item in value if item)
        else:
            text = str(value).strip()
        if text:
            sections.append(f"## {label}\n\n{text}\n")
    if sections:
        parts.append("\n".join(sections))
    else:
        parts.append(_missing("summary", meeting["summary_status"]))
    return "\n".join(parts)


def filename(meeting: dict[str, Any], kind: str, template: str) -> str:
    stem = template.format(
        date=meeting["date_local"],
        slug=slugify(meeting["title"]),
        kind=kind,
        id=meeting["id"][:8],
        title=meeting["title"],
    )
    stem = re.sub(r"[/\\]+", "-", stem).strip() or f"{meeting['date_local']}-{kind}"
    return f"{stem}.md"
