"""LLM-as-judge: would showing this past item help with what the user is doing now?

The local chat model gets one short, focused job and must answer in strict JSON.
We pass a JSON schema to Ollama (`format=`), which constrains the model's output
so it always parses, and validate it again with pydantic.
"""

import logging
from dataclasses import dataclass

from pydantic import BaseModel, Field

from pam import compress, config, jev, llm

log = logging.getLogger("pam.judge")

MAX_CHARS = 1500  # per item; the judge only needs the gist

SYSTEM = """You help one person notice when they are repeating past work.
You see what they are looking at NOW and one item from their PAST.
Decide whether reminding them of the past item would genuinely help right now.

Say useful=true only when the past item is about the same specific task, problem,
tool or topic, so that revisiting it could save time or add context.
Say useful=false when the overlap is only generic (both about "programming", both
are GitHub home pages, both are news), or when the past item adds nothing.

score: 0.0 to 1.0, how strongly it would help (0.8+ = clearly the same work).
reason: one short sentence addressed to the person, e.g.
"You read about HNSW index tuning for pgvector on this before."
Answer with JSON only."""


class Verdict(BaseModel):
    useful: bool
    score: float = Field(ge=0.0, le=1.0)
    reason: str = Field(max_length=300)


@dataclass
class Item:
    title: str | None
    url: str | None
    text: str
    when: str | None = None  # human date, e.g. "12 Oct"


def _render(label: str, item: Item, text: str | None = None) -> str:
    head = f"{label}: {item.title or '(untitled)'}"
    if item.url:
        head += f"\nURL: {item.url}"
    if item.when:
        head += f"\nWhen: {item.when}"
    return f"{head}\nText: {item.text[:MAX_CHARS] if text is None else text}"


def _focus(item: Item, other: Item, budget: int) -> str:
    """The sentences of item.text that relate most to the other item (compress.extract)."""
    query = f"{other.title or ''} {other.text[:600]}"
    return compress.extract(item.text[: MAX_CHARS * 3], query, budget)


def prompt(now: Item, past: Item) -> str:
    """The user message for the judge. With PAM_COMPRESS on, each side keeps only what overlaps the other."""
    if config.COMPRESS:
        budget = config.COMPRESS_JUDGE_CHARS
        return (_render("NOW", now, _focus(now, past, budget)) + "\n\n---\n\n"
                + _render("PAST", past, _focus(past, now, budget)))
    return _render("NOW", now) + "\n\n---\n\n" + _render("PAST", past)


def full_prompt(now: Item, past: Item) -> str:
    """The untrimmed judge message. Jev always gets this: it is what the Jev benchmark measured."""
    return _render("NOW", now) + "\n\n---\n\n" + _render("PAST", past)


def local(now: Item, past: Item, model: str | None = None) -> tuple[Verdict, float]:
    """The local model's verdict and how long it took, in seconds."""
    return llm.ask(SYSTEM, prompt(now, past), Verdict, model, kind="judge")


def template_reason(past: Item) -> str:
    """Jev writes no text, so in replace mode the pop-up says what and when."""
    when = f" on {past.when}" if past.when else ""
    return f"You looked at \u201c{(past.title or past.url or 'this')[:120]}\u201d{when}."[:300]


def from_jev(p: float, past: Item) -> Verdict:
    return Verdict(useful=p >= 0.5, score=round(min(max(p, 0.0), 1.0), 4), reason=template_reason(past))


def judge(now: Item, past: Item, model: str | None = None, mode: str | None = None) -> tuple[Verdict, float]:
    """Return the verdict and how long it took, in seconds.

    mode (default PAM_JEV): off = local model only; gate = Jev drops clear no's,
    the local model judges the rest; replace = Jev decides alone. See pam/jev.py.
    """
    mode = mode or (config.JEV_MODE if jev.enabled() else "off")
    if mode == "off":
        return local(now, past, model)
    try:
        ans = jev.ask(full_prompt(now, past))
    except jev.JevError as e:
        log.warning("Jev unavailable, using the local judge: %s", e)
        return local(now, past, model)
    if mode == "replace":
        return from_jev(ans.p_useful, past), ans.seconds
    if ans.p_useful < config.JEV_GATE:
        return Verdict(useful=False, score=round(ans.p_useful, 4),
                       reason=f"Jev: not related (p={ans.p_useful:.2f})"), ans.seconds
    verdict, secs = local(now, past, model)
    return verdict, secs + ans.seconds
