"""The agent loop: observe -> retrieve -> judge -> act -> (learn).

Every new event runs once through `process_event`. Each step is a plain
function so you can read, test and change it on its own.

  1. Observe   a new page was stored (with its embedding) by events.store_event
  2. Retrieve  find the closest *past* items in pgvector (older than 24 h,
               never suggested before, not the same URL)
  3. Judge     ask the local model whether the best few would actually help
  4. Act       strong + no recent pop-up -> notify now; medium -> hourly digest;
               weak -> drop. Every decision is written to `suggestions`.
  5. Learn     your 👍/👎 is stored on the suggestion, and tuning.py nudges
               the thresholds used in steps 2 and 4 (Phase 5)
"""

import logging
from dataclasses import dataclass
from datetime import datetime

import psycopg

from pam import config, judge, notify, tuning

log = logging.getLogger("pam.agent")


@dataclass
class Event:
    id: int
    source: str
    url: str | None
    title: str | None
    text: str
    created_at: datetime
    embedding: object


@dataclass
class Candidate:
    id: int
    url: str | None
    title: str | None
    text: str
    created_at: datetime
    similarity: float


@dataclass
class Outcome:
    decision: str            # notify | digest | drop
    why: str
    suggestion_id: int | None = None
    past: Candidate | None = None
    verdict: judge.Verdict | None = None


def load_event(conn: psycopg.Connection, event_id: int) -> Event | None:
    row = conn.execute(
        "SELECT id, source, url, title, text, created_at, embedding FROM events WHERE id = %s", (event_id,)
    ).fetchone()
    return Event(*row) if row else None


# --- 2. Retrieve -------------------------------------------------------------

def retrieve(conn: psycopg.Connection, event: Event, min_similarity: float | None = None) -> list[Candidate]:
    if min_similarity is None:
        min_similarity = tuning.current(conn).min_similarity
    rows = conn.execute(
        """
        SELECT id, url, title, text, created_at, 1 - (embedding <=> %(v)s) AS similarity
        FROM events
        WHERE embedding IS NOT NULL
          AND id <> %(id)s
          AND created_at < %(now)s - make_interval(secs => %(exclude)s)
          AND url IS DISTINCT FROM %(url)s
          AND id NOT IN (SELECT past_event_id FROM suggestions
                         WHERE decision IN ('notify', 'digest') AND past_event_id IS NOT NULL)
        ORDER BY embedding <=> %(v)s
        LIMIT %(k)s
        """,
        {
            "v": event.embedding,
            "id": event.id,
            "now": event.created_at,
            "exclude": config.AGENT_EXCLUDE_HOURS * 3600,
            "url": event.url,
            "k": config.AGENT_CANDIDATES,
        },
    ).fetchall()
    return [Candidate(*r) for r in rows if r[5] >= min_similarity]


# --- 3. Judge ----------------------------------------------------------------

def judge_best(event: Event, candidates: list[Candidate]) -> tuple[Candidate, judge.Verdict, float] | None:
    """Ask the model about the top few candidates; keep the highest-scoring useful one."""
    now = judge.Item(event.title, event.url, event.text)
    best = None
    for c in candidates[: config.AGENT_JUDGE_TOP]:
        past = judge.Item(c.title, c.url, c.text, when=c.created_at.astimezone().strftime("%d %b %Y"))
        verdict, secs = judge.judge(now, past)
        log.info("judge #%s vs past #%s: useful=%s score=%.2f (%.1fs) %s",
                 event.id, c.id, verdict.useful, verdict.score, secs, verdict.reason)
        if best is None or (verdict.useful, verdict.score) > (best[1].useful, best[1].score):
            best = (c, verdict, secs)
    return best


# --- 4. Act ------------------------------------------------------------------

def recently_notified(conn: psycopg.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM suggestions WHERE decision = 'notify' "
        "AND created_at > now() - make_interval(secs => %s) LIMIT 1",
        (config.NOTIFY_COOLDOWN_MIN * 60,),
    ).fetchone()
    return row is not None


def decide(conn: psycopg.Connection, verdict: judge.Verdict,
           t: tuning.Thresholds | None = None) -> tuple[str, str]:
    t = t or tuning.current(conn)
    if not verdict.useful or verdict.score < t.digest_score:
        return "drop", f"judge said not useful enough (score {verdict.score:.2f})"
    if verdict.score >= t.notify_score:
        if recently_notified(conn):
            return "digest", f"strong match but a pop-up was shown in the last {config.NOTIFY_COOLDOWN_MIN:.0f} min"
        return "notify", f"strong match (score {verdict.score:.2f})"
    return "digest", f"medium match (score {verdict.score:.2f})"


def record(conn, event: Event, past: Candidate | None, verdict: judge.Verdict | None,
           decision: str, why: str, secs: float | None) -> int:
    return conn.execute(
        """INSERT INTO suggestions (event_id, past_event_id, similarity, useful, score, reason, decision, why, judge_seconds)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (event.id, past.id if past else None, past.similarity if past else None,
         verdict.useful if verdict else None, verdict.score if verdict else None,
         verdict.reason if verdict else None, decision, why, secs),
    ).fetchone()[0]


# --- The loop ----------------------------------------------------------------

def process_event(conn: psycopg.Connection, event_id: int, send: bool = True) -> Outcome:
    event = load_event(conn, event_id)
    if event is None:
        return Outcome("drop", "event not found")

    t = tuning.current(conn)
    candidates = retrieve(conn, event, t.min_similarity)
    if not candidates:
        # Not recorded: most pages have no close past match, and that's normal.
        log.info("event #%s: no past item above similarity %.2f", event.id, t.min_similarity)
        return Outcome("drop", "no similar past items")

    past, verdict, secs = judge_best(event, candidates)
    decision, why = decide(conn, verdict, t)
    sid = record(conn, event, past, verdict, decision, why, secs)
    log.info("event #%s -> %s (suggestion #%s): %s", event.id, decision, sid, why)

    if decision == "notify" and send:
        posted = notify.suggestion(sid, past.title, past.url, past.created_at, verdict.reason)
        if posted:
            conn.execute("UPDATE suggestions SET slack_channel = %s, slack_ts = %s WHERE id = %s", (*posted, sid))
    return Outcome(decision, why, sid, past, verdict)
