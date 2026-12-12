"""A/B test on your own memory: the alert judge with and without Jev.

Replays recent judge decisions (the `suggestions` table) plus the 10 hand-labelled
pairs from eval_judge.py through two arms, each prompt sent once:

  local        the local model (the original PAM judge, full untrimmed prompt)
  jev          Jev on the same prompt

The baseline is the original untrimmed judge, the same baseline as the JAX
benchmark (on its own branch), so the numbers compare.

Gate mode needs no extra calls: it is Jev's answer, then the local verdict only
when Jev's probability is at least the gate. So it is computed from the two arms
above, for several gate values.

This sends judge prompts (text of a current and a past page) to TypeSafe's API,
so it only runs with --send. It writes nothing to your memory.

Run with: uv run python scripts/jev_bench.py --send [--judge 30]
Results go to bench-results/jev-*.{md,json} (git-ignored: they contain snippets of your memory).
"""

import argparse
import json
import pathlib
import statistics
import sys
import time
import uuid
from datetime import date

from pam import config

config.USAGE_LOG = False  # don't mix benchmark calls into your usage log

from pam import db, jev, judge, llm, tuning, usage  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from eval_judge import PAIRS  # noqa: E402

GATES = (0.05, 0.10, 0.15, 0.20, 0.30)


class Meter:
    """Wraps the Ollama chat call: tags each prompt so the prefix cache can't hide tokens, keeps the counts."""

    def __init__(self, real):
        self.real, self.calls = real, []

    def __call__(self, **kw):
        msgs = list(kw["messages"])
        msgs[0] = {**msgs[0], "content": f"(benchmark {uuid.uuid4().hex[:8]})\n" + msgs[0]["content"]}
        kw["messages"] = msgs
        resp = self.real(**kw)
        self.calls.append(usage.from_response(resp))
        return resp

    def take(self):
        calls, self.calls = self.calls, []
        return sum(c.prompt_tokens for c in calls), sum(c.output_tokens for c in calls), sum(c.total_ms for c in calls)


def bucket(useful: bool, score: float, t) -> str:
    if not useful or score < t.digest_score:
        return "drop"
    return "notify" if score >= t.notify_score else "digest"


def run_pair(meter, now, past, t) -> dict:
    meter.take()
    v, _ = judge.local(now, past)
    pin, pout, ms = meter.take()
    a = jev.ask(judge.prompt(now, past), kind="bench")
    jv = judge.from_jev(a.p_useful, past)
    return {
        "local": {"useful": v.useful, "score": v.score, "reason": v.reason, "decision": bucket(v.useful, v.score, t),
                  "in": pin, "out": pout, "ms": ms},
        "jev": {"p": a.p_useful, "decision": bucket(jv.useful, jv.score, t), "in": a.input_tokens,
                "out": a.output_tokens, "ms": int(a.seconds * 1000), "model": a.model},
    }


def gate(sample: dict, g: float) -> dict:
    """What gate mode would have done: Jev first, the local judge only if p >= g."""
    j, loc = sample["jev"], sample["local"]
    passed = j["p"] >= g
    return {"decision": loc["decision"] if passed else "drop", "local_in": loc["in"] if passed else 0,
            "local_out": loc["out"] if passed else 0, "jev_in": j["in"], "ms": j["ms"] + (loc["ms"] if passed else 0),
            "local_ms": loc["ms"] if passed else 0, "passed": passed}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--judge", type=int, default=30, help="recent judge decisions to replay")
    ap.add_argument("--send", action="store_true", help="confirm: send judge prompts to TypeSafe's API")
    ap.add_argument("--out", default="bench-results")
    args = ap.parse_args()
    if not args.send:
        sys.exit("This sends page text to TypeSafe's API. Re-run with --send to confirm.")
    if not config.TYPESAFE_API_KEY:
        sys.exit("No TypeSafe key: set PAM_TYPESAFE_API_KEY or PAM_TYPESAFE_API_KEY_FILE.")

    meter = Meter(llm._client.chat)
    llm._client.chat = meter
    started = time.monotonic()
    real, labelled = [], []
    with db.connect() as conn:
        t = tuning.current(conn)
        rows = conn.execute(
            """SELECT s.id, s.decision, s.feedback, e.title, e.url, e.text, p.title, p.url, p.text, p.created_at
               FROM suggestions s JOIN events e ON e.id = s.event_id JOIN events p ON p.id = s.past_event_id
               ORDER BY s.id DESC LIMIT %s""", (args.judge,)).fetchall()
        days = float(conn.execute("SELECT least(14, greatest(1, extract(epoch FROM now() - min(created_at)) / 86400)) "
                                  "FROM events").fetchone()[0] or 1)
        sugg = conn.execute("SELECT count(*) FROM suggestions WHERE created_at > now() - interval '14 days'").fetchone()[0]
    judge_per_day = sugg / days * config.AGENT_JUDGE_TOP

    print(f"Local model {config.CHAT_MODEL}, Jev {config.JEV_MODEL}, thresholds digest {t.digest_score:.2f} / "
          f"pop-up {t.notify_score:.2f}")
    for sid, stored, fb, nt, nu, ntext, pt, pu, ptext, pat in rows:
        now = judge.Item(nt, nu, ntext)
        past = judge.Item(pt, pu, ptext, when=pat.astimezone().strftime("%d %b %Y"))
        try:
            s = run_pair(meter, now, past, t)
        except Exception as e:  # one bad sample shouldn't end the run
            print(f"  #{sid}: skipped ({str(e)[:120]})")
            continue
        s.update({"suggestion": sid, "stored": stored, "feedback": fb})
        real.append(s)
        print(f"  #{sid}: local {s['local']['in']} tok {s['local']['decision']} | jev {s['jev']['in']} tok "
              f"p={s['jev']['p']:.2f} {s['jev']['decision']}")
    for i, (now, past, expected) in enumerate(PAIRS, 1):
        try:
            s = run_pair(meter, now, past, t)
        except Exception as e:
            print(f"  pair {i}: skipped ({str(e)[:120]})")
            continue
        s["expected"] = expected
        labelled.append(s)
        print(f"  pair {i} (useful={expected}): local {s['local']['useful']} | jev p={s['jev']['p']:.2f}")

    report = summarise(real, labelled, judge_per_day, days, t)
    report.append(f"\n_Benchmark took {(time.monotonic() - started) / 60:.0f} min._")
    out = pathlib.Path(args.out)
    out.mkdir(exist_ok=True)
    (out / "jev-report.md").write_text("\n".join(report) + "\n")
    (out / "jev-results.json").write_text(json.dumps({"real": real, "labelled": labelled, "judge_per_day": judge_per_day},
                                                     indent=2, default=str, ensure_ascii=False))
    print("\n" + "\n".join(report))
    print(f"\nSaved {out / 'jev-report.md'} and {out / 'jev-results.json'}")


