"""Optional: remember what you did in the terminal, one event per hour.

Off unless PAM_TERMINAL_HISTORY=1. Reads zsh's history file (needs
`setopt EXTENDED_HISTORY`, the default with oh-my-zsh, so each line has a
timestamp). Commands are grouped by hour, trivial ones (ls, cd, ...) dropped,
and the batch goes through the same secret redaction as everything else.
Only finished hours are imported, each once.
"""

import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from pam import config, db, events

log = logging.getLogger("pam.terminal")

LINE = re.compile(r"^: (\d+):\d+;(.*)$")
TRIVIAL = {"ls", "ll", "la", "cd", "pwd", "clear", "exit", "history", "l", "c"}


def parse(path: str) -> list[tuple[datetime, str]]:
    # zsh metafies special bytes as 0x83 followed by the byte XOR 0x20.
    data = iter(Path(path).read_bytes())
    restored = bytearray()
    for byte in data:
        if byte == 0x83:
            following = next(data, None)
            byte = byte if following is None else following ^ 0x20
        restored.append(byte)
    raw = restored.decode("utf-8", errors="replace")
    out, current = [], None
    for line in raw.splitlines():
        m = LINE.match(line)
        if m:
            current = [datetime.fromtimestamp(int(m.group(1))).astimezone(), m.group(2)]
            out.append(current)
        elif current is not None:  # multi-line command continued
            current[1] += "\n" + line
    return [(t, c.strip()) for t, c in out if c.strip()]


def hourly_batches(entries: list[tuple[datetime, str]], now: datetime) -> dict[datetime, list[str]]:
    this_hour = now.replace(minute=0, second=0, microsecond=0)
    batches: dict[datetime, list[str]] = defaultdict(list)
    for t, cmd in entries:
        hour = t.replace(minute=0, second=0, microsecond=0)
        if hour >= this_hour or cmd.split()[0] in TRIVIAL:
            continue
        if cmd not in batches[hour]:
            batches[hour].append(cmd)
    return batches


def import_history(since_days: float = 7, path: str | None = None, now: datetime | None = None) -> tuple[int, int]:
    path = path or config.HISTFILE
    now = now or datetime.now().astimezone()
    entries = [(t, c) for t, c in parse(path) if t > now - timedelta(days=since_days)]
    stored = skipped = 0
    with db.connect() as conn:
        for hour, cmds in sorted(hourly_batches(entries, now).items()):
            if len(cmds) < 3:
                continue
            label = hour.strftime("%a %d %b %H:00")
            r = events.store_event(
                conn, "terminal", f"terminal://{hour:%Y-%m-%dT%H}", f"Terminal commands, {label}",
                f"Commands run in the terminal around {label}:\n" + "\n".join(f"$ {c}" for c in cmds),
                created_at=hour + timedelta(minutes=59), once=True,
            )
            stored += r.status == "stored"
            skipped += r.status != "stored"
    if stored:
        log.info("imported %d hour(s) of terminal history", stored)
    return stored, skipped
