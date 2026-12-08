"""Ask PAM from Slack.

Uses Slack's Socket Mode: the bot opens an outgoing websocket to Slack, so it
runs on your Mac with no public URL. Your memory stays in your local database;
only the results you ask for (titles, links, dates) are posted to Slack.

Ways to ask:
  - DM the bot:            what did I find out about pgvector indexes last week?
  - mention it anywhere:   @PAM what was I doing on Tuesday?
  - slash command:         /pam recall postgres vector indexes
A plain question is answered by the chat agent (chat.py), which searches your
memory with tools. Short commands (recall, recent, status, today, facts,
tuning, help) answer instantly without the model.

Alerts can be rated with their buttons or with a 👍/👎 reaction; ratings tune
when PAM alerts you (tuning.py).
"""

import logging
import threading
import time

from slack_bolt import App
# websocket-client adapter: the built-in one got stuck in a BrokenPipe reconnect loop after the Mac slept
from slack_bolt.adapter.socket_mode.websocket_client import SocketModeHandler

import re

from pam import chat, config, db, digest, events, notify, tuning

log = logging.getLogger("pam.slack")

HELP = (
    "*PAM: ask your memory*\n"
    "• Just ask, e.g. _what did I learn about pgvector last week?_ or _what was I doing on Tuesday?_ "
    "Follow-ups work for 30 minutes; `new` starts over.\n"
    "• `recall <describe the page>`: fast list of matching pages, no model\n"
    "• `recent`: the last 5 things captured\n"
    "• `status`: how much is in memory and when the last capture was\n"
    "• `today` / `yesterday`: your daily note\n"
    "• `facts`: what PAM has learned about you and your projects\n"
    "• `tuning`: when PAM alerts you, and how your 👍/👎 changed that\n"
    "Rate any alert with its buttons or a 👍/👎 reaction.\n"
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


COMMANDS = {"", "help", "?", "status", "recent", "today", "yesterday", "facts", "tuning", "alerts",
            "recall", "find", "search", "new", "reset"}


def is_command(text: str) -> bool:
    """Short commands answer instantly; anything else goes to the chat agent."""
    word = text.strip().partition(" ")[0].lower()
    return word in COMMANDS


def answer(text: str) -> str:
    """Turn one command into one reply. Pure function of the text, easy to test."""
    text = text.strip()
    word, _, rest = text.partition(" ")
    cmd = word.lower()

    if cmd in ("", "help", "?"):
        return HELP
    if cmd in ("new", "reset"):
        return "Okay, starting a fresh conversation."
    with db.connect() as conn:
        if cmd in ("tuning", "alerts"):
            return tuning.report(conn)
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


conversations = chat.Conversations()


def chat_reply(question: str, key: str) -> tuple[str, list[dict]]:
    """Run the chat agent; returns (fallback text, Slack blocks) with a small trace of what it looked at."""
    with db.connect() as conn:
        try:
            ans = chat.ask(conn, question, conversations.get(key))
        except Exception:
            log.exception("chat failed")
            msg = "Sorry, I couldn't reach the local model. Is Ollama running? (`recall <words>` still works.)"
            return msg, [{"type": "section", "text": {"type": "mrkdwn", "text": msg}}]
    conversations.add(key, question, ans.text)
    body = _md_to_slack(ans.text)
    trace = f"looked at: {ans.trace()}" if ans.steps else "answered without searching"
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": body[:2900]}},
              {"type": "context", "elements": [{"type": "mrkdwn", "text": f"_{trace[:280]} · {ans.seconds:.0f}s_"}]}]
    return body, blocks


THINKING = "🧠 _Looking through your memory…_"
VOTES = {"+1": 1, "thumbsup": 1, "-1": -1, "thumbsdown": -1}


def vote_of(reaction: str) -> int | None:
    """'+1', 'thumbsup' or '+1::skin-tone-3' -> 1; '-1'/'thumbsdown' -> -1; anything else -> None."""
    return VOTES.get(reaction.split("::", 1)[0])


