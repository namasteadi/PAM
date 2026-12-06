"""Check the judge on hand-made (now, past) pairs.

Run with: uv run python scripts/eval_judge.py [--model qwen3.5:9b]
Prints each verdict, then accuracy, parse rate and latency.
"""

import argparse
import statistics

from pam import config
from pam.judge import Item, judge

T = lambda title, text: Item(title=title, url=None, text=text)  # noqa: E731

# (now, past, should_be_useful)
PAIRS = [
    (T("pgvector HNSW index parameters", "Tuning m and ef_construction for HNSW indexes in pgvector; ef_search trades recall for speed."),
     T("Speeding up vector search in Postgres", "I compared IVFFlat and HNSW in pgvector. HNSW with m=16 gave the best recall; set hnsw.ef_search per query."), True),
    (T("FastAPI CORS errors from a Chrome extension", "Requests from chrome-extension:// origin blocked by CORS; how to configure CORSMiddleware allow_origin_regex."),
     T("Chrome MV3 extension fetch to localhost", "In Manifest V3, add host_permissions for http://localhost/* so the service worker can fetch your local API without CORS problems."), True),
    (T("Sourdough starter not rising", "My starter stopped doubling after I moved it to the fridge. Feeding ratio 1:1:1."),
     T("pgvector HNSW index parameters", "Tuning m and ef_construction for HNSW indexes in pgvector."), False),
    (T("Writing a launchd plist for a Python server", "KeepAlive and RunAtLoad keys, StandardOutPath for logs, launchctl bootstrap gui/UID."),
     T("Run a script at login on macOS", "Use a LaunchAgent in ~/Library/LaunchAgents with RunAtLoad true; load it with launchctl bootstrap."), True),
    (T("GitHub", "Build software better, together. GitHub is where people build software."),
     T("GitHub · Where software is built", "Join the world's most widely adopted developer platform. Sign up for GitHub."), False),
    (T("Slack Socket Mode with Bolt for Python", "SocketModeHandler(app, xapp token).start(); needs connections:write app-level token."),
     T("Slack bot slash commands without a public URL", "With Socket Mode enabled, slash commands and events arrive over the websocket, so no request URL is needed."), True),
    (T("Marathon taper plan", "Reduce mileage by 20-30% per week over the last three weeks before race day."),
     T("Intro to Rust ownership", "Each value has one owner; borrowing lets you reference without taking ownership."), False),
    (T("Redacting API keys from logs with regex", "Patterns for AWS AKIA keys, GitHub ghp_ tokens, Slack xoxb tokens."),
     T("Secret scanning patterns", "Common regexes for detecting leaked credentials: AKIA[0-9A-Z]{16}, ghp_[A-Za-z0-9]{36}, xox[bp]-..."), True),
    (T("Python list comprehension syntax", "[x*2 for x in items if x > 0]"),
     T("Hacker News front page", "Show HN: a new static site generator. Ask HN: what are you working on? Rust 2.0 released."), False),
    (T("Debugging psycopg3 'can't adapt type numpy.ndarray'", "Inserting embeddings into a vector column fails with can't adapt type."),
     T("Using pgvector with psycopg 3", "Call register_vector(conn) from pgvector.psycopg so numpy arrays are sent as the vector type."), True),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=config.CHAT_MODEL)
    args = ap.parse_args()

    correct, parsed, times = 0, 0, []
    for i, (now, past, expected) in enumerate(PAIRS, 1):
        try:
            v, secs = judge(now, past, model=args.model)
            parsed += 1
            times.append(secs)
            ok = v.useful == expected
            correct += ok
            print(f"{'✓' if ok else '✗'} {i:2}. useful={v.useful!s:5} score={v.score:.2f} ({secs:.1f}s) {v.reason}")
        except Exception as e:  # a parse failure counts against the judge
            print(f"✗ {i:2}. ERROR {e}")
    n = len(PAIRS)
    print(f"\nmodel {args.model}: {correct}/{n} correct, {parsed}/{n} parsed, "
          f"median {statistics.median(times):.1f}s, max {max(times):.1f}s")


if __name__ == "__main__":
    main()
