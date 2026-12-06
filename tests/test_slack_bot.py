"""The Slack reply logic, without talking to Slack."""

from tests.test_events import PAGES, client


def test_answer_commands(clean_db):
    from pam import slack_bot, server

    c = client(clean_db)
    for url, title, text in PAGES:
        c.post("/events", json={"url": url, "title": title, "text": text})
    server._conn = None

    assert "recall" in slack_bot.answer("help")
    assert slack_bot.answer("status").startswith("3 items in memory")
    assert "Recently captured" in slack_bot.answer("recent")

    reply = slack_bot.answer("recall finding similar items in a SQL database")
    first = reply.splitlines()[1]
    assert first.startswith("1. <https://example.com/pgvector|")

    # Plain text with no command word is treated as a recall query.
    assert "example.com/marathon" in slack_bot.answer("getting ready for a long running race").splitlines()[1]


class _FakeClient:
    def __init__(self):
        self.up = True

    def is_connected(self):
        return self.up


class _FakeHandler:
    made = []

    def __init__(self):
        self.client = _FakeClient()
        self.closed = False
        _FakeHandler.made.append(self)

    def connect(self):
        pass

    def close(self):
        self.closed = True


def _watchdog():
    from pam.slack_bot import Watchdog

    _FakeHandler.made = []
    t = {"mono": 0.0, "wall": 0.0}
    alerts = []
    w = Watchdog(_FakeHandler, every=30, alert_after=600, alert=lambda *a: alerts.append(a[0]),
                 clock=lambda: t["mono"], wall=lambda: t["wall"])
    w.connect()

    def tick(seconds=30):
        t["mono"] += seconds
        t["wall"] += seconds
        w.check()

    return w, t, alerts, tick


def test_watchdog_reconnects_when_down():
    w, t, alerts, tick = _watchdog()
    tick()
    assert len(_FakeHandler.made) == 1
    w.handler.client.up = False
    tick()                      # one bad check: give the client's own retry a chance
    assert len(_FakeHandler.made) == 1
    tick()                      # two in a row: rebuild from scratch
    assert len(_FakeHandler.made) == 2 and _FakeHandler.made[0].closed
    assert w.connected() and w.restarts == 1 and not alerts


def test_watchdog_reconnects_after_sleep():
    w, t, alerts, tick = _watchdog()
    t["wall"] += 3600           # the Mac slept for an hour (monotonic clock paused)
    t["mono"] += 30
    w.check()
    assert len(_FakeHandler.made) == 2


def test_watchdog_alerts_when_slack_stays_down_and_when_back():
    from pam import slack_bot

    w, t, alerts, tick = _watchdog()
    _FakeClient.is_connected = lambda self: False
    try:
        for _ in range(25):     # 12.5 minutes of Slack being unreachable
            tick()
    finally:
        _FakeClient.is_connected = lambda self: self.up
    assert alerts == ["PAM can't reach Slack"]
    tick()
    assert alerts[-1] == "PAM is back on Slack"
