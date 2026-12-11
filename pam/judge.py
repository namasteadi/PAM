"""LLM-as-judge: would showing this past item help with what the user is doing now?

The local chat model gets one short, focused job and must answer in strict JSON.
We pass a JSON schema to Ollama (`format=`), which constrains the model's output
so it always parses, and validate it again with pydantic.
"""

from dataclasses import dataclass

from pydantic import BaseModel, Field

from pam import compress, config, llm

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


def judge(now: Item, past: Item, model: str | None = None) -> tuple[Verdict, float]:
    """Return the verdict and how long the model took, in seconds."""
    return llm.ask(SYSTEM, prompt(now, past), Verdict, model, kind="judge")
