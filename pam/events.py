"""Store and search events (memory layer L0)."""

from dataclasses import dataclass
from datetime import datetime

import psycopg

from pam import config, embed, filters


@dataclass
class StoreResult:
    status: str            # "stored", "skipped"
    id: int | None = None
    reason: str | None = None


@dataclass
class Hit:
    id: int
    source: str
    url: str | None
    title: str | None
    created_at: datetime
    distance: float
    snippet: str


def store_event(conn: psycopg.Connection, source: str, url: str | None, title: str | None, text: str) -> StoreResult:
    """Observe -> filter -> embed -> save. Returns what happened and why."""
    text = filters.normalize_whitespace(text)
    if filters.too_short(text):
        return StoreResult("skipped", reason=f"text shorter than {config.MIN_TEXT_CHARS} chars")

    if url:
        recent = conn.execute(
            "SELECT id FROM events WHERE url = %s AND created_at > now() - make_interval(mins => %s) LIMIT 1",
            (url, config.DEDUP_MINUTES),
        ).fetchone()
        if recent:
            return StoreResult("skipped", id=recent[0], reason="same URL stored recently")

    text = filters.redact_secrets(text)
    title = filters.redact_secrets(title) if title else title
    vector = embed.embed_document(title, text)

    row = conn.execute(
        "INSERT INTO events (source, url, title, text, embedding) VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (source, url, title, text, vector),
    ).fetchone()
    return StoreResult("stored", id=row[0])


def search(conn: psycopg.Connection, query: str, limit: int = 5, source: str | None = None) -> list[Hit]:
    """Semantic search: embed the query, return the nearest events by cosine distance.

    Several visits to the same URL are collapsed to the closest one.
    Note: DISTINCT ON means Postgres compares the query against every row
    instead of using the HNSW index. That is fast up to tens of thousands of
    rows; past that, search the index first (ORDER BY ... LIMIT 50) and dedupe after.
    """
    qvec = embed.embed_query(query)
    rows = conn.execute(
        """
        SELECT id, source, url, title, created_at, distance, left(text, 240) FROM (
            SELECT DISTINCT ON (coalesce(url, id::text))
                   id, source, url, title, created_at, text,
                   embedding <=> %(q)s AS distance
            FROM events
            WHERE embedding IS NOT NULL
              AND (%(source)s::text IS NULL OR source = %(source)s)
            ORDER BY coalesce(url, id::text), embedding <=> %(q)s
        ) best
        ORDER BY distance
        LIMIT %(limit)s
        """,
        {"q": qvec, "source": source, "limit": limit},
    ).fetchall()
    return [Hit(*r) for r in rows]
