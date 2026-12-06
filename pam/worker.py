"""Background work inside `pam serve`: the agent loop queue and the hourly digest.

The extension's POST /events returns as soon as the page is stored; judging
(a few seconds of model time) happens here, one event at a time.
"""

import logging
import queue
import threading

from apscheduler.schedulers.background import BackgroundScheduler

from pam import agent, config, db, digest

log = logging.getLogger("pam.worker")

_queue: "queue.Queue[int]" = queue.Queue()
_started = False


def submit(event_id: int) -> None:
    if config.AGENT_ENABLED:
        _queue.put(event_id)


def _loop() -> None:
    conn = db.connect()
    while True:
        event_id = _queue.get()
        try:
            if conn.closed:
                conn = db.connect()
            agent.process_event(conn, event_id)
        except Exception:
            log.exception("agent failed on event #%s", event_id)


def _digest_job() -> None:
    try:
        with db.connect() as conn:
            digest.send(conn)
    except Exception:
        log.exception("digest failed")


def _job(name: str, fn):
    def run() -> None:
        try:
            with db.connect() as conn:
                fn(conn)
        except Exception:
            log.exception("%s job failed", name)
    return run


def _memory_jobs(sched: BackgroundScheduler) -> None:
    from pam import memory

    opts = {"max_instances": 1, "coalesce": True}
    sched.add_job(_job("sessions", memory.summarise_sessions), "interval",
                  minutes=config.SESSION_MINUTES, id="sessions", **opts)
    sched.add_job(_job("daily notes", memory.write_daily_notes), "cron",
                  hour=config.DAILY_NOTE_HOUR, minute=5, id="daily", **opts)
    sched.add_job(_job("facts", memory.update_facts), "cron", day_of_week=config.FACTS_WEEKDAY,
                  hour=(config.DAILY_NOTE_HOUR + 1) % 24, minute=0, id="facts", **opts)
    sched.add_job(_job("retention", memory.apply_retention), "cron", hour=3, minute=30, id="retention", **opts)


def start() -> None:
    global _started
    if _started or not config.AGENT_ENABLED:
        return
    threading.Thread(target=_loop, name="pam-agent", daemon=True).start()
    sched = BackgroundScheduler(daemon=True)
    sched.add_job(_digest_job, "interval", minutes=config.DIGEST_EVERY_MIN, id="digest")

    _memory_jobs(sched)

    if config.WATCH_DIRS:
        from pam.sources.watch import FolderWatcher

        FolderWatcher(config.WATCH_DIRS, on_stored=submit).start()
    if config.TERMINAL_HISTORY:
        from pam.sources import terminal

        def _history_job() -> None:
            try:
                terminal.import_history(since_days=2)
            except Exception:
                log.exception("terminal history import failed")

        sched.add_job(_history_job, "interval", minutes=60, id="terminal-history")
    sched.start()
    _started = True
    log.info("agent loop and %s-minute digest started", config.DIGEST_EVERY_MIN)
