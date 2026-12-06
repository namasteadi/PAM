"""LLM-as-judge: would showing this past item help with what the user is doing now?

The local chat model gets one short, focused job and must answer in strict JSON.
We pass a JSON schema to Ollama (`format=`), which constrains the model's output
so it always parses, and validate it again with pydantic.
"""

import json
import time
from dataclasses import dataclass

import ollama
from pydantic import BaseModel, Field

from pam import config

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


def _render(label: str, item: Item) -> str:
    head = f"{label}: {item.title or '(untitled)'}"
    if item.url:
        head += f"\nURL: {item.url}"
    if item.when:
        head += f"\nWhen: {item.when}"
    return f"{head}\nText: {item.text[:MAX_CHARS]}"


_client = ollama.Client(host=config.OLLAMA_HOST)


def judge(now: Item, past: Item, model: str | None = None) -> tuple[Verdict, float]:
    """Return the verdict and how long the model took, in seconds."""
    start = time.monotonic()
    resp = _client.chat(
        model=model or config.CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _render("NOW", now) + "\n\n---\n\n" + _render("PAST", past)},
        ],
        format=Verdict.model_json_schema(),
        think=False,
        options={"temperature": 0},
    )
    verdict = Verdict.model_validate(json.loads(resp.message.content))
    return verdict, time.monotonic() - start
