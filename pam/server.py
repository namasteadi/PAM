"""Local HTTP server that capture sources (Chrome extension, later git hooks) post to.

Run with: uv run pam serve
"""

from datetime import datetime
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from pam import db, events, worker

app = FastAPI(title="PAM", description="Personal Assistant Memory: local event intake")

# Only the browser extension needs to call us cross-origin. Requests from the
# extension's background worker carry a chrome-extension:// origin.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"chrome-extension://.*",
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

_conn = None


def conn():
    global _conn
    if _conn is None or _conn.closed:
        _conn = db.connect()
    return _conn


class EventIn(BaseModel):
    source: Literal["browser", "git", "file", "terminal", "manual"] = "browser"
    url: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, max_length=1000)
    text: str = Field(max_length=2_000_000)
    created_at: datetime | None = None   # when it happened, if not now
    once: bool = False                   # URL names something immutable (e.g. a commit)


class EventOut(BaseModel):
    status: str
    id: int | None = None
    reason: str | None = None


@app.get("/health")
def health() -> dict:
    conn().execute("SELECT 1")
    from pam import slack_bot
    out: dict = {"ok": True}
    if slack_bot.watchdog is not None:
        out["slack"] = slack_bot.watchdog.status()
    return out


@app.post("/events")
def create_event(event: EventIn) -> EventOut:
    result = events.store_event(
        conn(), event.source, event.url, event.title, event.text, created_at=event.created_at, once=event.once
    )
    if result.status == "stored":
        worker.submit(result.id)  # the agent loop looks at it in the background
    return EventOut(status=result.status, id=result.id, reason=result.reason)


@app.get("/recall")
def recall(q: str, limit: int = 5) -> list[dict]:
    return [
        {
            "id": h.id,
            "title": h.title,
            "url": h.url,
            "created_at": h.created_at.isoformat(),
            "distance": round(h.distance, 4),
        }
        for h in events.search(conn(), q, limit)
    ]
