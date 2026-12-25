"""Layered memory through pgvector and the local deterministic model, no Ollama."""

from datetime import datetime, timedelta, timezone

from pam import cli, events, memory


def day_at_ten(days_ago=1):
    base = (datetime.now().astimezone() - timedelta(days=days_ago)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    # Sessions are aligned to UTC; keep local dates stable in fractional-offset zones.
    return base - timedelta(minutes=base.astimezone(timezone.utc).minute % 10)


def store(conn, when, title):
    result = events.store_event(conn, "manual", None, title, f"Synthetic activity about {title}. " * 20,
                                created_at=when)
    assert result.status == "stored", result
    return result.id


def session(summary, project="offline project"):
    return {"summary": summary, "project": project, "topics": ["Testing"]}


def note(bullet):
    return {"sections": [{"project": "offline project", "bullets": [bullet]}], "open_threads": []}


def chat_requests(model):
    return [body for path, body in model.requests if path == "/v1/chat/completions"]


def sessions(conn):
    return conn.execute(
        "SELECT id, started_at, ended_at, event_ids, project, topics, summary FROM sessions ORDER BY started_at"
    ).fetchall()


def event_links(conn):
    return dict(conn.execute("SELECT id, session_id FROM events ORDER BY id").fetchall())


def daily_notes(conn):
    return conn.execute(
        "SELECT day, note, session_count, updated_at FROM daily_notes ORDER BY day"
    ).fetchall()


def facts(conn):
    return conn.execute(
        "SELECT id, subject, statement, pinned, first_seen, last_seen, embedding::text FROM facts ORDER BY id"
    ).fetchall()


def test_sessions_group_finished_blocks_and_are_idempotent(clean_db, fake_model):
    conn = clean_db
    base = day_at_ten()
    first = store(conn, base + timedelta(minutes=1), "First event")
    second = store(conn, base + timedelta(minutes=9), "Second event")
    third = store(conn, base + timedelta(minutes=10), "Third event")
    fourth = store(conn, base + timedelta(minutes=15), "Fourth event")
    pending = store(conn, base + timedelta(minutes=21), "Current block")
    fake_model.queue_chat(session("First block summary"), session("Second block summary"))

    now = base + timedelta(minutes=22)
    assert memory.summarise_sessions(conn, now=now) == 2
    rows = sessions(conn)
    assert len(rows) == 2
    left, right = rows
    assert left[1:] == (base, base + timedelta(minutes=10), [first, second],
                        "offline project", ["testing"], "First block summary")
    assert right[1:] == (base + timedelta(minutes=10), base + timedelta(minutes=20),
                         [third, fourth], "offline project", ["testing"], "Second block summary")
    assert event_links(conn) == {first: left[0], second: left[0], third: right[0],
                                 fourth: right[0], pending: None}
    assert len(chat_requests(fake_model)) == 2
    assert memory.summarise_sessions(conn, now=now) == 0
    assert sessions(conn) == rows
    assert len(chat_requests(fake_model)) == 2


def test_late_event_appends_to_existing_session(clean_db, fake_model):
    conn = clean_db
    base = day_at_ten()
    original = store(conn, base + timedelta(minutes=2), "Original event")
    fake_model.queue_chat(session("Original session summary"))
    now = base + timedelta(minutes=20)
    assert memory.summarise_sessions(conn, now=now) == 1
    before = sessions(conn)[0]

    late = store(conn, base + timedelta(minutes=8), "Late event")
    fake_model.queue_chat(session("Late event summary"))
    assert memory.summarise_sessions(conn, now=now) == 1
    assert sessions(conn) == [(*before[:3], [original, late], *before[4:6],
                               "Original session summary Late event summary")]
    assert event_links(conn) == {original: before[0], late: before[0]}
    assert "Late event" in chat_requests(fake_model)[-1]["messages"][-1]["content"]
    assert memory.summarise_sessions(conn, now=now) == 0
    assert len(chat_requests(fake_model)) == 2


def test_daily_note_rewrites_only_day_with_new_sessions(clean_db, fake_model):
    conn = clean_db
    base = day_at_ten()
    previous = base - timedelta(days=1)
    store(conn, previous, "Previous day")
    store(conn, base, "First session today")
    now = base + timedelta(hours=2)
    assert memory.summarise_sessions(conn, now=now) == 2
    fake_model.queue_chat(note("Previous day note"), note("Initial note"))
    assert memory.write_daily_notes(conn, now=now) == 2
    before = daily_notes(conn)
    assert [(row[0], row[1], row[2]) for row in before] == [
        (previous.date(), "## offline project\n- Previous day note", 1),
        (base.date(), "## offline project\n- Initial note", 1),
    ]
    calls = len(chat_requests(fake_model))
    assert memory.write_daily_notes(conn, now=now) == 0
    assert daily_notes(conn) == before
    assert len(chat_requests(fake_model)) == calls

    store(conn, base + timedelta(minutes=20), "Second session today")
    assert memory.summarise_sessions(conn, now=now) == 1
    fake_model.queue_chat(note("Updated note"))
    assert memory.write_daily_notes(conn, now=now) == 1
    after = daily_notes(conn)
    assert after[0] == before[0]  # another day's note is untouched
    assert after[1][:3] == (base.date(), "## offline project\n- Updated note", 2)
    calls = len(chat_requests(fake_model))
    assert memory.write_daily_notes(conn, now=now) == 0
    assert daily_notes(conn) == after
    assert len(chat_requests(fake_model)) == calls


def test_facts_are_added_updated_and_pinned_facts_are_preserved(clean_db, fake_model):
    conn = clean_db
    base = day_at_ten()
    store(conn, base, "Daily work")
    assert memory.summarise_sessions(conn, now=base + timedelta(hours=1)) == 1
    assert memory.write_daily_notes(conn, now=base + timedelta(hours=1)) == 1
    today = base.date() + timedelta(days=1)
    fake_model.queue_chat({"facts": [{"kind": "tool", "subject": "VectorDB", "statement": "Uses version one"}]})
    assert memory.update_facts(conn, today=today) == (1, 0)
    original = facts(conn)[0]
    pinned_id = memory.add_fact(conn, "preference", "Editor", "Keep my manually written preference")
    pinned = next(row for row in facts(conn) if row[0] == pinned_id)
    assert pinned[3] is True

    later = today + timedelta(days=1)
    fake_model.queue_chat({"facts": [
        {"kind": "tool", "subject": "vectordb", "statement": "Uses version two"},
        {"kind": "preference", "subject": "editor", "statement": "Replace this pinned statement"},
        {"kind": "topic", "subject": "Testing", "statement": "Writes offline tests"},
    ]})
    assert memory.update_facts(conn, today=later) == (1, 2)
    updated = facts(conn)
    assert len(updated) == 3  # case-insensitive subjects update rather than duplicate
    row = next(row for row in updated if row[0] == original[0])
    assert row[:6] == (original[0], "VectorDB", "Uses version two", False, today, later)
    assert row[6] != original[6]
    still_pinned = next(row for row in updated if row[0] == pinned_id)
    assert still_pinned[:5] == pinned[:5]
    assert still_pinned[6] == pinned[6]  # keep the original embedding, not just its text
    added = next(row for row in updated if row[1] == "Testing")
    assert added[2:6] == ("Writes offline tests", False, later, later)


def test_retention_deletes_only_old_summarised_events_and_recall_keeps_memory(clean_db, fake_model, capsys):
    conn = clean_db
    old = day_at_ten(100)
    recent = day_at_ten()
    removed = [store(conn, old, "Old one"), store(conn, old + timedelta(minutes=1), "Old two")]
    recent_linked = store(conn, recent, "Recent summarised")
    old_summary = "Vector index historical work"
    fake_model.queue_chat(session(old_summary, "historical project"), session("Recent calendar work", "recent project"))
    now = recent + timedelta(hours=1)
    assert memory.summarise_sessions(conn, now=now) == 2
    assert memory.write_daily_notes(conn, now=now) == 2
    assert memory.update_facts(conn, today=recent.date() + timedelta(days=1)) == (1, 0)
    old_unlinked = store(conn, old + timedelta(minutes=2), "Unprocessed old activity")
    recent_unlinked = store(conn, recent + timedelta(minutes=2), "Unprocessed recent activity")
    before_sessions, before_notes, before_facts = sessions(conn), daily_notes(conn), facts(conn)
    before_links = event_links(conn)
    assert before_links[old_unlinked] is None
    assert before_links[recent_unlinked] is None
    assert all(before_links[eid] is not None for eid in removed + [recent_linked])

    assert memory.apply_retention(conn, days=90) == len(removed)
    assert event_links(conn) == {eid: sid for eid, sid in before_links.items() if eid not in removed}
    assert sessions(conn) == before_sessions
    assert daily_notes(conn) == before_notes
    assert facts(conn) == before_facts
    assert memory.apply_retention(conn, days=90) == 0

    # The actual CLI opens the isolated database using the same local model.
    cli.main(["recall", "--source", "session", "-n", "1", old_summary])
    output = capsys.readouterr().out
    assert "historical project" in output
    assert old_summary in output
    assert "100% match" in output
    assert "recent project" not in output


def test_clean_db_clears_all_memory_layers(db_conn, request):
    # Seed each layer before invoking the fixture; no test-order dependency.
    day = datetime(2001, 1, 1).astimezone()
    db_conn.execute("""INSERT INTO sessions (started_at, ended_at, event_ids, summary)
                       VALUES (%s, %s, '{}', 'leftover summary')""", (day, day))
    db_conn.execute("INSERT INTO daily_notes (day, note, session_count) VALUES (%s, 'leftover note', 1)",
                    (day.date(),))
    db_conn.execute("""INSERT INTO facts (kind, subject, statement, first_seen, last_seen)
                       VALUES ('other', 'cleanup fixture', 'leftover fact', %s, %s)""", (day.date(), day.date()))
    conn = request.getfixturevalue("clean_db")
    counts = conn.execute("SELECT (SELECT count(*) FROM sessions), (SELECT count(*) FROM daily_notes), "
                          "(SELECT count(*) FROM facts)").fetchone()
    assert counts == (0, 0, 0)
