"""A/B test on your own memory: tokens PAM sends to the model with and without compression.

Builds the prompts PAM really builds (judge, session summaries, daily notes,
facts, chat) from your recent data and sends each to the model twice:
once with PAM_COMPRESS off (as before) and once with it on. Then it compares
tokens, prefill time and the answers, and projects a month of use.

It doesn't save anything to your memory. (The chat tool `daily_note` can
write a missing daily note, as asking PAM in Slack would.)

Ollama reuses the cached start of a prompt it has just seen, which would hide
part of it from the counts. Each call here starts with a unique tag, so every
prompt is counted in full, as a cloud API without caching would bill it.

Run with: uv run python scripts/token_bench.py [--judge 16] [--sessions 10] [--days 3] [--chat 5]
Results go to bench-results/ (git-ignored: they contain snippets of your memory).
"""

import argparse
import json
import pathlib
import statistics
import time
import uuid
from datetime import date

from pam import config

config.USAGE_LOG = False  # don't mix benchmark calls into your usage log

from pam import chat, db, judge, llm, memory, tuning, usage  # noqa: E402

QUESTIONS = [
    "What have I been working on this week?",
    "What do you know about my projects?",
    "What have I read about Postgres or vector search?",
    "Which Slack-related things did I look at recently?",
    "What did I change in the PAM code lately?",
]


class Meter:
    """Wraps the Ollama chat call: tags each prompt so nothing is cached, and keeps the token counts."""

    def __init__(self, real):
        self.real, self.calls = real, []

    def __call__(self, **kw):
        msgs = list(kw["messages"])
        if msgs and isinstance(msgs[0], dict) and msgs[0].get("role") == "system":
            msgs[0] = {**msgs[0], "content": f"(benchmark {uuid.uuid4().hex[:8]})\n" + msgs[0]["content"]}
        kw["messages"] = msgs
        resp = self.real(**kw)
        self.calls.append(usage.from_response(resp))
        return resp

    def take(self):
        calls, self.calls = self.calls, []
        return {"prompt": sum(c.prompt_tokens for c in calls), "output": sum(c.output_tokens for c in calls),
                "prompt_ms": sum(c.prompt_ms for c in calls), "total_ms": sum(c.total_ms for c in calls),
                "calls": len(calls)}


def both(meter, fn):
    """Run fn with compression off, then on. Returns [(result, tokens), (result, tokens)]."""
    out = []
    for flag in (False, True):
        config.COMPRESS = flag
        meter.take()
        try:
            result = fn()
        except Exception as e:  # one bad sample shouldn't end the run
            result = {"error": str(e)[:200]}
        out.append((result, meter.take()))
    config.COMPRESS = True
    return out


def bucket(v, t) -> str:
    if not v.useful or v.score < t.digest_score:
        return "drop"
    return "notify" if v.score >= t.notify_score else "digest"


def bench_judge(conn, meter, n):
    t = tuning.current(conn)
    rows = conn.execute(
        """SELECT s.id, e.title, e.url, e.text, p.title, p.url, p.text, p.created_at
           FROM suggestions s JOIN events e ON e.id = s.event_id JOIN events p ON p.id = s.past_event_id
           ORDER BY s.id DESC LIMIT %s""", (n,)).fetchall()
    samples = []
    for sid, nt, nu, ntext, pt, pu, ptext, pat in rows:
        now = judge.Item(nt, nu, ntext)
        past = judge.Item(pt, pu, ptext, when=pat.astimezone().strftime("%d %b %Y"))
        (v0, k0), (v1, k1) = both(meter, lambda: judge.judge(now, past)[0])
        if isinstance(v0, dict) or isinstance(v1, dict):
            continue
        samples.append({"suggestion": sid, "off": k0, "on": k1, "decision_off": bucket(v0, t),
                        "decision_on": bucket(v1, t), "score_off": v0.score, "score_on": v1.score,
                        "reason_off": v0.reason, "reason_on": v1.reason})
        print(f"  judge #{sid}: {k0['prompt']} -> {k1['prompt']} tokens, {bucket(v0, t)} / {bucket(v1, t)}")
    return samples


