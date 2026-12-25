"""Watch folders you choose and remember text files you create or change.

Runs inside `pam serve` when PAM_WATCH_DIRS is set. Editors save files many
times a minute, so a file is only captured once it has been quiet for
PAM_WATCH_SETTLE_SECONDS. Hidden folders, .git, node_modules, virtualenvs and
build output are ignored, and so are big or binary files.
"""

import hashlib
import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from pam import config, db, events, filters

log = logging.getLogger("pam.watch")

IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "target",
               ".idea", ".vscode", ".cache", ".mypy_cache", ".pytest_cache"}


def wanted(path: Path, root: Path) -> bool:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return False
    if any(part.startswith(".") or part in IGNORE_DIRS for part in rel.parts[:-1]):
        return False
    if path.name.startswith(".") or path.suffix.lower() not in config.WATCH_EXTS:
        return False
    return True


def read_text(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > config.WATCH_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def file_event(path: Path, root: Path) -> dict | None:
    text = read_text(path)
    if text is None:
        return None
    rel = path.relative_to(root)
    return {
        "source": "file",
        "url": path.resolve().as_uri(),
        "title": f"{root.name}/{rel}",
        "text": f"File: {root.name}/{rel}\n\n{text}",
    }


class _Handler(FileSystemEventHandler):
    def __init__(self, root: Path, pending: dict, lock: threading.Lock):
        self.root, self.pending, self.lock = root, pending, lock

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory or event.event_type not in ("created", "modified", "moved"):
            return
        path = Path(getattr(event, "dest_path", "") or event.src_path)
        if wanted(path, self.root):
            with self.lock:
                self.pending[path] = (self.root, time.monotonic())


def _content_digest(text: str) -> str:
    return hashlib.sha256(filters.normalize_whitespace(text).encode("utf-8")).hexdigest()


def _unchanged_in_db(conn, url: str, text: str) -> bool:
    if not hasattr(conn, "execute"):
        return False
    row = conn.execute(
        "SELECT text FROM events WHERE url = %s ORDER BY created_at DESC LIMIT 1",
        (url,),
    ).fetchone()
    if not row:
        return False
    normalized = filters.redact_secrets(filters.normalize_whitespace(text))
    return row[0] == normalized


class FolderWatcher:
    def __init__(self, dirs: list[str], on_stored=None):
        self.roots = [Path(d).resolve() for d in dirs if Path(d).is_dir()]
        self.pending: dict[Path, tuple[Path, float]] = {}
        self._retry_after: dict[Path, float] = {}
        self._last_stored: dict[Path, str] = {}
        self._last_stored_at: dict[Path, float] = {}
        self.lock = threading.Lock()
        self.on_stored = on_stored or (lambda event_id: None)
        self.observer = Observer()

    def start(self) -> None:
        for root in self.roots:
            self.observer.schedule(_Handler(root, self.pending, self.lock), str(root), recursive=True)
        self.observer.daemon = True
        self.observer.start()
        threading.Thread(target=self._flush_loop, name="pam-watch", daemon=True).start()
        log.info("watching %s", ", ".join(map(str, self.roots)) or "nothing")

    def flush(self, force: bool = False) -> int:
        """Store files that have been quiet long enough. Returns how many were stored."""
        now = time.monotonic()
        with self.lock:
            ready = [
                (p, r)
                for p, (r, t) in self.pending.items()
                if force or (now - t >= config.WATCH_SETTLE_SECONDS and now >= self._retry_after.get(p, 0.0))
            ]
            for p, _ in ready:
                del self.pending[p]
                self._retry_after.pop(p, None)
        stored = 0
        if ready:
            with db.connect() as conn:
                for path, root in ready:
                    e = file_event(path, root)
                    if not e:
                        continue
                    digest = _content_digest(e["text"])
                    if self._last_stored.get(path) == digest or (
                        path not in self._last_stored and _unchanged_in_db(conn, e["url"], e["text"])
                    ):
                        self._last_stored[path] = digest
                        log.info("skipped %s (unchanged)", e["title"])
                        continue
                    r = events.store_event(conn, e["source"], e["url"], e["title"], e["text"])
                    log.info("%s %s (%s)", r.status, e["title"], r.reason or f"event #{r.id}")
                    if r.status == "stored":
                        self._last_stored[path] = digest
                        self._last_stored_at[path] = time.monotonic()
                        stored += 1
                        self.on_stored(r.id)
                    elif r.status == "skipped" and r.reason == "same URL stored recently":
                        retry_now = time.monotonic()
                        dedup_seconds = max(0.0, config.DEDUP_MINUTES * 60.0)
                        last_at = self._last_stored_at.get(path)
                        if last_at is not None:
                            remaining = (last_at + dedup_seconds) - retry_now
                            delay = max(config.WATCH_SETTLE_SECONDS, remaining)
                        else:
                            delay = max(config.WATCH_SETTLE_SECONDS, min(60.0, dedup_seconds))
                        with self.lock:
                            if path not in self.pending:
                                self.pending[path] = (root, retry_now)
                            self._retry_after[path] = retry_now + delay
        return stored

    def _flush_loop(self) -> None:
        while True:
            time.sleep(2)
            try:
                self.flush()
            except Exception:
                log.exception("folder watcher flush failed")

    def stop(self) -> None:
        self.observer.stop()
