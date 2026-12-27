"""The "you did this before" alerts, against real Postgres and the stand-in model.

test_agent.py asks the real chat model for its judgement. These tests script the
verdicts instead, so what PAM *does* with them is checked on every pull request.
Notifications are captured instead of shown.
"""

import logging
import queue

import pytest

from pam import agent, config, db, digest, events, notify, slack_bot, tuning, worker

# The stand-in embeds words, so pages on one topic are close and topics are far apart.
TOPICS = {
    "vectors": "pgvector index recall latency postgres embedding search tuning ",
    "bread": "sourdough starter flour water salt proof oven crust ",
    "running": "marathon taper mileage race pace recovery sleep shoes ",
    "garden": "tomato seedling compost trellis watering mulch aphid pruning ",
    "cycling": "bicycle chain derailleur brake cassette saddle pedal spoke ",
    "knitting": "yarn needle stitch gauge purl cardigan ribbing swatch ",
    "astronomy": "telescope eyepiece nebula aperture collimation planet galaxy tripod ",
}


@pytest.fixture(autouse=True)
def default_thresholds(monkeypatch):
    """A contributor's own .env must not change what these tests expect."""
    for name, value in {
        "AGENT_EXCLUDE_HOURS": 24.0, "AGENT_CANDIDATES": 5, "AGENT_JUDGE_TOP": 2,
        "AGENT_MIN_SIMILARITY": 0.55, "NOTIFY_SCORE": 0.8, "DIGEST_SCORE": 0.5,
        "NOTIFY_COOLDOWN_MIN": 20.0, "AUTOTUNE": True, "TUNE_EVERY_RATINGS": 3, "AGENT_ENABLED": True,
    }.items():
        monkeypatch.setattr(config, name, value)


@pytest.fixture
def popups(monkeypatch):
    calls = []

    def capture(*args, **kwargs):
        calls.append(args)
        return "C-test", f"ts-{len(calls)}"  # as if posted to Slack, so it can be rated

    monkeypatch.setattr(notify, "suggestion", capture)
    return calls


def add(conn, topic, name, hours_ago=0):
    r = events.store_event(conn, "browser", f"https://example.com/{name}", name, TOPICS[topic] * 6)
    assert r.status == "stored", r
    if hours_ago:
        conn.execute("UPDATE events SET created_at = now() - make_interval(hours => %s) WHERE id = %s",
                     (hours_ago, r.id))
    return r.id


def verdict(score, useful=True):
    return {"useful": useful, "score": score, "reason": f"Scripted verdict {score}"}


def judged(model):
    """How many times the chat model was asked."""
    return sum(path == "/v1/chat/completions" for path, _ in model.requests)


def test_strong_match_pops_up_and_is_never_suggested_twice(clean_db, fake_model, popups):
    past = add(clean_db, "vectors", "old-vectors", hours_ago=72)
    fake_model.queue_chat(verdict(0.9))

    first = agent.process_event(clean_db, add(clean_db, "vectors", "new-vectors"))
    assert (first.decision, first.past.id) == ("notify", past)
    assert len(popups) == 1 and popups[0][0] == first.suggestion_id

    again = agent.process_event(clean_db, add(clean_db, "vectors", "vectors-again"))
    assert (again.decision, again.past) == ("drop", None)
    assert len(popups) == 1 and judged(fake_model) == 1


def test_unrelated_page_is_dropped_without_asking_the_model(clean_db, fake_model, popups):
    add(clean_db, "vectors", "old-vectors", hours_ago=72)
    out = agent.process_event(clean_db, add(clean_db, "bread", "bread"))
    assert (out.decision, out.why) == ("drop", "no similar past items")
    assert popups == [] and judged(fake_model) == 0


@pytest.mark.parametrize("hours_ago, decision", [(23, "drop"), (25, "notify")])
def test_only_pages_older_than_a_day_count_as_before(clean_db, fake_model, popups, hours_ago, decision):
    add(clean_db, "vectors", "earlier-vectors", hours_ago=hours_ago)
    out = agent.process_event(clean_db, add(clean_db, "vectors", "new-vectors"))
    assert out.decision == decision
    assert len(popups) == judged(fake_model) == (decision == "notify")