def bench_sessions(conn, meter, n):
    rows = conn.execute("SELECT id, started_at, event_ids, summary FROM sessions ORDER BY started_at DESC LIMIT %s",
                        (n * 4,)).fetchall()
    samples = []
    for sid, started, ids, stored in rows:
        if len(samples) >= n:
            break
        events = conn.execute("SELECT id, source, url, title, text, created_at, embedding FROM events "
                              "WHERE id = ANY(%s) ORDER BY created_at", (ids,)).fetchall()
        if not events:
            continue
        (r0, k0), (r1, k1) = both(meter, lambda: llm.ask(
            memory.SESSION_SYSTEM, memory._render_events(events), memory.SessionSummary, kind="session")[0])
        samples.append({"session": sid, "events": len(events), "off": k0, "on": k1,
                        "summary_off": getattr(r0, "summary", str(r0)), "summary_on": getattr(r1, "summary", str(r1))})
        print(f"  session #{sid} ({len(events)} events): {k0['prompt']} -> {k1['prompt']} tokens")
    return samples


def bench_daily(conn, meter, n):
    days = [d for (d,) in conn.execute("SELECT day FROM daily_notes ORDER BY day DESC LIMIT %s", (n,)).fetchall()]
    samples = []
    for d in days:
        def run():
            built = memory.daily_prompt(conn, d)
            return None if built is None else llm.ask(memory.DAILY_SYSTEM, built[0], memory.DailyNote,
                                                      kind="daily")[0].markdown()
        (r0, k0), (r1, k1) = both(meter, run)
        if r0 is None:
            continue
        samples.append({"day": str(d), "off": k0, "on": k1, "note_off": r0, "note_on": r1})
        print(f"  daily {d}: {k0['prompt']} -> {k1['prompt']} tokens")
    return samples


def bench_facts(conn, meter):
    today = date.today()

    def run():
        prompt = memory.facts_prompt(conn, today)
        return None if prompt is None else [f.model_dump() for f in llm.ask(
            memory.FACTS_SYSTEM, prompt, memory.FactList, kind="facts")[0].facts]
    (r0, k0), (r1, k1) = both(meter, run)
    if r0 is None:
        return []
    print(f"  facts: {k0['prompt']} -> {k1['prompt']} tokens")
    return [{"off": k0, "on": k1, "facts_off": r0, "facts_on": r1}]


def bench_chat(conn, meter, questions):
    samples = []
    for q in questions:
        (a0, k0), (a1, k1) = both(meter, lambda: chat.ask(conn, q, chat=meter))
        samples.append({"question": q, "off": k0, "on": k1,
                        "answer_off": getattr(a0, "text", str(a0)), "answer_on": getattr(a1, "text", str(a1)),
                        "trace_off": getattr(a0, "trace", lambda: "")(), "trace_on": getattr(a1, "trace", lambda: "")()})
        print(f"  chat '{q[:40]}': {k0['prompt']} -> {k1['prompt']} tokens ({k0['calls']}/{k1['calls']} steps)")
    return samples


def per_day(conn, chat_per_day: float) -> dict:
    """How many calls of each kind PAM makes on a typical day, from the last 14 days (or since the oldest event)."""
    days = conn.execute("SELECT least(14, greatest(1, extract(epoch FROM now() - min(created_at)) / 86400)) "
                        "FROM events").fetchone()[0]
    days = float(days or 1)
    sessions = conn.execute("SELECT count(*) FROM sessions WHERE created_at > now() - interval '14 days'").fetchone()[0]
    sugg = conn.execute("SELECT count(*) FROM suggestions WHERE created_at > now() - interval '14 days'").fetchone()[0]
    notes = conn.execute("SELECT count(*) FROM daily_notes WHERE day > current_date - 14").fetchone()[0]
    return {"days": days, "judge": sugg / days * config.AGENT_JUDGE_TOP, "session": sessions / days, "daily": max(notes, 1) / days,
            "facts": 1 / 7, "chat": chat_per_day}


