"""Alerts that tune themselves from your 👍/👎.

The agent has three knobs (see agent.py):
  notify_score    judge score needed for a pop-up right now
  digest_score    judge score needed for the hourly digest
  min_similarity  vector similarity needed before the judge is even asked

After you rate a few alerts, `retune` looks at your recent ratings, one tier at
a time, and nudges each knob by a small step:

  - pop-ups:  if fewer than ~60% of recent pop-ups got 👍, raise notify_score
              (fewer, better pop-ups); if more than ~80% did, lower it (more).
  - digest:   same idea with a looser target (~50%), since a digest is cheap.
  - floor:    if alerts close to the similarity floor are mostly 👎, raise it;
              if they're mostly 👍, lower it a little to look further.

Small steps, hard bounds and "only after N new ratings" keep it from
swinging. Every change is saved in the `tuning` table with a plain-English
reason, and the newest row is what the agent uses. Nothing here calls a model:
it's just counting, so it is cheap to run after every rating.
"""

import logging
from dataclasses import dataclass

import psycopg

from pam import config

log = logging.getLogger("pam.tuning")

STEP = 0.05            # how far a score threshold moves per retune
SIM_STEP = 0.02        # how far the similarity floor moves
WINDOW = 20            # look at this many most-recent ratings per tier
MIN_TIER = 4           # don't judge a tier on fewer ratings than this
NEAR_FLOOR = 0.05      # "close to the floor" = within this much similarity of it

NOTIFY_TARGET = (0.6, 0.8)   # 👍 share we aim for, pop-ups (low, high)
DIGEST_TARGET = (0.4, 0.7)   # ... and digest items
FLOOR_TARGET = (0.25, 0.75)  # ... and alerts close to the similarity floor

NOTIFY_BOUNDS = (0.55, 0.95)
DIGEST_BOUNDS = (0.3, 0.85)
SIM_BOUNDS = (0.4, 0.75)


@dataclass(frozen=True)
class Thresholds:
    notify_score: float
    digest_score: float
    min_similarity: float

    def describe(self) -> str:
        return (f"pop-up at judge score ≥ {self.notify_score:.2f}, digest at ≥ {self.digest_score:.2f}, "
                f"judge only past items with similarity ≥ {self.min_similarity:.2f}")


def defaults() -> Thresholds:
    return Thresholds(config.NOTIFY_SCORE, config.DIGEST_SCORE, config.AGENT_MIN_SIMILARITY)


