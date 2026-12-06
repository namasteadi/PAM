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
    if config.AGENT_ENABLED and _started:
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


def start() -> None:
    global _started
    if _started or not config.AGENT_ENABLED:
        return
    threading.Thread(target=_loop, name="pam-agent", daemon=True).start()
    sched = BackgroundScheduler(daemon=True)
    sched.add_job(_digest_job, "interval", minutes=config.DIGEST_EVERY_MIN, id="digest")
    sched.start()
    _started = True
    log.info("agent loop and %s-minute digest started", config.DIGEST_EVERY_MIN)
