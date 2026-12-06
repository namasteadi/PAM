"""Layered memory end to end, with the real local model."""

from datetime import datetime, timedelta

from pam import events, memory

PAGES = [
    # (minutes after 10:00 yesterday, source, url, title, text)
    (1, "browser", "https://example.com/hnsw", "pgvector HNSW indexes",
     "HNSW indexes in pgvector: m and ef_construction control build quality; ef_search trades recall for speed. " * 3),
    (4, "git", "https://github.com/x/pam/commit/abc", "pam: Add HNSW index on events.embedding",
     "Repository: pam\nCommit: Add HNSW index on events.embedding\n\nFiles changed:\n db/001_events.sql | 4 ++++"),
    (7, "browser", "https://example.com/psycopg", "Using pgvector with psycopg 3",
     "Call register_vector(conn) so numpy arrays are sent as the vector type when inserting embeddings. " * 3),
    (31, "browser", "https://example.com/socket-mode", "Slack Socket Mode with Bolt for Python",
     "Socket Mode lets a Slack bot receive events over a websocket, so it can run on a laptop without a public URL. " * 3),
]


def seed(conn, day_offset=1):
    base = (datetime.now().astimezone() - timedelta(days=day_offset)).replace(hour=10, minute=0, second=0,
                                                                                microsecond=0)
    for minutes, source, url, title, text in PAGES:
        r = events.store_event(conn, source, url, title, text, created_at=base + timedelta(minutes=minutes))
        assert r.status == "stored", r
    return base


def test_sessions_daily_note_facts_and_retention(clean_db):
    conn = clean_db
    base = seed(conn)

    # L1: two 10-minute blocks (10:00 and 10:30), every event linked to one.
    assert memory.summarise_sessions(conn) == 2
    assert conn.execute("SELECT count(*) FROM events WHERE session_id IS NULL").fetchone()[0] == 0
    summary, topics = conn.execute("SELECT summary, topics FROM sessions ORDER BY started_at").fetchone()
    assert "pgvector" in summary.lower() or "hnsw" in summary.lower()
    assert memory.summarise_sessions(conn) == 0  # nothing new

    # Session summaries are searchable alongside raw events.
    hits = events.search_memory(conn, "what did I do with vector indexes", limit=10)
    assert any(h.source == "session" for h in hits)

    # L2: one note for that day, with markdown headings.
    assert memory.write_daily_notes(conn) == 1
    note = conn.execute("SELECT note FROM daily_notes WHERE day = %s", (base.date(),)).fetchone()[0]
    assert "##" in note and ("pgvector" in note.lower() or "hnsw" in note.lower())
    assert memory.write_daily_notes(conn) == 0  # unchanged day is not rewritten

    # L3: facts are distilled, then a pinned fact you wrote is never overwritten.
    fid = memory.add_fact(conn, "tool", "pgvector", "I use pgvector with HNSW indexes for all vector search.")
    added, updated = memory.update_facts(conn, today=base.date() + timedelta(days=1))
    assert added + updated > 0
    assert conn.execute("SELECT statement FROM facts WHERE id = %s", (fid,)).fetchone()[0].startswith("I use pgvector")
    kinds = {k for (k,) in conn.execute("SELECT kind FROM facts").fetchall()}
    assert kinds <= {"project", "tool", "topic", "person", "preference", "other"}

    # Retention: summarised raw events older than N days go; summaries, notes and facts stay.
    conn.execute("UPDATE events SET created_at = created_at - interval '100 days'")
    conn.execute("INSERT INTO events (source, title, text, created_at) VALUES ('manual', 'unsummarised', 'x', now() - interval '100 days')")
    assert memory.apply_retention(conn, days=90) == len(PAGES)
    assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 1  # the unsummarised one is kept
    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM daily_notes").fetchone()[0] == 1


def test_current_block_waits(clean_db):
    events.store_event(clean_db, "browser", "https://example.com/now", "Now", PAGES[0][4])
    assert memory.summarise_sessions(clean_db) == 0  # this 10-minute block isn't over yet
