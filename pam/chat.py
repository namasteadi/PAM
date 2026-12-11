"""Chat with your memory: a hand-written tool-calling loop.

    question -> model -> (tool call -> run tool -> result back to model)* -> answer

The local model can't see your database. Instead it gets a short list of
tools (plain Python functions below), decides which to call and with what
arguments, reads the results, and repeats until it can answer. That loop is
the whole "agent": ~40 lines in `ask`.

Everything stays on your Mac: the model runs in Ollama, the tools read local
Postgres, and only the final answer goes to Slack.
"""

import json
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import ollama
import psycopg

from pam import compress, config, events, memory, usage

log = logging.getLogger("pam.chat")

_client = ollama.Client(host=config.OLLAMA_HOST, timeout=180)

SYSTEM = """You are PAM, the private memory of one person. You answer their questions about
what they worked on, read, wrote and decided, using ONLY what your tools return.

How to work:
- Search before answering. Try a second search with other words if the first finds nothing useful.
- For "what did I do on/last <day>" use daily_note or activity. For "what do you know about me" use facts.
- Use read_item to read the full text of a promising hit before quoting details from it.
- If the tools don't have it, say so plainly. Never invent pages, dates or links.

How to answer (this goes to Slack):
- Short: 1-6 sentences or a few bullets. Talk to the person as "you".
- Give dates (e.g. "Tue 3 Dec") and link sources as <url|title> when there is a URL.
- Use *bold* for emphasis (Slack style), not **bold** or # headings.

Today is {today}. The person's local time is {now}."""


# The question being answered, so tools can trim what they return to what matters for it.
_question: ContextVar[str] = ContextVar("pam_chat_question", default="")

# --- Tools -------------------------------------------------------------------
# Each tool takes simple JSON arguments and returns something JSON-serialisable.
# Keep results small: the model has to read every byte.

def _day(s: str | None) -> date:
    s = (s or "today").strip().lower()
    if s == "today":
        return date.today()
    if s == "yesterday":
        return date.today() - timedelta(days=1)
    return date.fromisoformat(s)


def tool_search_memory(conn, query: str, limit: int = 6, source: str | None = None) -> list[dict]:
    hits = events.search_memory(conn, query, limit=min(int(limit), 10), source=source or None)
    snippets = [h.snippet[:240] for h in hits]
    if config.COMPRESS and config.COMPRESS_CHAT and hits:
        # Drop hits that say the same thing (e.g. a page and the session that summarised it),
        # and keep the part of each snippet that answers the search.
        keep = compress.dedup(list(compress.text_vectors([f"{h.title} {h.snippet}" for h in hits])), 0.9)
        hits = [hits[i] for i in keep]
        focus = f"{query} {_question.get()}"
        snippets = [compress.extract(h.snippet, focus, config.COMPRESS_SNIPPET_CHARS) for h in hits]
    return [{"id": h.id, "source": h.source, "title": h.title, "url": h.url,
             "when": f"{h.created_at.astimezone():%a %d %b %Y %H:%M}",
             "match": round(1 - h.distance, 2), "snippet": snip} for h, snip in zip(hits, snippets)]


def tool_read_item(conn, id: int) -> dict:
    id = int(id)
    if id < 0:  # session summaries have negative ids in search results
        row = conn.execute("SELECT started_at, project, summary FROM sessions WHERE id = %s", (-id,)).fetchone()
        if not row:
            return {"error": f"no session {id}"}
        return {"when": f"{row[0].astimezone():%a %d %b %Y %H:%M}", "project": row[1], "summary": row[2]}
    row = conn.execute("SELECT source, url, title, text, created_at FROM events WHERE id = %s", (id,)).fetchone()
    if not row:
        return {"error": f"no item {id} (it may have expired; session summaries are kept longer)"}
    text = row[3][:3000]
    if config.COMPRESS and config.COMPRESS_CHAT:  # the passages that relate to the question, not just the first 3000 characters
        text = compress.extract(row[3][:20000], f"{_question.get()} {row[2] or ''}", config.COMPRESS_READ_CHARS)
    return {"source": row[0], "url": row[1], "title": row[2], "when": f"{row[4].astimezone():%a %d %b %Y %H:%M}",
            "text": text}


def tool_daily_note(conn, day: str = "today") -> dict:
    d = _day(day)
    row = conn.execute("SELECT note FROM daily_notes WHERE day = %s", (d,)).fetchone()
    note = row[0] if row else None
    if note is None and d >= date.today() - timedelta(days=1):
        memory.summarise_sessions(conn)   # today's note is written on demand
        note = memory.write_daily_note(conn, d)
    return {"day": f"{d:%A %d %B %Y}", "note": note or "Nothing captured that day."}


def tool_activity(conn, days_back: int = 1, project: str | None = None) -> list[dict]:
    """Session summaries (what you did, in 10-minute blocks) over the last N days."""
    rows = conn.execute(
        """SELECT started_at, project, summary FROM sessions
           WHERE started_at > now() - make_interval(days => %s)
             AND (%s::text IS NULL OR project ILIKE '%%' || %s || '%%')
           ORDER BY started_at DESC LIMIT 40""",
        (min(int(days_back), 31), project, project),
    ).fetchall()
    return [{"when": f"{s.astimezone():%a %d %b %H:%M}", "project": p, "summary": t[:400]} for s, p, t in rows]


