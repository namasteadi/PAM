"""Ask PAM from Slack.

Uses Slack's Socket Mode: the bot opens an outgoing websocket to Slack, so it
runs on your Mac with no public URL. Your memory stays in your local database;
only the results you ask for (titles, links, dates) are posted to Slack.

Ways to ask:
  - DM the bot:            recall postgres vector indexes
  - mention it anywhere:   @PAM recall postgres vector indexes
  - slash command:         /pam recall postgres vector indexes
Commands: recall <description> (the default), recent, status, help.
"""

import logging
import threading
import time

from slack_bolt import App
# websocket-client adapter: the built-in one got stuck in a BrokenPipe reconnect loop after the Mac slept
from slack_bolt.adapter.socket_mode.websocket_client import SocketModeHandler

import re

from pam import config, db, digest, events, notify

log = logging.getLogger("pam.slack")

HELP = (
    "*PAM: ask your memory*\n"
    "• `recall <describe the page>`: find past pages by meaning (just typing a description works too)\n"
    "• `recent`: the last 5 things captured\n"
    "• `status`: how much is in memory and when the last capture was\n"
    "• `today` / `yesterday`: your daily note\n"
    "• `facts`: what PAM has learned about you and your projects\n"
    "Ask in a DM, with an @mention, or with `/pam`."
)


def _fmt_hits(query: str, hits: list[events.Hit]) -> str:
    if not hits:
        return f"Nothing in memory matches “{query}” yet."
    lines = [f"*Closest matches for* “{query}”:"]
    for i, h in enumerate(hits, 1):
        when = h.created_at.astimezone().strftime("%a %d %b, %H:%M")
        match = max(0, round((1 - h.distance) * 100))
        title = (h.title or "(untitled)").replace("|", "¦").replace(">", "›")
        link = f"<{h.url}|{title}>" if h.url and h.url.startswith("http") else title
        lines.append(f"{i}. {link}  ·  {when}  ·  {match}% match")
        if h.source == "session":
            lines.append(f"    _{h.snippet}_")
    return "\n".join(lines)


def _md_to_slack(md: str) -> str:
    """Slack doesn't render markdown headings; turn "## X" into bold lines."""
    return re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", md, flags=re.M)


def answer(text: str) -> str:
    """Turn one message into one reply. Pure function of the text, easy to test."""
    text = text.strip()
    word, _, rest = text.partition(" ")
    cmd = word.lower()

    if cmd in ("", "help", "?"):
        return HELP
    with db.connect() as conn:
        if cmd == "status":
            n, last = conn.execute("SELECT count(*), max(created_at) FROM events").fetchone()
            when = last.astimezone().strftime("%a %d %b, %H:%M") if last else "never"
            return f"{n} items in memory. Last capture: {when}."
        if cmd == "recent":
            rows = conn.execute(
                "SELECT title, url, created_at FROM events ORDER BY created_at DESC LIMIT 5"
            ).fetchall()
            if not rows:
                return "Nothing captured yet."
            return "*Recently captured:*\n" + "\n".join(
                f"• <{u}|{t or '(untitled)'}>  ·  {c.astimezone().strftime('%a %d %b, %H:%M')}" for t, u, c in rows
            )
        if cmd in ("today", "yesterday"):
            from datetime import date, timedelta

            from pam import memory

            memory.summarise_sessions(conn)
            day = date.today() - timedelta(days=1 if cmd == "yesterday" else 0)
            note = memory.write_daily_note(conn, day)
            return f"*{cmd.capitalize()}, {day:%a %d %b}*\n{_md_to_slack(note)}" if note else "Nothing captured that day yet."
        if cmd == "facts":
            rows = conn.execute("SELECT kind, subject, statement FROM facts ORDER BY kind, subject").fetchall()
            if not rows:
                return "No lasting facts yet. PAM distils them weekly from your daily notes."
            return "*What PAM knows about you:*\n" + "\n".join(f"• *{s}* ({k}): {st}" for k, s, st in rows)
        query = rest.strip() if cmd in ("recall", "find", "search") else text
        if not query:
            return "What should I look for? Try `recall postgres vector indexes`."
        return _fmt_hits(query, events.search_memory(conn, query, limit=5))


