"""Layered memory: compress raw events into summaries, daily notes and lasting facts.

    L0 events --(every 10 min)--> L1 sessions --(each evening)--> L2 daily notes --(weekly)--> L3 facts

Each layer is smaller and more meaningful than the one below it. Each job is a
plain function that does one pass and can be run by hand (`pam memory ...`) or
by the scheduler in `pam serve`. Every prompt does one short job and returns
typed JSON, which suits a local model.
"""

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import psycopg
from pydantic import BaseModel, Field

from tzlocal import get_localzone_name

from pam import compress, config, embed, llm

log = logging.getLogger("pam.memory")


def local_now() -> datetime:
    return datetime.now().astimezone()


# --- L1: session summaries ---------------------------------------------------

SESSION_SYSTEM = """You summarise one short block of a person's computer activity
(web pages, git commits, files, terminal commands) for their private memory.
Write 2-4 plain sentences in the second person ("You ...") saying what they were
working on and what they found or changed. Be specific: name tools, projects,
errors and decisions. Do not invent anything that is not in the activity.
project: the project or codebase this was mostly about, or null if unclear.
topics: 1-5 short lowercase topic tags."""


class SessionSummary(BaseModel):
    summary: str = Field(max_length=1200)
    project: str | None = Field(default=None, max_length=80)
    topics: list[str] = Field(default_factory=list, max_length=5)


def _block_start(ts: datetime) -> datetime:
    minutes = config.SESSION_MINUTES
    ts = ts.astimezone(timezone.utc)
    return ts.replace(minute=ts.minute - ts.minute % minutes, second=0, microsecond=0)


MAX_EVENTS_PER_BLOCK = 40  # a very busy block is summarised from its first 40 events


def _render_events(rows) -> str:
    """The prompt for one block. rows: (id, source, url, title, text, created_at, embedding).

    With PAM_COMPRESS on, near-copies (the same page or file saved again and again)
    are dropped first, and each event keeps only the sentences that relate to what
    the block is about, instead of its first 500 characters.
    """
    if not config.COMPRESS:
        items = rows[:MAX_EVENTS_PER_BLOCK]
        snippets = [" ".join(r[4].split())[:500] for r in items]
        dropped = 0
    else:
        keep = compress.dedup([r[6] for r in rows], config.COMPRESS_DUP_SIM)
        items = [rows[i] for i in keep][:MAX_EVENTS_PER_BLOCK]
        dropped = len(rows) - len(keep)
        topic = " ".join(r[3] or "" for r in items)
        snippets = [" ".join(compress.extract(r[4], f"{r[3] or ''} {topic}", config.COMPRESS_EVENT_CHARS).split())
                    for r in items]
    lines = [f"[{r[5].astimezone():%H:%M}] ({r[1]}) {r[3] or r[2] or ''}\n  {snip}" for r, snip in zip(items, snippets)]
    if dropped:
        lines.append(f"({dropped} more near-identical item(s) in this block were left out)")
    return "\n".join(lines)


def summarise_sessions(conn: psycopg.Connection, now: datetime | None = None,
                       max_blocks: int | None = None) -> int:
    """Summarise every finished 10-minute block that has unsummarised events. Returns sessions written."""
    now = now or local_now()
    rows = conn.execute(
        "SELECT id, source, url, title, text, created_at, embedding FROM events "
        "WHERE session_id IS NULL ORDER BY created_at"
    ).fetchall()
    blocks: dict[datetime, list] = defaultdict(list)
    for r in rows:
        blocks[_block_start(r[5])].append(r)

    written = 0
    block_len = timedelta(minutes=config.SESSION_MINUTES)
    for start in sorted(blocks)[: max_blocks or config.SESSION_MAX_BLOCKS_PER_RUN]:
        end = start + block_len
        if end > now:
            break  # the current block is still filling up
        result, secs = llm.ask(SESSION_SYSTEM, _render_events(blocks[start]), SessionSummary, kind="session")
        vector = embed.embed_document(None, result.summary)
        ids = [r[0] for r in blocks[start]]
        sid = conn.execute(
            """INSERT INTO sessions (started_at, ended_at, event_ids, project, topics, summary, embedding)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (started_at) DO UPDATE SET
                 event_ids = sessions.event_ids || EXCLUDED.event_ids,
                 summary = sessions.summary || ' ' || EXCLUDED.summary
               RETURNING id""",
            (start, end, ids, result.project, [t.lower() for t in result.topics], result.summary, vector),
        ).fetchone()[0]
        conn.execute("UPDATE events SET session_id = %s WHERE id = ANY(%s)", (sid, ids))
        log.info("session #%s %s (%d events, %.1fs): %s", sid, start.astimezone().strftime("%d %b %H:%M"),
                 len(ids), secs, result.summary[:100])
        written += 1
    return written