def summarise(results: dict, volume: dict) -> tuple[str, dict]:
    lines = ["| Job | Samples | Avg prompt tokens before | After | Saved | Prefill time before → after |",
             "|---|---|---|---|---|---|"]
    month = {"off_in": 0.0, "on_in": 0.0, "off_out": 0.0, "on_out": 0.0, "off_ms": 0.0, "on_ms": 0.0}
    for kind, samples in results.items():
        if not samples:
            lines.append(f"| {kind} | 0 | – | – | – | no data yet |")
            continue
        avg = lambda arm, key: statistics.mean(s[arm][key] for s in samples)  # noqa: E731
        off, on = avg("off", "prompt"), avg("on", "prompt")
        saved = 1 - on / off if off else 0
        lines.append(f"| {kind} | {len(samples)} | {off:,.0f} | {on:,.0f} | {saved:.0%} | "
                     f"{avg('off', 'prompt_ms') / 1000:.1f}s → {avg('on', 'prompt_ms') / 1000:.1f}s |")
        calls = volume[kind] * 30
        month["off_in"] += off * calls
        month["on_in"] += on * calls
        month["off_out"] += avg("off", "output") * calls
        month["on_out"] += avg("on", "output") * calls
        month["off_ms"] += avg("off", "total_ms") * calls
        month["on_ms"] += avg("on", "total_ms") * calls
    return "\n".join(lines), month


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--judge", type=int, default=16, help="past judge decisions to replay")
    ap.add_argument("--sessions", type=int, default=10, help="session blocks to re-summarise")
    ap.add_argument("--days", type=int, default=3, help="daily notes to rewrite")
    ap.add_argument("--chat", type=int, default=5, help="chat questions to ask (from a built-in list)")
    ap.add_argument("--questions", help="file with one chat question per line (instead of the built-in list)")
    ap.add_argument("--no-facts", action="store_true")
    ap.add_argument("--chat-per-day", type=float, default=10, help="for the monthly projection")
    ap.add_argument("--out", default="bench-results")
    args = ap.parse_args()

    meter = Meter(llm._client.chat)
    llm._client.chat = meter  # every structured call goes through the meter
    questions = (pathlib.Path(args.questions).read_text().splitlines() if args.questions else QUESTIONS)[: args.chat]
    started = time.monotonic()
    with db.connect() as conn:
        print(f"Model: {config.CHAT_MODEL}")
        print("Judge…")
        results = {"judge": bench_judge(conn, meter, args.judge)}
        print("Session summaries…")
        results["session"] = bench_sessions(conn, meter, args.sessions)
        print("Daily notes…")
        results["daily"] = bench_daily(conn, meter, args.days)
        print("Facts…")
        results["facts"] = [] if args.no_facts else bench_facts(conn, meter)
        print("Chat…")
        results["chat"] = bench_chat(conn, meter, [q for q in questions if q.strip()])
        volume = per_day(conn, args.chat_per_day)

    table, month = summarise(results, volume)
    j = results["judge"]
    agree = sum(s["decision_off"] == s["decision_on"] for s in j)
    score_gap = statistics.mean(abs(s["score_off"] - s["score_on"]) for s in j) if j else 0
    saved_in = month["off_in"] - month["on_in"]
    report = [
        f"# PAM token benchmark ({date.today()}, {config.CHAT_MODEL})", "",
        "Each prompt was sent twice to the local model: compression off (as before), then on.", "",
        table, "",
        "## Quality",
        f"- Judge: same decision (drop / digest / pop-up) in {agree} of {len(j)} cases; "
        f"average score difference {score_gap:.2f}." if j else "- Judge: no past decisions to replay yet.",
        "- Session summaries, daily notes, facts and chat answers are side by side in results.json.", "",
        "## A month of PAM at your current pace",
        f"Calls per day (last {volume['days']:.1f} days): "
        + ", ".join(f"{k} {v:.1f}" for k, v in volume.items() if k != "days") + ".",
        f"- Prompt tokens: {month['off_in']:,.0f} → {month['on_in']:,.0f} ({saved_in:,.0f} fewer, "
        f"{saved_in / month['off_in']:.0%})." if month["off_in"] else "- No data.",
        f"- Model time on your Mac: {month['off_ms'] / 3.6e6:.1f} h → {month['on_ms'] / 3.6e6:.1f} h.",
        "- What the same traffic would cost on a cloud model (list prices, no caching):",
    ]
    for m in usage.REFERENCE_PRICES:
        before = usage.dollars(month["off_in"], month["off_out"], m)
        after = usage.dollars(month["on_in"], month["on_out"], m)
        report.append(f"  - {m}: ${before:.2f} → ${after:.2f} per month (${(before - after) * 12:.2f} a year saved)")
    report.append(f"\n_Benchmark took {(time.monotonic() - started) / 60:.0f} min._")

    out = pathlib.Path(args.out)
    out.mkdir(exist_ok=True)
    (out / "report.md").write_text("\n".join(report) + "\n")
    (out / "results.json").write_text(json.dumps({"results": results, "per_day": volume, "month": month},
                                                 indent=2, default=str, ensure_ascii=False))
    print("\n" + "\n".join(report))
    print(f"\nSaved {out / 'report.md'} and {out / 'results.json'}")


if __name__ == "__main__":
    main()