def tool_facts(conn, subject: str | None = None) -> list[dict]:
    rows = conn.execute(
        "SELECT kind, subject, statement, last_seen FROM facts "
        "WHERE %s::text IS NULL OR subject ILIKE '%%' || %s || '%%' OR statement ILIKE '%%' || %s || '%%' "
        "ORDER BY kind, subject LIMIT 40", (subject, subject, subject)
    ).fetchall()
    return [{"kind": k, "subject": s, "fact": st, "last_seen": str(ls)} for k, s, st, ls in rows]


TOOLS = {
    "search_memory": (tool_search_memory, "Search everything PAM remembers (pages, commits, files, terminal, "
                      "work-session summaries) by meaning. Returns ids, titles, links, dates and snippets.",
                      {"query": ("string", "what to look for, in plain words"),
                       "limit": ("integer", "how many results, default 6"),
                       "source": ("string", "optional: browser, git, file, terminal or session")}, ["query"]),
    "read_item": (tool_read_item, "Read the full text of one search result by its id.",
                  {"id": ("integer", "the id from search_memory")}, ["id"]),
    "daily_note": (tool_daily_note, "The summary of what the person worked on one day.",
                   {"day": ("string", "YYYY-MM-DD, 'today' or 'yesterday'")}, []),
    "activity": (tool_activity, "Work-session summaries, newest first, for the last N days, optionally "
                 "for one project.", {"days_back": ("integer", "1-31, default 1"),
                                      "project": ("string", "optional project name")}, []),
    "facts": (tool_facts, "Lasting facts PAM has learned about the person, their projects, tools and "
              "preferences.", {"subject": ("string", "optional filter, e.g. a project name")}, []),
}


def tool_schemas() -> list[dict]:
    return [{"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "required": req,
                       "properties": {k: {"type": t, "description": d} for k, (t, d) in props.items()}}}}
        for name, (_, desc, props, req) in TOOLS.items()]


def run_tool(conn, name: str, args: dict) -> str:
    if name not in TOOLS:
        return json.dumps({"error": f"unknown tool {name}"})
    fn = TOOLS[name][0]
    try:
        result = fn(conn, **{k: v for k, v in (args or {}).items() if v not in (None, "")})
    except Exception as e:  # tell the model, so it can try something else
        log.warning("tool %s(%s) failed: %s", name, args, e)
        result = {"error": str(e)[:300]}
    return json.dumps(result, default=str, ensure_ascii=False)


# --- The loop ----------------------------------------------------------------

@dataclass
class Answer:
    text: str
    steps: list[tuple[str, dict]] = field(default_factory=list)   # tools called, in order
    seconds: float = 0.0

    def trace(self) -> str:
        """One line showing what PAM looked at, e.g. search_memory("pgvector") → read_item(42)."""
        def fmt(name, args):
            vals = ", ".join(json.dumps(v, ensure_ascii=False) for v in (args or {}).values())
            return f"{name}({vals})"
        return " → ".join(fmt(n, a) for n, a in self.steps)


def ask(conn: psycopg.Connection, question: str, history: list[dict] | None = None,
        chat=None, max_steps: int | None = None) -> Answer:
    """Answer one question. history: earlier {"role", "content"} turns of this conversation.

    chat: the model call, replaceable in tests (defaults to Ollama's client.chat).
    """
    chat = chat or _client.chat
    max_steps = max_steps or config.CHAT_MAX_STEPS
    start = time.monotonic()
    now = datetime.now().astimezone()
    messages: list = [{"role": "system", "content": SYSTEM.format(today=f"{now:%A %d %B %Y}", now=f"{now:%H:%M}")}]
    messages += history or []
    messages.append({"role": "user", "content": question})
    steps: list[tuple[str, dict]] = []
    token = _question.set(question)
    try:
        return _loop(conn, chat, messages, steps, max_steps, start)
    finally:
        _question.reset(token)


def _loop(conn, chat, messages: list, steps: list, max_steps: int, start: float) -> Answer:
    for step in range(max_steps + 1):
        last = step == max_steps
        resp = chat(model=config.CHAT_MODEL, messages=messages, tools=None if last else tool_schemas(),
                    think=False, options={"temperature": 0.2, "num_predict": 1024})
        usage.record("chat", resp)
        msg = resp.message
        calls = [] if last else (msg.tool_calls or [])
        if not calls:
            text = (msg.content or "").strip() or "Sorry, I couldn't come up with an answer."
            return Answer(text, steps, time.monotonic() - start)
        messages.append(msg)
        for call in calls:
            name, args = call.function.name, dict(call.function.arguments or {})
            steps.append((name, args))
            log.info("chat tool %s(%s)", name, args)
            messages.append({"role": "tool", "tool_name": name, "content": run_tool(conn, name, args)})
    raise AssertionError("unreachable")


class Conversations:
    """Short-term memory of each Slack conversation, so follow-ups like "and the day before?" work."""

    def __init__(self, idle_minutes: float | None = None, max_turns: int = 6, clock=time.monotonic):
        self.idle = (idle_minutes or config.CHAT_HISTORY_MIN) * 60
        self.max_turns, self.clock = max_turns, clock
        self._store: dict[str, tuple[float, list[dict]]] = {}

    def get(self, key: str) -> list[dict]:
        at, turns = self._store.get(key, (0.0, []))
        return list(turns) if self.clock() - at < self.idle else []

    def add(self, key: str, question: str, answer: str) -> None:
        turns = self.get(key) + [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        self._store[key] = (self.clock(), turns[-2 * self.max_turns:])

    def reset(self, key: str) -> None:
        self._store.pop(key, None)
