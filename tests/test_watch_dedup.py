"""Offline unit tests for FolderWatcher dedup re-queueing and unchanged-text skipping."""

from contextlib import contextmanager

from pam import config, db, events, filters
from pam.events import StoreResult
from pam.sources import watch


class _FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeConn:
    def __init__(self, stored_rows: list[dict]):
        self._stored_rows = stored_rows

    def execute(self, query: str, params=()):
        class _Cursor:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        url = params[0]
        matching = [r["text"] for r in self._stored_rows if r["url"] == url]
        return _Cursor((matching[-1],) if matching else None)


def _setup_fake_store(monkeypatch, clock: _FakeClock):
    stored_rows: list[dict] = []
    last_stored_by_url: dict[str, tuple[int, float]] = {}

    @contextmanager
    def fake_connect():
        yield _FakeConn(stored_rows)

    def fake_store_event(conn, source, url, title, text, created_at=None, once=False):
        normalized = filters.redact_secrets(filters.normalize_whitespace(text))
        dedup_seconds = config.DEDUP_MINUTES * 60.0
        prev = last_stored_by_url.get(url)
        if prev is not None and (clock.now - prev[1]) < dedup_seconds:
            return StoreResult("skipped", id=prev[0], reason="same URL stored recently")
        event_id = len(stored_rows) + 1
        stored_rows.append({"id": event_id, "source": source, "url": url, "title": title, "text": normalized})
        last_stored_by_url[url] = (event_id, clock.now)
        return StoreResult("stored", id=event_id)

    monkeypatch.setattr(watch.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(db, "connect", fake_connect)
    monkeypatch.setattr(events, "store_event", fake_store_event)
    monkeypatch.setattr(config, "WATCH_SETTLE_SECONDS", 10.0)
    monkeypatch.setattr(config, "DEDUP_MINUTES", 30)
    return stored_rows


def test_edited_file_requeues_and_stores_latest_after_dedup_window(tmp_path, monkeypatch):
    clock = _FakeClock()
    stored_rows = _setup_fake_store(monkeypatch, clock)

    root = tmp_path / "notes"
    root.mkdir()
    note = root / "design.md"
    note.write_text("First version of the design notes. " * 10)

    seen_ids: list[int] = []
    watcher = watch.FolderWatcher([str(root)], on_stored=seen_ids.append)

    # Initial save settles and is stored.
    watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert watcher.flush() == 1
    assert len(stored_rows) == 1
    assert "First version" in stored_rows[0]["text"]

    # Edit within the 30-minute dedup window: skipped by dedup, but stays queued.
    clock.advance(60)
    note.write_text("Updated final version of the design notes. " * 10)
    watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert watcher.flush() == 0
    assert len(stored_rows) == 1
    assert note in watcher.pending

    # Before the dedup window expires, flush does not prematurely store or drop it.
    clock.advance(600)
    assert watcher.flush() == 0
    assert note in watcher.pending

    # Once the 30-minute window passes, the latest version is stored without another edit.
    clock.advance(1200)
    assert watcher.flush() == 1
    assert len(stored_rows) == 2
    assert "Updated final version" in stored_rows[1]["text"]
    assert note not in watcher.pending
    assert seen_ids == [1, 2]


def test_rapid_repeated_saves_coalesce_into_single_event(tmp_path, monkeypatch):
    clock = _FakeClock()
    stored_rows = _setup_fake_store(monkeypatch, clock)

    root = tmp_path / "notes"
    root.mkdir()
    note = root / "draft.md"
    note.write_text("Version 0 of the draft document. " * 10)

    watcher = watch.FolderWatcher([str(root)])
    watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert watcher.flush() == 1

    # Save many times in a row during the dedup window.
    for i in range(1, 11):
        clock.advance(120)
        note.write_text(f"Version {i} of the draft document. " * 10)
        watcher.pending[note] = (root.resolve(), clock.now)
        assert watcher.flush() == 0

    assert len(stored_rows) == 1

    # After settling past the dedup window, only the final version is stored once.
    clock.advance(700)
    assert watcher.flush() == 1
    assert len(stored_rows) == 2
    assert "Version 10" in stored_rows[1]["text"]


def test_unchanged_text_does_not_store_duplicate_copy(tmp_path, monkeypatch):
    clock = _FakeClock()
    stored_rows = _setup_fake_store(monkeypatch, clock)

    root = tmp_path / "notes"
    root.mkdir()
    note = root / "stable.md"
    original = "Stable note content that should only be remembered once. " * 10
    note.write_text(original)

    watcher = watch.FolderWatcher([str(root)])
    watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert watcher.flush() == 1

    # Re-saving identical text (even after the dedup window passes) adds no duplicate.
    clock.advance(2000)
    note.write_text(original)
    watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert watcher.flush() == 0
    assert len(stored_rows) == 1
    assert note not in watcher.pending

    # Even a fresh FolderWatcher instance skips unchanged text already stored in DB.
    fresh_watcher = watch.FolderWatcher([str(root)])
    clock.advance(2000)
    fresh_watcher.pending[note] = (root.resolve(), clock.now)
    clock.advance(15)
    assert fresh_watcher.flush() == 0
    assert len(stored_rows) == 1
    assert note not in fresh_watcher.pending