# --- L2: daily notes ---------------------------------------------------------

DAILY_SYSTEM = """You write a person's private daily work note from short summaries
of their activity during one day. Group the day by project (use "Other" for the
rest). For each project give 2-6 short bullet points saying what they did,
learned or decided. Then list open threads: things that looked unfinished
(empty if none). Be concrete and brief. Use only what is in the summaries."""


class ProjectSection(BaseModel):
    project: str = Field(max_length=80)
    bullets: list[str] = Field(max_length=8)


class DailyNote(BaseModel):
    sections: list[ProjectSection] = Field(max_length=10)
    open_threads: list[str] = Field(default_factory=list, max_length=8)

    def markdown(self) -> str:
        # The model returns structure; we render the markdown, so formatting never breaks.
        parts = []
        for sec in self.sections:
            parts.append(f"## {sec.project}\n" + "\n".join(f"- {b.strip()}" for b in sec.bullets))
        if self.open_threads:
            parts.append("## Open threads\n" + "\n".join(f"- {t.strip()}" for t in self.open_threads))
        return "\n\n".join(parts)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    from zoneinfo import ZoneInfo

    start = datetime.combine(day, datetime.min.time(), ZoneInfo(get_localzone_name()))
    return start, start + timedelta(days=1)


def daily_prompt(conn: psycopg.Connection, day: date) -> tuple[str, int] | None:
    """The daily-note prompt for one day and how many sessions it covers, or None if the day is empty."""
    start, end = _day_bounds(day)
    rows = conn.execute(
        "SELECT started_at, project, summary, embedding FROM sessions WHERE started_at >= %s AND started_at < %s "
        "ORDER BY started_at", (start, end)
    ).fetchall()
    if not rows:
        return None
    shown = rows
    if config.COMPRESS:  # drop sessions that repeat an earlier one almost word for word
        shown = [rows[i] for i in compress.dedup([r[3] for r in rows], config.COMPRESS_DUP_SIM)]
    text = "\n".join(f"[{s.astimezone():%H:%M}] ({p or 'unknown project'}) {summ}" for s, p, summ, _ in shown)
    return f"Day: {day:%A %d %B %Y}\n\n{text}", len(rows)


def write_daily_note(conn: psycopg.Connection, day: date) -> str | None:
    built = daily_prompt(conn, day)
    if built is None:
        return None
    prompt, session_count = built
    result, secs = llm.ask(DAILY_SYSTEM, prompt, DailyNote, kind="daily")
    note = result.markdown()
    vector = embed.embed_document(f"Daily note {day}", note)
    conn.execute(
        """INSERT INTO daily_notes (day, note, session_count, embedding) VALUES (%s, %s, %s, %s)
           ON CONFLICT (day) DO UPDATE SET note = EXCLUDED.note, session_count = EXCLUDED.session_count,
             embedding = EXCLUDED.embedding, updated_at = now()""",
        (day, note, session_count, vector),
    )
    log.info("daily note for %s from %d sessions (%.1fs)", day, session_count, secs)
    return note


def write_daily_notes(conn: psycopg.Connection, now: datetime | None = None) -> int:
    """Write today's note, and any past day whose sessions changed since its note was written."""
    now = now or local_now()
    days = conn.execute(
        """SELECT DISTINCT (s.started_at AT TIME ZONE %(tz)s)::date AS day
           FROM sessions s
           LEFT JOIN daily_notes d ON d.day = (s.started_at AT TIME ZONE %(tz)s)::date
           WHERE d.day IS NULL OR s.created_at > d.updated_at
           ORDER BY day""",
        {"tz": get_localzone_name()},
    ).fetchall()
    return sum(write_daily_note(conn, d) is not None for (d,) in days if d <= now.date())


# --- L3: lasting facts -------------------------------------------------------

FACTS_SYSTEM = """You maintain a short list of lasting facts about one person and
their work, for their private assistant. You get their existing facts and their
recent daily notes. Return facts that are stable and useful to remember for weeks:
projects they work on, tools and libraries they use, recurring topics, people they
work with, and clear preferences. Skip one-off details.

kind: project | tool | topic | person | preference | other
subject: the short name it is about (e.g. "PAM", "pgvector"); reuse the exact
  subject of an existing fact when it is about the same thing, so it gets updated
  instead of duplicated.
statement: one sentence.
Return only facts that are new or should be updated, at most 15."""


class Fact(BaseModel):
    kind: str = Field(pattern="^(project|tool|topic|person|preference|other)$")
    subject: str = Field(max_length=80)
    statement: str = Field(max_length=300)


