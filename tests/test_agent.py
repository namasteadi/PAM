"""The agent loop against real Postgres and the real local model.

Past pages are back-dated by a few days so they count as "before".
Notifications are captured instead of shown.
"""

import pytest

from pam import agent, events, notify

PAST = [
    ("https://example.com/pgvector-hnsw", "Speeding up vector search in Postgres",
     "I compared IVFFlat and HNSW indexes in pgvector. HNSW with m=16 and ef_construction=64 gave the best "
     "recall; set hnsw.ef_search per query to trade speed for recall. Build the index after loading data. " * 3),
    ("https://example.com/sourdough", "How to bake sourdough bread",
     "Feed your starter the night before. Mix flour, water and salt, stretch and fold, proof overnight "
     "in the fridge and bake in a hot Dutch oven. " * 4),
]
NOW_SIMILAR = ("https://example.com/hnsw-tuning", "Tuning HNSW index parameters in pgvector",
               "How m, ef_construction and ef_search affect HNSW index build time, memory and recall in pgvector. "
               "Raising ef_search improves recall at the cost of query latency. " * 3)
NOW_UNRELATED = ("https://example.com/marathon", "Marathon taper plan",
                 "Reduce weekly mileage by 20-30 percent over the last three weeks before race day and keep "
                 "some short race-pace efforts. " * 4)


@pytest.fixture
def shown(monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "suggestion", lambda *a, **k: calls.append(a))
    return calls


def add(conn, page, days_ago=0):
    r = events.store_event(conn, "browser", *page)
    assert r.status == "stored"
    if days_ago:
        conn.execute("UPDATE events SET created_at = now() - make_interval(days => %s) WHERE id = %s", (days_ago, r.id))
    return r.id


def test_similar_page_triggers_notify_then_never_repeats(clean_db, shown):
    past_ids = [add(clean_db, p, days_ago=5) for p in PAST]

    out = agent.process_event(clean_db, add(clean_db, NOW_SIMILAR))
    assert out.decision == "notify", out
    assert out.past.id == past_ids[0]
    assert out.verdict.useful and out.verdict.score >= 0.8
    assert len(shown) == 1

    # Same topic again: the pgvector page was already suggested, so it is never offered twice.
    again = ("https://example.com/hnsw-again", "pgvector HNSW ef_search explained", NOW_SIMILAR[2])
    out2 = agent.process_event(clean_db, add(clean_db, again))
    assert out2.decision != "notify"
    assert out2.past is None or out2.past.id != past_ids[0]
    assert len(shown) == 1


def test_unrelated_page_is_dropped(clean_db, shown):
    for p in PAST:
        add(clean_db, p, days_ago=5)
    out = agent.process_event(clean_db, add(clean_db, NOW_UNRELATED))
    assert out.decision == "drop"
    assert shown == []


def test_recent_pages_are_not_before(clean_db, shown):
    add(clean_db, PAST[0])  # same day: excluded from "you've done this before"
    out = agent.process_event(clean_db, add(clean_db, NOW_SIMILAR))
    assert out.decision == "drop" and out.why == "no similar past items"


def test_cooldown_turns_second_strong_match_into_digest(clean_db, shown):
    add(clean_db, PAST[0], days_ago=5)
    add(clean_db, ("https://example.com/pgvector-ivfflat", "IVFFlat vs HNSW in pgvector",
                   "IVFFlat needs lists tuned and a trained index; HNSW gives better recall with ef_search. " * 4),
        days_ago=6)
    first = agent.process_event(clean_db, add(clean_db, NOW_SIMILAR))
    second = agent.process_event(clean_db, add(clean_db, ("https://example.com/hnsw-2", "HNSW recall vs speed",
                                                          NOW_SIMILAR[2])))
    assert first.decision == "notify"
    assert second.decision in ("digest", "drop")
    if second.decision == "digest":
        assert "pop-up was shown" in second.why or "medium" in second.why
    assert len(shown) == 1


def test_feedback_and_digest(clean_db, shown, monkeypatch):
    from pam import digest

    add(clean_db, PAST[0], days_ago=5)
    out = agent.process_event(clean_db, add(clean_db, NOW_SIMILAR))
    assert digest.record_feedback(clean_db, out.suggestion_id, 1)
    assert clean_db.execute("SELECT feedback FROM suggestions WHERE id = %s", (out.suggestion_id,)).fetchone()[0] == 1

    # Force a digest item and check it is sent once.
    clean_db.execute("UPDATE suggestions SET decision = 'digest' WHERE id = %s", (out.suggestion_id,))
    sent = []
    monkeypatch.setattr(notify, "digest", lambda items: sent.append(items))
    assert digest.send(clean_db) == 1
    assert digest.send(clean_db) == 0
    assert sent[0][0]["url"] == PAST[0][0]