def build_app() -> App:
    app = App(token=config.SLACK_BOT_TOKEN)

    def allowed(user_id: str | None) -> bool:
        return not config.SLACK_ALLOWED_USERS or user_id in config.SLACK_ALLOWED_USERS

    def strip_mention(text: str) -> str:
        # "<@U123> recall x" -> "recall x"
        return text.split(">", 1)[1] if text.startswith("<@") and ">" in text else text

    @app.event("message")
    def on_dm(event, say):
        # Only plain DMs to the bot; ignore edits, bot messages and channel chatter.
        if event.get("channel_type") != "im" or event.get("subtype") or event.get("bot_id"):
            return
        if not allowed(event.get("user")):
            say("Sorry, this PAM only answers its owner.")
            return
        say(answer(event.get("text", "")))

    @app.event("app_mention")
    def on_mention(event, say):
        if not allowed(event.get("user")):
            return
        say(answer(strip_mention(event.get("text", ""))), thread_ts=event.get("thread_ts") or event["ts"])

    @app.action(re.compile(f"^{notify.FEEDBACK_ACTION}_(up|down)$"))
    def on_feedback(ack, body, action, client):
        ack()
        if not allowed(body.get("user", {}).get("id")):
            return
        sid, value = (int(x) for x in action["value"].split(":"))
        with db.connect() as conn:
            digest.record_feedback(conn, sid, value)
        # Replace this suggestion's buttons with a note, keep the rest of the message.
        note = {"type": "context", "elements": [{"type": "mrkdwn",
                "text": "👍 Thanks, marked useful" if value > 0 else "👎 Thanks, marked not useful"}]}
        blocks = [note if b.get("block_id") == f"fb-{sid}" else b for b in body["message"]["blocks"]]
        client.chat_update(channel=body["channel"]["id"], ts=body["message"]["ts"],
                           text=body["message"].get("text", ""), blocks=blocks)

    @app.command("/pam")
    def on_slash(ack, command, respond):
        ack()
        if not allowed(command.get("user_id")):
            respond("Sorry, this PAM only answers its owner.")
            return
        respond(answer(command.get("text", "")))  # only you see slash-command replies

    return app


class Watchdog:
    """Keeps the Slack connection alive for good.

    Every `every` seconds it checks the socket. It rebuilds the connection from
    scratch when the socket is down on two checks in a row, when it keeps
    flapping (half of the recent checks bad), or right after the Mac wakes from
    sleep (a gap in the clock). If Slack stays unreachable for `alert_after`
    seconds you get a macOS pop-up (Slack can't tell you Slack is down), and
    another when it's back.
    """

    def __init__(self, make_handler, every: float = 30, alert_after: float = 600,
                 alert=None, clock=time.monotonic, wall=time.time):
        self.make_handler = make_handler
        self.every, self.alert_after = every, alert_after
        self.alert = alert or notify.macos
        self.clock, self.wall = clock, wall
        self.handler = None
        self.recent: list[bool] = []
        self.down_since: float | None = None
        self.alerted = False
        self.restarts = 0
        self.last_wall = wall()

    def connect(self) -> None:
        if self.handler is not None:
            try:
                self.handler.close()
            except Exception:  # an already-broken socket can fail to close
                log.debug("closing old Slack handler failed", exc_info=True)
        self.handler = self.make_handler()
        self.handler.connect()  # returns at once; the client runs its own threads
        self.recent.clear()

    def connected(self) -> bool:
        try:
            return bool(self.handler and self.handler.client.is_connected())
        except Exception:
            return False

    def check(self) -> None:
        now_wall = self.wall()
        woke = now_wall - self.last_wall > 3 * self.every
        self.last_wall = now_wall
        ok = self.connected()
        self.recent = (self.recent + [ok])[-6:]
        stuck = len(self.recent) >= 2 and not any(self.recent[-2:])
        flapping = len(self.recent) == 6 and self.recent.count(False) >= 3
        if woke or stuck or flapping:
            why = "woke from sleep" if woke else "down" if stuck else "flapping"
            log.warning("Slack connection %s; reconnecting from scratch", why)
            self.restarts += 1
            try:
                self.connect()
            except Exception:
                log.exception("Slack reconnect failed; will retry")
            ok = self.connected()

        if ok:
            if self.alerted:
                self.alert("PAM is back on Slack", "The Slack bot reconnected and is answering again.")
            self.down_since, self.alerted = None, False
        else:
            self.down_since = self.down_since or self.clock()
            if not self.alerted and self.clock() - self.down_since >= self.alert_after:
                mins = int(self.alert_after // 60)
                self.alert("PAM can't reach Slack",
                           f"The Slack bot has been disconnected for {mins}+ minutes. PAM keeps retrying; "
                           "capture and pop-ups still work.")
                self.alerted = True

    def status(self) -> dict:
        return {"connected": self.connected(), "restarts": self.restarts,
                "down_for_s": int(self.clock() - self.down_since) if self.down_since else 0}

    def run_forever(self) -> None:
        try:
            self.connect()
        except Exception:
            log.exception("first Slack connect failed; the watchdog will retry")
        while True:
            time.sleep(self.every)
            try:
                self.check()
            except Exception:
                log.exception("Slack watchdog check failed")


watchdog: Watchdog | None = None


def start_in_background() -> bool:
    """Start the Slack bot, kept alive by a watchdog thread, if both tokens are configured."""
    global watchdog
    if not (config.SLACK_BOT_TOKEN and config.SLACK_APP_TOKEN):
        log.info("Slack not configured (PAM_SLACK_BOT_TOKEN / PAM_SLACK_APP_TOKEN); skipping")
        return False
    if not config.SLACK_ALLOWED_USERS:
        log.warning("PAM_SLACK_ALLOWED_USERS is empty: anyone who can message the bot can search your memory")
    app = build_app()
    watchdog = Watchdog(lambda: SocketModeHandler(app, config.SLACK_APP_TOKEN))
    threading.Thread(target=watchdog.run_forever, name="pam-slack", daemon=True).start()
    log.info("Slack bot starting via Socket Mode (with watchdog)")
    return True