class FactList(BaseModel):
    facts: list[Fact] = Field(max_length=15)


def _relevant_facts(conn, facts: list, today: date, days: int) -> list:
    """With PAM_COMPRESS on and many facts, show the job only those closest to this week's notes.

    A fact left out is not deleted, and the job still updates it if it returns
    the same subject (the INSERT below matches on kind + subject).
    """
    limit = config.COMPRESS_MAX_FACTS
    if not config.COMPRESS or len(facts) <= limit:
        return facts
    vecs = [f[3] for f in facts if f[3] is not None]
    note_vecs = [r[0] for r in conn.execute(
        "SELECT embedding FROM daily_notes WHERE day > %s AND embedding IS NOT NULL", (today - timedelta(days=days),)
    ).fetchall()]
    if not note_vecs or len(vecs) != len(facts):
        return facts[:limit]
    import numpy as np

    query = np.mean(np.stack([compress.as_array(v) for v in note_vecs]), axis=0)
    picked = sorted(compress.mmr(query, vecs, limit, lam=0.85))
    return [facts[i] for i in picked]


def facts_prompt(conn: psycopg.Connection, today: date, days: int = 7) -> str | None:
    """The facts-job prompt: existing facts plus recent daily notes, or None if there are no notes."""
    notes = conn.execute(
        "SELECT day, note FROM daily_notes WHERE day > %s ORDER BY day", (today - timedelta(days=days),)
    ).fetchall()
    if not notes:
        return None
    existing = conn.execute("SELECT kind, subject, statement, embedding FROM facts ORDER BY kind, subject").fetchall()
    existing = _relevant_facts(conn, existing, today, days)
    return ("Existing facts:\n" + ("\n".join(f"- [{k}] {s}: {st}" for k, s, st, _ in existing) or "(none)")
            + "\n\nRecent daily notes:\n\n" + "\n\n".join(f"# {d:%A %d %b}\n{n}" for d, n in notes))


def update_facts(conn: psycopg.Connection, days: int = 7, today: date | None = None) -> tuple[int, int]:
    """Read recent daily notes, add or update facts. Pinned facts are never changed. Returns (added, updated)."""
    today = today or local_now().date()
    prompt = facts_prompt(conn, today, days)
    if prompt is None:
        return 0, 0
    result, secs = llm.ask(FACTS_SYSTEM, prompt, FactList, kind="facts")

    added = updated = 0
    for f in result.facts:
        vector = embed.embed_document(f.subject, f.statement)
        row = conn.execute(
            """INSERT INTO facts (kind, subject, statement, first_seen, last_seen, embedding)
               VALUES (%(kind)s, %(subject)s, %(statement)s, %(today)s, %(today)s, %(v)s)
               ON CONFLICT (kind, lower(subject)) DO UPDATE SET
                 statement = CASE WHEN facts.pinned THEN facts.statement ELSE EXCLUDED.statement END,
                 embedding = CASE WHEN facts.pinned THEN facts.embedding ELSE EXCLUDED.embedding END,
                 last_seen = EXCLUDED.last_seen, updated_at = now()
               RETURNING (xmax = 0) AS inserted""",
            {"kind": f.kind, "subject": f.subject.strip(), "statement": f.statement.strip(), "today": today, "v": vector},
        ).fetchone()
        added += row[0]
        updated += not row[0]
    log.info("facts: %d added, %d updated (%.1fs)", added, updated, secs)
    return added, updated


def add_fact(conn: psycopg.Connection, kind: str, subject: str, statement: str) -> int:
    """A fact you write yourself: pinned, so the weekly job never overwrites it."""
    Fact(kind=kind, subject=subject, statement=statement)  # validate
    today = local_now().date()
    return conn.execute(
        """INSERT INTO facts (kind, subject, statement, first_seen, last_seen, pinned, embedding)
           VALUES (%s, %s, %s, %s, %s, true, %s)
           ON CONFLICT (kind, lower(subject)) DO UPDATE SET statement = EXCLUDED.statement,
             pinned = true, embedding = EXCLUDED.embedding, updated_at = now()
           RETURNING id""",
        (kind, subject, statement, today, today, embed.embed_document(subject, statement)),
    ).fetchone()[0]


# --- Retention ---------------------------------------------------------------

def apply_retention(conn: psycopg.Connection, days: int | None = None) -> int:
    """Delete raw events older than N days, but only once a session summary covers them."""
    days = days or config.RETENTION_DAYS
    n = conn.execute(
        "DELETE FROM events WHERE created_at < now() - make_interval(days => %s) AND session_id IS NOT NULL",
        (days,),
    ).rowcount
    if n:
        log.info("retention: deleted %d raw events older than %d days", n, days)
    return n