def test_second_strong_match_within_the_cooldown_goes_to_the_digest(clean_db, fake_model, popups):
    for topic in ("vectors", "bread", "running"):
        add(clean_db, topic, f"old-{topic}", hours_ago=72)

    def see(topic):
        return agent.process_event(clean_db, add(clean_db, topic, f"new-{topic}"))

    def age_popups(minutes):
        clean_db.execute("UPDATE suggestions SET created_at = now() - make_interval(mins => %s) "
                         "WHERE decision = 'notify'", (minutes,))

    assert see("vectors").decision == "notify"
    age_popups(19)
    second = see("bread")
    assert second.decision == "digest" and "pop-up was shown" in second.why
    assert len(popups) == 1

    age_popups(21)
    assert see("running").decision == "notify"
    assert len(popups) == 2


def test_medium_score_goes_to_the_digest_which_is_sent_once(clean_db, fake_model, popups, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "digest", sent.append)
    add(clean_db, "vectors", "old-vectors", hours_ago=72)
    fake_model.queue_chat(verdict(0.6))

    out = agent.process_event(clean_db, add(clean_db, "vectors", "new-vectors"))
    assert out.decision == "digest" and popups == []

    assert digest.send(clean_db) == 1
    assert digest.send(clean_db) == 0
    assert [[item["suggestion_id"] for item in batch] for batch in sent] == [[out.suggestion_id]]


@pytest.mark.parametrize("vote, notify_score, next_score, before, after", [
    (-1, 0.85, 0.82, "notify", "digest"),  # 👎: stricter
    (1, 0.75, 0.77, "digest", "notify"),   # 👍: looser
])
def test_ratings_are_saved_and_move_the_next_decision(
        clean_db, fake_model, popups, monkeypatch, vote, notify_score, next_score, before, after):
    notes = []
    monkeypatch.setattr(notify, "note", notes.append)
    monkeypatch.setattr(config, "NOTIFY_COOLDOWN_MIN", 0.0)  # so every strong match can be rated as a pop-up
    for topic in TOPICS:
        add(clean_db, topic, f"old-{topic}", hours_ago=72)
    *rated, last = TOPICS
    for topic in rated:  # six: it looks every third rating and needs four to act
        assert agent.process_event(clean_db, add(clean_db, topic, f"new-{topic}")).decision == "notify"
    event = add(clean_db, last, f"new-{last}")

    # The same verdict before any rating, on a copy of the event that is then rolled back.
    with clean_db.transaction(force_rollback=True):
        fake_model.queue_chat(verdict(next_score))
        assert agent.process_event(clean_db, event, send=False).decision == before

    for n in range(1, len(rated) + 1):
        assert len(slack_bot.rate_message(clean_db, "C-test", f"ts-{n}", vote)) == 1

    saved = clean_db.execute("SELECT feedback FROM suggestions WHERE feedback IS NOT NULL").fetchall()
    assert saved == [(vote,)] * len(rated)
    assert tuning.current(clean_db).notify_score == pytest.approx(notify_score)
    assert len(notes) == 1

    fake_model.queue_chat(verdict(next_score))
    assert agent.process_event(clean_db, event).decision == after


class QueueDrained(BaseException):
    """Ends the worker's endless loop. Not an Exception, so the worker can't swallow it."""


class DrainingQueue(queue.Queue):
    def get(self):
        if self.empty():
            raise QueueDrained
        return super().get()


def test_worker_carries_on_after_an_unusable_model_reply(clean_db, fake_model, popups, monkeypatch, caplog):
    add(clean_db, "vectors", "old-vectors", hours_ago=72)
    bad = add(clean_db, "vectors", "first-vectors")
    good = add(clean_db, "vectors", "second-vectors")
    fake_model.queue_chat("not json", {"useful": "maybe"}, verdict(0.9))  # the first call and its retry fail

    pending = DrainingQueue()
    monkeypatch.setattr(worker, "_queue", pending)
    monkeypatch.setattr(db, "connect", lambda: clean_db)
    worker.submit(bad)
    worker.submit(good)
    with caplog.at_level(logging.ERROR, logger="pam.worker"), pytest.raises(QueueDrained):
        worker._loop()

    assert f"agent failed on event #{bad}" in caplog.text
    assert clean_db.execute("SELECT event_id, decision FROM suggestions").fetchall() == [(good, "notify")]
    assert len(popups) == 1 and judged(fake_model) == 3
