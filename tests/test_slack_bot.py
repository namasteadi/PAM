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