def after_rating(conn) -> None:
    """Every rating may move the alert thresholds; tell the person when it does."""
    why = tuning.retune(conn)
    if why:
        notify.note(f"🎛️ *PAM tuned its alerts:* {why}.\nSay `tuning` to see the current settings.")


def rate_message(conn, channel: str, ts: str, value: int, removed: bool = False) -> list[int]:
    """Apply a 👍/👎 reaction on an alert message to the suggestion(s) it showed."""
    ids = digest.suggestions_for_message(conn, channel, ts)
    for sid in ids:
        if removed:  # only take it back if this was the rating in force
            conn.execute("UPDATE suggestions SET feedback = NULL, feedback_at = NULL WHERE id = %s AND feedback = %s",
                         (sid, value))
        else:
            digest.record_feedback(conn, sid, value)
    if ids and not removed:
        after_rating(conn)
    return ids


def build_app() -> App:
    app = App(token=config.SLACK_BOT_TOKEN)

    def allowed(user_id: str | None) -> bool:
        return not config.SLACK_ALLOWED_USERS or user_id in config.SLACK_ALLOWED_USERS

    def strip_mention(text: str) -> str:
        # "<@U123> recall x" -> "recall x"
        return text.split(">", 1)[1] if text.startswith("<@") and ">" in text else text

    @app.event("message")
    def on_dm(event, say, client):
        # Only plain DMs to the bot; ignore edits, bot messages and channel chatter.
        if event.get("channel_type") != "im" or event.get("subtype") or event.get("bot_id"):
            return
        if not allowed(event.get("user")):
            say("Sorry, this PAM only answers its owner.")
            return
        reply(client, event["channel"], event.get("text", ""), key=event["channel"],
              thread_ts=event.get("thread_ts"))

    def reply(client, channel: str, text: str, key: str, thread_ts: str | None = None) -> None:
        if is_command(text):
            if text.strip().lower() in ("new", "reset"):
                conversations.reset(key)
            client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=answer(text), unfurl_links=False)
            return
        # The model can take a while: show we're on it, then replace with the answer.
        placeholder = client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=THINKING)
        body, blocks = chat_reply(text.strip(), key)
        client.chat_update(channel=placeholder["channel"], ts=placeholder["ts"], text=body, blocks=blocks)

    @app.event("app_mention")
    def on_mention(event, client):
        if not allowed(event.get("user")):
            return
        thread = event.get("thread_ts") or event["ts"]
        reply(client, event["channel"], strip_mention(event.get("text", "")), key=f"{event['channel']}:{thread}",
              thread_ts=thread)

    def on_reaction(event, context, removed: bool) -> None:
        item = event.get("item", {})
        value = vote_of(event.get("reaction", ""))
        user = event.get("user")
        if value is None or item.get("type") != "message" or user == context.get("bot_user_id"):
            return
        if not allowed(user):
            return
        with db.connect() as conn:
            ids = rate_message(conn, item["channel"], item["ts"], value, removed)
        if ids:
            log.info("reaction %s %s on suggestion(s) %s", "removed" if removed else "added", event["reaction"], ids)

    @app.event("reaction_added")
    def on_reaction_added(event, context):
        on_reaction(event, context, removed=False)

    @app.event("reaction_removed")
    def on_reaction_removed(event, context):
        on_reaction(event, context, removed=True)

    @app.action(re.compile(f"^{notify.FEEDBACK_ACTION}_(up|down)$"))
    def on_feedback(ack, body, action, client):
        ack()
        if not allowed(body.get("user", {}).get("id")):
            return
        sid, value = (int(x) for x in action["value"].split(":"))
        with db.connect() as conn:
            digest.record_feedback(conn, sid, value)
            after_rating(conn)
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
        text = command.get("text", "")
        if is_command(text):
            respond(answer(text))  # only you see slash-command replies
            return
        respond(THINKING)
        body, blocks = chat_reply(text.strip(), key=f"slash:{command.get('user_id')}")
        respond(text=body, blocks=blocks, replace_original=True)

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
