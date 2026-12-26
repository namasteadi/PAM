"""`pam forget`: choosing what to delete, and deleting only that."""

from contextlib import nullcontext

import pytest

from pam import cli, db, events


def test_site_matches_subdomains_but_not_lookalikes():
    on = events.host_matches
    assert on("https://example.com/page", "example.com")
    assert on("https://www.example.com/page", "example.com")
    assert on("https://a.b.example.com", "example.com")
    assert on("https://example.com:8080/x?y=1#z", "example.com")
    assert on("https://EXAMPLE.com/", "Example.COM")
    assert not on("https://notexample.com/", "example.com")
    assert not on("https://example.com.evil.org/", "example.com")
    assert not on("https://evil.org/?next=example.com", "example.com")
    assert not on("https://example.com@evil.org/", "example.com")
    assert not on("https://example.org/", "example.com")
    assert not on("https://example.com/", "www.example.com")  # a narrower site doesn't match its parent


def test_site_accepts_a_pasted_link_and_ignores_non_urls():
    assert events.site_host("https://Example.com/some/page") == "example.com"
    assert events.site_host("  example.com/  ") == "example.com"
    assert events.host_matches("https://docs.example.com/a", "https://example.com/other")
    assert not events.host_matches(None, "example.com")
    assert not events.host_matches("/Users/me/notes/example.com.md", "example.com")  # a file path
    assert not events.host_matches("https://[broken/", "example.com")
    assert not events.host_matches("https://example.com/", "")


PAGES = [  # (source, url, title)
    ("browser", "https://example.com/a", "A"),
    ("browser", "https://example.com/a", "A again"),
    ("browser", "https://docs.example.com/guide", "Guide"),
    ("browser", "https://notexample.com/", "Look-alike"),
    ("browser", "https://news.org/story?from=example.com", "Mentions the site"),
    ("git", "https://github.com/me/repo/commit/abc", "A commit"),
    ("file", "/Users/me/notes/example.com.md", "A note"),
]


@pytest.fixture
def stored(clean_db):
    """The PAGES above, saved without embeddings. Returns {title: id}."""
    return {
        title: clean_db.execute(
            "INSERT INTO events (source, url, title, text) VALUES (%s, %s, %s, 'some text') RETURNING id",
            (source, url, title)).fetchone()[0]
        for source, url, title in PAGES
    }


def titles(conn):
    return sorted(r[0] for r in conn.execute("SELECT title FROM events"))


def test_find_by_url_takes_every_visit(clean_db, stored):
    found = events.find_for_forget(clean_db, url="https://example.com/a")
    assert [f.title for f in found] == ["A", "A again"]
    assert events.find_for_forget(clean_db, url="https://example.com/") == []


def test_find_by_site_includes_subdomains_only(clean_db, stored):
    found = events.find_for_forget(clean_db, site="example.com")
    assert [f.title for f in found] == ["A", "A again", "Guide"]
    assert [f.title for f in events.find_for_forget(clean_db, site="docs.example.com")] == ["Guide"]
    assert events.find_for_forget(clean_db, site="") == []
    assert events.find_for_forget(clean_db, site="100%_.com") == []


def test_find_by_id_takes_one_event(clean_db, stored):
    found = events.find_for_forget(clean_db, event_id=stored["A again"])
    assert [(f.id, f.title, f.source, f.url) for f in found] == [
        (stored["A again"], "A again", "browser", "https://example.com/a")]
    assert events.find_for_forget(clean_db, event_id=999999) == []


def test_find_needs_exactly_one_way_to_choose(clean_db):
    with pytest.raises(ValueError):
        events.find_for_forget(clean_db)
    with pytest.raises(ValueError):
        events.find_for_forget(clean_db, url="https://example.com/a", site="example.com")


def test_forget_deletes_only_what_was_asked(clean_db, stored):
    ids = [f.id for f in events.find_for_forget(clean_db, site="example.com")]
    assert events.forget(clean_db, ids) == 3
    assert titles(clean_db) == ["A commit", "A note", "Look-alike", "Mentions the site"]
    assert events.forget(clean_db, ids) == 0


@pytest.fixture
def run(clean_db, stored, monkeypatch, capsys):
    """Run `pam forget ...` against the test database, answering any question with `answer`."""
    monkeypatch.setattr(db, "connect", lambda: nullcontext(clean_db))

    def go(*argv, answer=None):
        def ask(prompt):
            if answer is None:
                raise EOFError
            return answer
        monkeypatch.setattr("builtins.input", ask)
        cli.main(["forget", *argv])
        return capsys.readouterr().out

    return go


def test_forget_url(clean_db, run):
    out = run("--url", "https://example.com/a", "--yes")
    assert "Found 2 item(s)" in out and "Deleted 2 item(s)" in out
    assert titles(clean_db) == ["A commit", "A note", "Guide", "Look-alike", "Mentions the site"]


def test_forget_site(clean_db, run):
    out = run("--site", "example.com", "--yes")
    assert "Deleted 3 item(s)" in out
    assert titles(clean_db) == ["A commit", "A note", "Look-alike", "Mentions the site"]


def test_forget_id(clean_db, stored, run):
    out = run("--id", str(stored["Guide"]), "--yes")
    assert "Deleted 1 item(s)" in out
    assert len(titles(clean_db)) == len(PAGES) - 1 and "Guide" not in titles(clean_db)


def test_forget_lists_and_asks_first(clean_db, run):
    out = run("--site", "example.com", answer="n")
    assert "Found 3 item(s)" in out and "https://docs.example.com/guide" in out
    assert "Nothing deleted." in out
    assert len(titles(clean_db)) == len(PAGES)
    assert "Nothing deleted." in run("--site", "example.com")  # no answer at all (closed input) means no
    assert len(titles(clean_db)) == len(PAGES)
    assert "Deleted 3 item(s)" in run("--site", "example.com", answer="y")
    assert len(titles(clean_db)) == len(PAGES) - 3


def test_forget_says_summaries_and_facts_stay(clean_db, stored, run):
    clean_db.execute(
        "INSERT INTO sessions (started_at, ended_at, event_ids, summary) VALUES (now(), now(), %s, 'read about examples')",
        ([stored["A"]],))
    out = run("--site", "example.com", "--yes")
    assert "Session summaries, daily notes and facts already written" in out and "not changed" in out
    assert clean_db.execute("SELECT summary FROM sessions").fetchall() == [("read about examples",)]


def test_forget_nothing_found(clean_db, run):
    assert "Nothing in your memory matches" in run("--site", "unknown.org", "--yes")
    assert "Nothing in your memory matches" in run("--id", "999999", "--yes")
    assert len(titles(clean_db)) == len(PAGES)


def test_forget_needs_exactly_one_choice(run, capsys):
    for argv in ([], ["--url", "https://example.com/a", "--site", "example.com"]):
        with pytest.raises(SystemExit) as exc:
            run(*argv)
        assert exc.value.code == 2
