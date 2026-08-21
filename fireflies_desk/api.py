"""Fireflies GraphQL client (stdlib only).

Two queries, deliberately:

* LIST runs on every poll and is cheap — it never asks for sentences, so a
  poll costs one request no matter how many meetings came back.
* DETAIL runs only when something is actually downloaded, which is where the
  transcript body is needed.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config

LIST_QUERY = """
query Transcripts($fromDate: DateTime, $toDate: DateTime, $limit: Int, $skip: Int) {
  transcripts(fromDate: $fromDate, toDate: $toDate, limit: $limit, skip: $skip) {
    id
    title
    date
    dateString
    duration
    host_email
    organizer_email
    participants
    transcript_url
    meeting_attendees { displayName email name }
    meeting_info { summary_status silent_meeting }
    summary { overview short_summary short_overview gist bullet_gist shorthand_bullet keywords topics_discussed action_items }
  }
}
"""

DETAIL_QUERY = """
query Transcript($transcriptId: String!) {
  transcript(id: $transcriptId) {
    id
    title
    date
    dateString
    duration
    host_email
    organizer_email
    participants
    transcript_url
    audio_url
    video_url
    speakers { id name }
    meeting_attendees { displayName email name }
    meeting_info { summary_status silent_meeting }
    summary { overview short_summary short_overview gist bullet_gist shorthand_bullet keywords topics_discussed action_items outline }
    sentences { index speaker_name text raw_text start_time end_time }
  }
}
"""


class FirefliesError(RuntimeError):
    """Any failure talking to Fireflies. `auth` marks a bad/expired key."""

    def __init__(self, message: str, *, auth: bool = False, status: int = 0):
        super().__init__(message)
        self.auth = auth
        self.status = status


def _post(api_key: str, query: str, variables: dict[str, Any], timeout: int) -> dict[str, Any]:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    request = urllib.request.Request(
        config.API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "fireflies-desk/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise FirefliesError(
            f"HTTP {exc.code}: {detail}", auth=exc.code in (401, 403), status=exc.code
        ) from exc
    except urllib.error.URLError as exc:
        raise FirefliesError(f"network error: {exc.reason}") from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise FirefliesError(f"bad response: {exc}") from exc

    if errors := body.get("errors"):
        message = "; ".join(str(e.get("message", e)) for e in errors)
        blob = json.dumps(errors).lower()
        auth = any(word in blob for word in ("unauthorized", "invalid api key", "forbidden"))
        raise FirefliesError(message, auth=auth)
    return body.get("data") or {}


def iso_from_days(days: int) -> str:
    start = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    return start.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def list_transcripts(
    api_key: str, *, days: int = 30, limit: int = 50, max_pages: int = 10, timeout: int = 60
) -> list[dict[str, Any]]:
    from_date = iso_from_days(days)
    out: list[dict[str, Any]] = []
    skip = 0
    for _ in range(max_pages):
        data = _post(
            api_key,
            LIST_QUERY,
            {"fromDate": from_date, "limit": limit, "skip": skip},
            timeout,
        )
        batch = data.get("transcripts") or []
        out.extend(batch)
        if len(batch) < limit:
            break
        skip += limit
        time.sleep(0.3)
    return out


def get_transcript(api_key: str, transcript_id: str, *, timeout: int = 120) -> dict[str, Any]:
    data = _post(api_key, DETAIL_QUERY, {"transcriptId": transcript_id}, timeout)
    detail = data.get("transcript")
    if not detail:
        raise FirefliesError(f"transcript {transcript_id} not found")
    return detail


def verify_key(api_key: str, *, timeout: int = 30) -> None:
    """Raise FirefliesError if the key cannot list transcripts."""
    _post(api_key, LIST_QUERY, {"fromDate": iso_from_days(1), "limit": 1, "skip": 0}, timeout)