def summarise(real, labelled, per_day, days, t) -> list[str]:
    mean = lambda xs: statistics.mean(xs) if xs else 0.0  # noqa: E731
    lines = [f"# PAM judge: local model vs Jev ({date.today()}, {config.CHAT_MODEL} vs {config.JEV_MODEL})", "",
             f"{len(real)} replayed judge decisions, {len(labelled)} hand-labelled pairs.", "",
             "## Tokens and time per judge call (replayed decisions)", "",
             "| Arm | Local model tokens in / out | Jev tokens in | Avg time | Same decision as `local` |",
             "|---|---|---|---|---|"]
    base = [s["local"]["decision"] for s in real]

    def agree(decs):
        return f"{sum(a == b for a, b in zip(decs, base))}/{len(base)}"
    arms = {}
    for arm in ("local",):
        arms[arm] = (mean([s[arm]["in"] for s in real]), mean([s[arm]["out"] for s in real]), 0.0,
                     mean([s[arm]["ms"] for s in real]), [s[arm]["decision"] for s in real],
                     mean([s[arm]["ms"] for s in real]))
    for arm in ("jev",):
        arms[arm] = (0.0, 0.0, mean([s[arm]["in"] for s in real]), mean([s[arm]["ms"] for s in real]),
                     [s[arm]["decision"] for s in real], 0.0)
    for g in GATES:
        gs = [gate(s, g) for s in real]
        arms[f"gate @{g:.2f}"] = (mean([x["local_in"] for x in gs]), mean([x["local_out"] for x in gs]),
                                  mean([x["jev_in"] for x in gs]), mean([x["ms"] for x in gs]),
                                  [x["decision"] for x in gs], mean([x["local_ms"] for x in gs]))
    for arm, (lin, lout, jin, ms, decs, _) in arms.items():
        lines.append(f"| {arm} | {lin:,.0f} / {lout:,.0f} | {jin:,.0f} | {ms / 1000:.2f} s | {agree(decs)} |")

    lines += ["", "## Decision quality", ""]
    for arm in ("local", "jev"):
        if labelled:
            if arm.startswith("local"):
                ok = sum(s[arm]["useful"] == s["expected"] for s in labelled)
            else:
                ok = sum((s[arm]["p"] >= 0.5) == s["expected"] for s in labelled)
            lines.append(f"- Hand-labelled pairs, {arm}: {ok}/{len(labelled)} correct.")
    rated = [s for s in real if s["feedback"]]
    if rated:
        for arm in ("local", "jev"):
            hit = sum((s[arm]["decision"] != "drop") == (s["feedback"] > 0) for s in rated)
            lines.append(f"- Your 👍/👎 ({len(rated)} rated alerts), {arm}: agrees with you on {hit}/{len(rated)}.")
    if real:
        ps = [s["jev"]["p"] for s in real]
        lines.append(f"- Jev probability on replayed pairs: min {min(ps):.2f}, median {statistics.median(ps):.2f}, "
                     f"max {max(ps):.2f}. Local score vs Jev p, mean gap "
                     f"{mean([abs(s['local']['score'] - s['jev']['p']) for s in real]):.2f}.")
        for g in GATES:
            skipped = sum(s["jev"]["p"] < g for s in real)
            missed = sum(s["jev"]["p"] < g and s["local"]["decision"] != "drop" for s in real)
            lines.append(f"- Gate {g:.2f}: skips the local model on {skipped}/{len(real)}; "
                         f"{missed} of those were alerts in the `local` arm.")

    lines += ["", f"## A month at your pace ({per_day:.1f} judge calls a day, last {days:.1f} days)", "",
              "| Arm | Local model prompt tokens | Jev tokens | Local model time | Jev bill | Same traffic on Haiku / Sonnet / Opus 5.5 |",
              "|---|---|---|---|---|---|"]
    n = per_day * 30
    for arm, (lin, lout, jin, ms, _, local_ms) in arms.items():
        if "@" in arm and not arm.endswith(f"@{config.JEV_GATE:.2f}"):
            continue
        cloud = " / ".join(f"${usage.dollars(lin * n, lout * n, m):.2f}" for m in usage.REFERENCE_PRICES)
        lines.append(f"| {arm} | {lin * n:,.0f} | {jin * n:,.0f} | {local_ms * n / 3.6e6:.2f} h | "
                     f"${jev.dollars(jin * n):.4f} | {cloud} |")
    lines.append("\nJev bill: $%.3f per million input tokens, output free. The last column prices only the "
                 "local-model tokens at Anthropic list prices, as in the JAX benchmark." % config.JEV_PRICE_PER_M)
    return lines


if __name__ == "__main__":
    main()
