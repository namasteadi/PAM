"""Show suggestions to you: a macOS notification and/or a Slack DM with 👍/👎 buttons."""

import logging
import os
import shutil
import subprocess
from datetime import datetime

from pam import config

log = logging.getLogger("pam.notify")

FEEDBACK_ACTION = "pam_feedback"


def _when(dt: datetime) -> str:
    return dt.astimezone().strftime("%a %d %b")


def macos(title: str, message: str, url: str | None = None) -> None:
    """terminal-notifier can open a link on click; osascript is the built-in fallback."""
    # launchd's PATH is minimal, so also look in Homebrew's usual place.
    tn = shutil.which("terminal-notifier")
    if not tn and os.path.exists("/opt/homebrew/bin/terminal-notifier"):
        tn = "/opt/homebrew/bin/terminal-notifier"
    try:
        if tn:
            cmd = [tn, "-title", title, "-message", message, "-group", "pam", "-sound", "default"]
            if url and url.startswith("http"):
                cmd += ["-open", url]
            # Fire and forget: terminal-notifier can wait (e.g. on the first-run
            # permission prompt), and the agent loop must never block on it.
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            def q(s: str) -> str:
                return s.replace("\\", "\\\\").replace('"', '\\"')
            script = f'display notification "{q(message)}" with title "{q(title)}"'
            subprocess.run(["osascript", "-e", script], check=False, timeout=10)
    except Exception:
        log.exception("macOS notification failed")


def _slack_client():
    if not (config.SLACK_BOT_TOKEN and config.SLACK_NOTIFY_USER):
        return None
    from slack_sdk import WebClient

    return WebClient(token=config.SLACK_BOT_TOKEN)


def feedback_buttons(suggestion_id: int) -> dict:
    return {
        "type": "actions",
        "block_id": f"fb-{suggestion_id}",
        "elements": [
            {"type": "button", "action_id": f"{FEEDBACK_ACTION}_up", "text": {"type": "plain_text", "text": "👍 Useful"},
             "value": f"{suggestion_id}:1"},
            {"type": "button", "action_id": f"{FEEDBACK_ACTION}_down", "text": {"type": "plain_text", "text": "👎 Not useful"},
             "value": f"{suggestion_id}:-1"},
        ],
    }


def slack_link(title: str | None, url: str | None) -> str:
    t = (title or "(untitled)").replace("|", "¦").replace(">", "›")
    return f"<{url}|{t}>" if url and url.startswith("http") else t


def suggestion(suggestion_id: int, title: str | None, url: str | None, when: datetime, reason: str) -> None:
    """A strong match: pop up now."""
    if "macos" in config.NOTIFY_CHANNELS:
        macos(f"PAM: you did something similar on {_when(when)}", f"{title or url}\n{reason}", url)
    if "slack" in config.NOTIFY_CHANNELS and (client := _slack_client()):
        text = f"🧠 *You did something similar on {_when(when)}:* {slack_link(title, url)}\n{reason}"
        try:
            client.chat_postMessage(
                channel=config.SLACK_NOTIFY_USER,
                text=f"You did something similar on {_when(when)}: {title}",
                blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}, feedback_buttons(suggestion_id)],
                unfurl_links=False,
            )
        except Exception:
            log.exception("Slack notification failed")


def digest(items: list[dict]) -> None:
    """Medium matches, batched. items: suggestion_id, title, url, created_at, reason, now_title."""
    if not items:
        return
    n = len(items)
    if "macos" in config.NOTIFY_CHANNELS:
        macos("PAM digest", f"{n} past item{'s' if n > 1 else ''} related to what you worked on this hour. See Slack.")
    if "slack" in config.NOTIFY_CHANNELS and (client := _slack_client()):
        blocks = [{"type": "section", "text": {"type": "mrkdwn",
                   "text": f"🗂️ *PAM hourly digest:* {n} past item{'s' if n > 1 else ''} related to your recent work"}}]
        for it in items[:10]:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text":
                f"{slack_link(it['title'], it['url'])} · {_when(it['created_at'])}\n"
                f"_while reading {it['now_title'] or 'a page'}:_ {it['reason']}"}})
            blocks.append(feedback_buttons(it["suggestion_id"]))
        try:
            client.chat_postMessage(channel=config.SLACK_NOTIFY_USER, text=f"PAM digest: {n} items",
                                    blocks=blocks, unfurl_links=False)
        except Exception:
            log.exception("Slack digest failed")
