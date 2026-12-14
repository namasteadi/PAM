"""Local HTTP server that capture sources (Chrome extension, later git hooks) post to.

Run with: uv run pam serve
"""

import hmac
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

from pam import config, db, events, worker

app = FastAPI(title="PAM", description="Personal Assistant Memory: local event intake")

# Security: any web page you visit can try to call localhost. Three guards:
# 1. Only answer to the local host names (blocks DNS rebinding).
# 2. Only the browser extension may call us cross-origin.
# 3. Every API call needs the local token (X-PAM-Token). A custom header also
#    forces a CORS preflight, which a normal web page can't pass.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.ALLOWED_HOSTS)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"chrome-extension://[a-p]{32}",
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-PAM-Token"],
)


def _token_ok(token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(token.encode(), config.api_token().encode())


def require_token(x_pam_token: str | None = Header(default=None)) -> None:
    if not _token_ok(x_pam_token):
        raise HTTPException(status_code=401, detail="missing or wrong X-PAM-Token; run `pam token`")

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
def health(x_pam_token: str | None = Header(default=None)) -> dict:
    """Open without a token, so the extension can tell "not running" from "not paired"."""
    conn().execute("SELECT 1")
    out: dict = {"ok": True, "paired": _token_ok(x_pam_token)}
    if out["paired"]:
        from pam import jev, slack_bot
        out["jev"] = config.JEV_MODE if jev.enabled() else "off"  # on = text goes to the cloud
        if slack_bot.watchdog is not None:
            out["slack"] = slack_bot.watchdog.status()
    return out


@app.post("/events", dependencies=[Depends(require_token)])
def create_event(event: EventIn) -> EventOut:
    result = events.store_event(
        conn(), event.source, event.url, event.title, event.text, created_at=event.created_at, once=event.once
    )
    if result.status == "stored":
        worker.submit(result.id)  # the agent loop looks at it in the background
    return EventOut(status=result.status, id=result.id, reason=result.reason)


@app.get("/recall", dependencies=[Depends(require_token)])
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
