"""Store and search events (memory layer L0)."""

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import psycopg

from pam import config, embed, filters


@dataclass
class StoreResult:
    status: str            # "stored", "skipped"
    id: int | None = None
    reason: str | None = None


@dataclass
class Forgettable:
    id: int
    source: str
    url: str | None
    title: str | None
    created_at: datetime


@dataclass
class Hit:
    id: int
    source: str
    url: str | None
    title: str | None
    created_at: datetime
    distance: float
    snippet: str


# Commits and terminal batches are short but meaningful; pages need more text.
MIN_CHARS_BY_SOURCE = {"git": 40, "terminal": 40}


def store_event(
    conn: psycopg.Connection,
    source: str,
    url: str | None,
    title: str | None,
    text: str,
    created_at: datetime | None = None,
    once: bool = False,
) -> StoreResult:
    """Observe -> filter -> embed -> save. Returns what happened and why.

    created_at: when it happened, if not now (e.g. importing old commits).
    once: the URL names something that never changes (a commit), so skip it
          if it was ever stored, not just in the last few minutes.
    """
    text = filters.normalize_whitespace(text)
    min_chars = MIN_CHARS_BY_SOURCE.get(source, config.MIN_TEXT_CHARS)
    if len(text) < min_chars:
        return StoreResult("skipped", reason=f"text shorter than {min_chars} chars")

    if url and once:
        seen = conn.execute("SELECT id FROM events WHERE url = %s LIMIT 1", (url,)).fetchone()
        if seen:
            return StoreResult("skipped", id=seen[0], reason="already stored")
    elif url:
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
        "INSERT INTO events (source, url, title, text, embedding, created_at) "
        "VALUES (%s, %s, %s, %s, %s, coalesce(%s, now())) RETURNING id",
        (source, url, title, text, vector, created_at),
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


def search_memory(conn: psycopg.Connection, query: str, limit: int = 5, source: str | None = None) -> list[Hit]:
    """Search raw events (L0) and session summaries (L1) together.

    Summaries survive after raw events are deleted, so old work stays findable.
    """
    hits = search(conn, query, limit=limit, source=source)
    if source in (None, "session"):
        qvec = embed.embed_query(query)
        rows = conn.execute(
            """SELECT id, started_at, project, summary, embedding <=> %(q)s AS distance
               FROM sessions WHERE embedding IS NOT NULL ORDER BY distance LIMIT %(limit)s""",
            {"q": qvec, "limit": limit},
        ).fetchall()
        for sid, started, project, summary, dist in rows:
            title = f"Work session {started.astimezone():%d %b %H:%M}" + (f" · {project}" if project else "")
            hits.append(Hit(-sid, "session", None, title, started, dist, summary))
    hits.sort(key=lambda h: h.distance)
    return hits[:limit]


def site_host(site: str) -> str:
    """What someone typed for --site ('Example.com', 'https://example.com/x') as a bare host."""
    site = site.strip().lower()
    if "://" not in site:
        site = "//" + site
    try:
        return (urlsplit(site).hostname or "").rstrip(".")
    except ValueError:
        return ""


def host_matches(url: str | None, site: str) -> bool:
    """True if url is on `site` or one of its subdomains. notexample.com is not on example.com."""
    wanted = site_host(site)
    if not url or not wanted:
        return False
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host == wanted or host.endswith("." + wanted)


def find_for_forget(conn: psycopg.Connection, *, url: str | None = None, site: str | None = None,
                    event_id: int | None = None) -> list[Forgettable]:
    """The raw events that `pam forget` would delete, oldest first. Give exactly one way to pick them."""
    if sum(x is not None for x in (url, site, event_id)) != 1:
        raise ValueError("give exactly one of url, site or event_id")
    select = "SELECT id, source, url, title, created_at FROM events "
    if event_id is not None:
        rows = conn.execute(select + "WHERE id = %s", (event_id,)).fetchall()
    elif url is not None:
        rows = conn.execute(select + "WHERE url = %s ORDER BY created_at, id", (url.strip(),)).fetchall()
    else:
        host = site_host(site)
        if not host:
            return []
        # Let the database narrow it down, then check the host properly: a substring match alone
        # would also catch notexample.com and links that merely mention the site.
        like = "%" + host.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = [r for r in conn.execute(select + "WHERE url ILIKE %s ORDER BY created_at, id", (like,)).fetchall()
                if host_matches(r[2], host)]
    return [Forgettable(*r) for r in rows]


def forget(conn: psycopg.Connection, ids: list[int]) -> int:
    """Delete raw events by id. Session summaries, daily notes and facts are left as they are."""
    return conn.execute("DELETE FROM events WHERE id = ANY(%s)", (ids,)).rowcount
