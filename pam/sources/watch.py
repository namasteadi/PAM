"""Watch folders you choose and remember text files you create or change.

Runs inside `pam serve` when PAM_WATCH_DIRS is set. Editors save files many
times a minute, so a file is only captured once it has been quiet for
PAM_WATCH_SETTLE_SECONDS. Hidden folders, .git, node_modules, virtualenvs and
build output are ignored, and so are big or binary files.
"""

import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from pam import config, db, events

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


class FolderWatcher:
    def __init__(self, dirs: list[str], on_stored=None):
        self.roots = [Path(d).resolve() for d in dirs if Path(d).is_dir()]
        self.pending: dict[Path, tuple[Path, float]] = {}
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
            ready = [(p, r) for p, (r, t) in self.pending.items() if force or now - t >= config.WATCH_SETTLE_SECONDS]
            for p, _ in ready:
                del self.pending[p]
        stored = 0
        if ready:
            with db.connect() as conn:
                for path, root in ready:
                    e = file_event(path, root)
                    if not e:
                        continue
                    r = events.store_event(conn, e["source"], e["url"], e["title"], e["text"])
                    log.info("%s %s (%s)", r.status, e["title"], r.reason or f"event #{r.id}")
                    if r.status == "stored":
                        stored += 1
                        self.on_stored(r.id)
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
