"""Self-tuning thresholds: pure rules first, then against the database."""

from pam import tuning
from pam.tuning import Rating, Thresholds

T = Thresholds(notify_score=0.7, digest_score=0.4, min_similarity=0.5)


def ratings(score, similarity, ups, downs):
    return [Rating(score, similarity, True)] * ups + [Rating(score, similarity, False)] * downs


def test_too_few_ratings_change_nothing():
    new, why = tuning.propose(ratings(0.9, 0.8, 0, 3), T)
    assert new == T and why == []


def test_mostly_bad_popups_make_popups_stricter():
    new, why = tuning.propose(ratings(0.85, 0.8, 1, 4), T)
    assert new.notify_score == 0.75 and new.digest_score == T.digest_score
    assert "1 of your last 5 pop-ups got 👍" in why[0]


def test_mostly_good_digest_items_loosen_the_digest():
    new, _ = tuning.propose(ratings(0.5, 0.8, 5, 0), T)
    assert new.digest_score == 0.35 and new.notify_score == T.notify_score


def test_bad_alerts_near_the_similarity_floor_raise_it():
    new, why = tuning.propose(ratings(0.5, 0.52, 0, 4), T)
    assert new.min_similarity == 0.52
    assert any("loosely related" in w for w in why)


def test_bounds_and_gap_between_tiers_hold():
    t = Thresholds(0.95, 0.85, 0.75)
    new, _ = tuning.propose(ratings(0.96, 0.9, 0, 6), t)
    assert new.notify_score == 0.95                      # already at the top
    loose = Thresholds(0.6, 0.5, 0.4)
    new, _ = tuning.propose(ratings(0.65, 0.9, 6, 0), loose)
    assert new.notify_score == 0.55 and new.digest_score <= new.notify_score - 0.1


def _rated(conn, score, fb, n):
    from pam import events

    e = events.store_event(conn, "manual", None, "x", "some text " * 30).id
    for _ in range(n):
        conn.execute("INSERT INTO suggestions (event_id, similarity, useful, score, decision, feedback, feedback_at) "
                     "VALUES (%s, 0.8, true, %s, 'notify', %s, now())", (e, score, fb))


def test_retune_saves_change_and_waits_for_new_ratings(clean_db, monkeypatch):
    from pam import config

    monkeypatch.setattr(config, "NOTIFY_SCORE", 0.7)
    monkeypatch.setattr(config, "DIGEST_SCORE", 0.4)
    monkeypatch.setattr(config, "AGENT_MIN_SIMILARITY", 0.5)
    monkeypatch.setattr(config, "TUNE_EVERY_RATINGS", 3)

    _rated(clean_db, 0.9, -1, 4)
    _rated(clean_db, 0.9, 1, 1)
    why = tuning.retune(clean_db)
    assert why and "stricter" in why
    assert tuning.current(clean_db).notify_score == 0.75
    assert tuning.retune(clean_db) is None               # no new ratings yet: hold still
    assert "0.75" in tuning.report(clean_db)
