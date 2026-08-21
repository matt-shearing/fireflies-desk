"""A stand-in Fireflies GraphQL endpoint so the tests exercise real HTTP.

The dataset is a module global the tests mutate between polls, which is how a
new recording appearing (or a summary finishing) gets simulated.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_KEY = "ff-good-key-0123456789abcdef"
DATASET: list[dict] = []
REQUESTS: list[str] = []


def make_meeting(mid: str, title: str, date_ms: int, *, silent=False, summary=True, sentences=3):
    return {
        "id": mid,
        "title": title,
        "date": date_ms,
        "dateString": "",
        "duration": 42.0,
        "host_email": "you@example.com",
        "organizer_email": "you@example.com",
        "participants": ["you@example.com", "sam@example.com"],
        "transcript_url": f"https://app.fireflies.ai/view/{mid}",
        "audio_url": "",
        "video_url": "",
        "speakers": [{"id": "1", "name": "Matt"}, {"id": "2", "name": "Dave"}],
        "meeting_attendees": [
            {"displayName": "Alex Rivera", "email": "you@example.com", "name": "Alex"},
            {"displayName": "Sam Okoye", "email": "sam@example.com", "name": "Sam"},
        ],
        "meeting_info": {
            "summary_status": "processed" if summary else "processing",
            "silent_meeting": silent,
        },
        "summary": (
            {
                "overview": "Discussed the thing at length.",
                "short_summary": "The thing.",
                "short_overview": "",
                "gist": "",
                "bullet_gist": "- point one\n- point two",
                "shorthand_bullet": "",
                "keywords": ["thing", "contract"],
                "topics_discussed": ["thing"],
                "action_items": "**Matt**\n- send the draft",
                "outline": "1. Opening\n2. The thing",
            }
            if summary
            else None
        ),
        "sentences": [
            {
                "index": i,
                "speaker_name": "Alex" if i % 2 == 0 else "Sam",
                "text": f"Sentence number {i} about the thing.",
                "raw_text": "",
                "start_time": 3.0 * i,
                "end_time": 3.0 * i + 2.5,
            }
            for i in range(sentences)
        ],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # silence
        return

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode())
        query = payload.get("query", "")
        REQUESTS.append("list" if "query Transcripts" in query else "detail")

        if auth != f"Bearer {GOOD_KEY}":
            return self._json({"errors": [{"message": "Unauthorized: invalid api key"}]}, 401)

        if "query Transcripts" in query:
            limit = payload["variables"].get("limit", 50)
            skip = payload["variables"].get("skip", 0)
            rows = []
            for meeting in DATASET[skip: skip + limit]:
                row = {k: v for k, v in meeting.items() if k not in ("sentences", "speakers", "audio_url", "video_url")}
                if row.get("summary"):
                    row["summary"] = {k: v for k, v in row["summary"].items() if k != "outline"}
                rows.append(row)
            return self._json({"data": {"transcripts": rows}})

        wanted = payload["variables"].get("transcriptId")
        for meeting in DATASET:
            if meeting["id"] == wanted:
                return self._json({"data": {"transcript": meeting}})
        return self._json({"errors": [{"message": "not found"}]})


def start() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/graphql"