def current(conn: psycopg.Connection) -> Thresholds:
    """The thresholds in force: the tuner's latest, or the settings in .env."""
    if not config.AUTOTUNE:
        return defaults()
    row = conn.execute(
        "SELECT notify_score, digest_score, min_similarity FROM tuning ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return Thresholds(*row) if row else defaults()


@dataclass
class Rating:
    score: float
    similarity: float
    up: bool


def _ratings(conn: psycopg.Connection) -> list[Rating]:
    rows = conn.execute(
        """SELECT score, coalesce(similarity, 0), feedback FROM suggestions
           WHERE feedback IS NOT NULL AND score IS NOT NULL AND decision IN ('notify', 'digest')
           ORDER BY feedback_at DESC LIMIT 500"""
    ).fetchall()
    return [Rating(s, sim, fb > 0) for s, sim, fb in rows]


def _share_up(rs: list[Rating]) -> float:
    return sum(r.up for r in rs) / len(rs)


def _clamp(x: float, lo: float, hi: float) -> float:
    return round(min(hi, max(lo, x)), 2)


def _nudge(value: float, rs: list[Rating], target: tuple[float, float], step: float,
           bounds: tuple[float, float], name: str, reasons: list[str]) -> float:
    """Raise `value` when too few of `rs` were 👍, lower it when nearly all were."""
    if len(rs) < MIN_TIER:
        return value
    share, ups = _share_up(rs), sum(r.up for r in rs)
    new = value
    if share < target[0]:
        new = _clamp(value + step, *bounds)
        verb = "stricter"
    elif share > target[1]:
        new = _clamp(value - step, *bounds)
        verb = "a bit looser"
    if new != value:
        reasons.append(f"{ups} of your last {len(rs)} {name} got 👍, so {verb}: {value:.2f} → {new:.2f}")
    return new


def propose(ratings: list[Rating], now: Thresholds) -> tuple[Thresholds, list[str]]:
    """Pure function: given ratings (newest first) and current thresholds, return new ones + reasons."""
    reasons: list[str] = []
    pops = [r for r in ratings if r.score >= now.notify_score][:WINDOW]
    digs = [r for r in ratings if now.digest_score <= r.score < now.notify_score][:WINDOW]
    floor = [r for r in ratings if r.similarity < now.min_similarity + NEAR_FLOOR][:WINDOW]

    notify = _nudge(now.notify_score, pops, NOTIFY_TARGET, STEP, NOTIFY_BOUNDS, "pop-ups", reasons)
    digest = _nudge(now.digest_score, digs, DIGEST_TARGET, STEP, DIGEST_BOUNDS, "digest items", reasons)
    sim = _nudge(now.min_similarity, floor, FLOOR_TARGET, SIM_STEP, SIM_BOUNDS,
                 "loosely related alerts", reasons)
    # Keep a gap between the tiers, or the digest would swallow pop-ups.
    digest = min(digest, round(notify - 0.1, 2))
    return Thresholds(notify, digest, sim), reasons


def retune(conn: psycopg.Connection, force: bool = False) -> str | None:
    """Look at recent ratings and adjust. Returns a one-line summary if anything changed."""
    if not config.AUTOTUNE:
        return None
    total = conn.execute(
        "SELECT count(*) FROM suggestions WHERE feedback IS NOT NULL AND decision IN ('notify', 'digest')"
    ).fetchone()[0]
    last = conn.execute("SELECT rated FROM tuning ORDER BY id DESC LIMIT 1").fetchone()
    if not force and total - (last[0] if last else 0) < config.TUNE_EVERY_RATINGS:
        return None  # wait for a few new ratings before moving again

    now = current(conn)
    new, reasons = propose(_ratings(conn), now)
    if new == now:
        if last is None or force:
            why = "Checked your ratings; thresholds stay as they are."
            conn.execute("INSERT INTO tuning (notify_score, digest_score, min_similarity, rated, why) "
                         "VALUES (%s, %s, %s, %s, %s)", (now.notify_score, now.digest_score, now.min_similarity,
                                                         total, why))
        else:  # remember that we looked, so the next check waits for new ratings
            conn.execute("UPDATE tuning SET rated = %s WHERE id = (SELECT max(id) FROM tuning)", (total,))
        return None
    why = "; ".join(reasons)
    conn.execute(
        "INSERT INTO tuning (notify_score, digest_score, min_similarity, rated, why) VALUES (%s, %s, %s, %s, %s)",
        (new.notify_score, new.digest_score, new.min_similarity, total, why),
    )
    log.info("retuned: %s", why)
    return why


def report(conn: psycopg.Connection) -> str:
    """Slack-ready explanation of the current thresholds and recent changes."""
    t = current(conn)
    total, ups = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE feedback > 0) FROM suggestions "
        "WHERE feedback IS NOT NULL AND decision IN ('notify', 'digest')"
    ).fetchone()
    lines = ["*How PAM decides when to alert you*", f"Now: {t.describe()}."]
    if not config.AUTOTUNE:
        lines.append("Self-tuning is off (PAM_AUTOTUNE=0); these come from .env.")
    lines.append(f"You've rated {total} alert{'s' if total != 1 else ''} ({ups} 👍). "
                 f"PAM re-checks after every {config.TUNE_EVERY_RATINGS} new ratings.")
    rows = conn.execute("SELECT created_at, why FROM tuning ORDER BY id DESC LIMIT 5").fetchall()
    if rows:
        lines.append("*Recent changes:*")
        lines += [f"• {c.astimezone():%a %d %b}: {w}" for c, w in rows]
    return "\n".join(lines)
