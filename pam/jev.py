"""Jev: a hosted "System One" model that answers typed questions instead of writing text.

TypeSafe's Jev takes a `state` (any text) and typed questions, and returns
calibrated probabilities. Here it answers one yes/no question for the alert
judge: would reminding the person of this past item help with what they are
doing now? Its probability of "yes" becomes the judge score.

Jev can't write text, so it can't write the one-line reason shown in a pop-up.
That gives two ways to use it (PAM_JEV):

  gate     Jev decides first. A clear "no" (probability below PAM_JEV_GATE) is
           dropped with no local model call; anything else goes to the local
           judge as before, which also writes the reason.
  replace  Jev makes every decision; the pop-up uses a template line.
  off      (default) Jev is not called.

Jev runs in TypeSafe's cloud: with it on, the judge prompt (text from the
current page and one past page) leaves your Mac. Any Jev error falls back to
the local judge, so alerts never stop because of it.

Docs: https://docs.typesafe.ai  Pricing (Dec 2026): $0.042 per million input tokens, output free.
"""

import logging
import time
from dataclasses import dataclass

import httpx

from pam import config, usage

log = logging.getLogger("pam.jev")

# Same rules the local judge gets in its system prompt, phrased as one yes/no question.
QUESTION = {
    "type": "noul",
    "instructions": (
        "The state shows what one person is looking at NOW and one item from their PAST. "
        "Would reminding them of the PAST item genuinely help with what they are doing NOW?"
    ),
    "criteria": {
        "true": "The past item is about the same specific task, problem, tool or topic, "
                "so revisiting it could save time or add context.",
        "false": "The overlap is only generic (both about programming, both GitHub home pages, "
                 "both news), or the past item adds nothing.",
    },
}


class JevError(Exception):
    pass


@dataclass
class Answer:
    p_useful: float      # Jev's probability that the reminder would help
    model: str           # versioned model that answered, e.g. jev-1.13.0
    input_tokens: int
    output_tokens: int
    seconds: float


def enabled() -> bool:
    return config.JEV_MODE in ("gate", "replace") and bool(config.TYPESAFE_API_KEY)


def ask(state: str, kind: str = "jev", client: httpx.Client | None = None) -> Answer:
    """Ask Jev the judge question about `state` (the same NOW/PAST text the local judge reads)."""
    if not config.TYPESAFE_API_KEY:
        raise JevError("no TypeSafe API key (set PAM_TYPESAFE_API_KEY or PAM_TYPESAFE_API_KEY_FILE)")
    body = {"model": config.JEV_MODEL, "state": state, "questions": {"useful": QUESTION}}
    start = time.monotonic()
    try:
        http = client or httpx.Client(timeout=config.JEV_TIMEOUT)
        resp = http.post(config.JEV_URL, json=body,
                         headers={"Authorization": f"Bearer {config.TYPESAFE_API_KEY}"})
        if client is None:
            http.close()
    except httpx.HTTPError as e:
        raise JevError(f"request failed: {e}") from e
    secs = time.monotonic() - start
    if resp.status_code != 200:
        raise JevError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    try:
        p = float(data["answers"]["useful"]["noul"])
    except (KeyError, TypeError, ValueError) as e:
        raise JevError(f"unexpected answer: {str(data)[:300]}") from e
    u = data.get("usage") or {}
    ans = Answer(p, data.get("model", config.JEV_MODEL), int(u.get("input_tokens") or 0),
                 int(u.get("output_tokens") or 0), secs)
    usage.record_call(kind, ans.model, usage.Call(ans.input_tokens, ans.output_tokens, 0, int(secs * 1000)),
                      compressed=False)
    return ans


def dollars(input_tokens: float) -> float:
    """What Jev actually bills (output tokens are free)."""
    return input_tokens * config.JEV_PRICE_PER_M / 1_000_000
