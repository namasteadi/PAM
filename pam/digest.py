"""Hourly digest: send medium matches in one message instead of many pop-ups."""

import logging

import psycopg

from pam import notify

log = logging.getLogger("pam.digest")


def pending(conn: psycopg.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT s.id, p.title, p.url, p.created_at, s.reason, e.title
        FROM suggestions s
        JOIN events p ON p.id = s.past_event_id
        JOIN events e ON e.id = s.event_id
        WHERE s.decision = 'digest' AND s.digest_sent_at IS NULL
        ORDER BY s.score DESC, s.created_at
        """
    ).fetchall()
    keys = ["suggestion_id", "title", "url", "created_at", "reason", "now_title"]
    return [dict(zip(keys, r)) for r in rows]


def send(conn: psycopg.Connection) -> int:
    items = pending(conn)
    if items:
        posted = notify.digest(items)
        channel, ts = posted or (None, None)
        conn.execute("UPDATE suggestions SET digest_sent_at = now(), slack_channel = %s, slack_ts = %s "
                     "WHERE id = ANY(%s)", (channel, ts, [i["suggestion_id"] for i in items]))
        log.info("digest sent with %d items", len(items))
    return len(items)


def record_feedback(conn: psycopg.Connection, suggestion_id: int, value: int | None) -> bool:
    """value: 1 = 👍, -1 = 👎, None = take the rating back."""
    row = conn.execute(
        "UPDATE suggestions SET feedback = %s, feedback_at = CASE WHEN %s::int IS NULL THEN NULL ELSE now() END "
        "WHERE id = %s RETURNING id",
        (value, value, suggestion_id),
    ).fetchone()
    return row is not None


def suggestions_for_message(conn: psycopg.Connection, channel: str, ts: str) -> list[int]:
    """Which suggestions a Slack message showed (one for a pop-up, several for a digest)."""
    rows = conn.execute("SELECT id FROM suggestions WHERE slack_channel = %s AND slack_ts = %s ORDER BY id",
                        (channel, ts)).fetchall()
    return [r[0] for r in rows]
