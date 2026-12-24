"""Git, folder and terminal sources, against the test database."""

import subprocess

import pytest
from datetime import datetime, timedelta

from pam.sources import git, terminal, watch

FAKE_KEY = "ghp_" + "a1B2c3D4" * 5


def make_repo(tmp_path):
    repo = tmp_path / "demo-repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    run("remote", "add", "origin", "git@github.com:someone/demo-repo.git")
    (repo / "rate_limit.py").write_text(
        f"TOKEN = '{FAKE_KEY}'\n\ndef allow(bucket):\n    # token bucket rate limiter\n    return bucket.take(1)\n")
    run("add", ".")
    run("commit", "-q", "-m", "Add token bucket rate limiter", "-m", "Limits API calls to 10 per second.")
    return repo, run


def test_commit_is_described_and_stored_once(tmp_path, clean_db):
    repo, run = make_repo(tmp_path)
    e = git.describe_commit(str(repo))
    sha = run("rev-parse", "HEAD").stdout.decode().strip()
    assert e["url"] == f"https://github.com/someone/demo-repo/commit/{sha}"
    assert e["title"] == "demo-repo: Add token bucket rate limiter"
    assert "rate_limit.py" in e["text"] and "Limits API calls" in e["text"]

    assert git.backfill(str(repo)) == (1, 0)
    assert git.backfill(str(repo)) == (0, 1)  # commits never change, so never stored twice
    text = clean_db.execute("SELECT text FROM events WHERE source = 'git'").fetchone()[0]
    assert FAKE_KEY not in text  # redacted on the way in


def test_hook_install_keeps_existing_hook_and_uninstalls_cleanly(tmp_path):
    repo, _ = make_repo(tmp_path)
    hook = repo / ".git" / "hooks" / "post-commit"
    hook.write_text("#!/bin/sh\necho existing hook\n")
    assert git.install_hook(str(repo)).startswith("added to existing")
    assert "already installed" in git.install_hook(str(repo))
    body = hook.read_text()
    assert "echo existing hook" in body and git.HOOK_MARKER in body
    git.uninstall_hook(str(repo))
    assert hook.read_text() == "#!/bin/sh\necho existing hook\n"

    hook.unlink()
    git.install_hook(str(repo))
    assert git.uninstall_hook(str(repo)).startswith("removed")
    assert not hook.exists()


def test_folder_watcher_rules_and_flush(tmp_path, clean_db):
    root = tmp_path / "notes"
    (root / "node_modules").mkdir(parents=True)
    note = root / "pgvector-notes.md"
    note.write_text("# HNSW notes\n\nHNSW with m=16 gave the best recall in pgvector. " * 10)
    assert watch.wanted(note, root)
    assert not watch.wanted(root / "node_modules" / "x.md", root)
    assert not watch.wanted(root / ".hidden.md", root)
    assert not watch.wanted(root / "photo.png", root)

    stored = []
    w = watch.FolderWatcher([str(root)], on_stored=stored.append)
    w.pending[note] = (root.resolve(), 0)
    assert w.flush(force=True) == 1
    row = clean_db.execute("SELECT source, title, url FROM events").fetchone()
    assert row[0] == "file" and row[1] == "notes/pgvector-notes.md" and row[2].startswith("file://")
    assert len(stored) == 1


def test_terminal_history_groups_by_hour(tmp_path, clean_db):
    now = datetime.now().astimezone().replace(minute=30)
    two_h = int((now - timedelta(hours=2)).timestamp())
    hist = tmp_path / "zsh_history"
    hist.write_text(
        f": {two_h}:0;ls\n"
        f": {two_h + 10}:0;uv run pytest -q\n"
        f": {two_h + 20}:0;git commit -m 'fix'\n"
        f": {two_h + 30}:0;export OPENAI_API_KEY=sk-proj-{'x' * 30}\n"
        f": {two_h + 40}:0;psql -d pam -c 'select 1'\n"
        f": {int(now.timestamp())}:0;echo this hour is not finished\n"
    )
    assert terminal.import_history(path=str(hist), now=now) == (1, 0)
    assert terminal.import_history(path=str(hist), now=now) == (0, 1)
    text = clean_db.execute("SELECT text FROM events WHERE source = 'terminal'").fetchone()[0]
    assert "$ uv run pytest -q" in text and "$ ls" not in text and "sk-proj-" not in text
    assert "not finished" not in text


@pytest.mark.parametrize("remote, expected", [
    ("git@github.com:a/b.git", "https://github.com/a/b/commit/abc"),
    ("ssh://git@github.com/a/b.git", "https://github.com/a/b/commit/abc"),
    ("https://github.com/a/b/", "https://github.com/a/b/commit/abc"),
    ("https://codeberg.org/a/b.git", "https://codeberg.org/a/b/commit/abc"),
    ("git@bitbucket.org:a/b.git", "https://bitbucket.org/a/b/commits/abc"),
    ("https://gitlab.com/a/b.git", "https://gitlab.com/a/b/commit/abc"),
    ("ssh://git@github.com:2222/a/b.git", "https://github.com/a/b/commit/abc"),
    ("https://github.com/a/b.git/", "https://github.com/a/b/commit/abc"),
    ("git@unknown.test:a/b.git", None),
    ("https://github.com.example.test/a/b.git", None),
])
def test_commit_url_remote_formats(tmp_path, monkeypatch, remote, expected):
    monkeypatch.setattr(git, "_git", lambda *args: remote)
    expected = expected or f"git://{tmp_path.resolve()}@abc"
    assert git.commit_url(str(tmp_path), "abc") == expected
