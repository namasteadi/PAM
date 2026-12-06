"""Command line: `pam serve` and `pam recall "query"`."""

import argparse
import sys

from pam import config


def cmd_serve(args: argparse.Namespace) -> None:
    import logging

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not args.no_slack:
        from pam import slack_bot

        slack_bot.start_in_background()
    uvicorn.run("pam.server:app", host=config.HOST, port=args.port, reload=args.reload)


def cmd_recall(args: argparse.Namespace) -> None:
    from pam import db, events

    with db.connect() as conn:
        hits = events.search(conn, " ".join(args.query), limit=args.limit, source=args.source)
    if not hits:
        print("No memories yet. Browse some allowlisted pages with the extension on.")
        return
    for i, h in enumerate(hits, 1):
        when = h.created_at.astimezone().strftime("%a %d %b %Y, %H:%M")
        # Cosine distance runs 0 (same meaning) to 2 (opposite); show it as a 0-100 match.
        match = max(0, round((1 - h.distance) * 100))
        print(f"{i}. {h.title or '(untitled)'}")
        print(f"   {when} · {match}% match · {h.source}")
        if h.url:
            print(f"   {h.url}")
        if args.verbose:
            print(f"   {h.snippet.replace(chr(10), ' ')}…")
        print()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pam", description="Personal Assistant Memory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="run the local capture server")
    p_serve.add_argument("--port", type=int, default=config.PORT)
    p_serve.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    p_serve.add_argument("--no-slack", action="store_true", help="don't start the Slack bot")
    p_serve.set_defaults(func=cmd_serve)

    p_recall = sub.add_parser("recall", help="search your memory by meaning")
    p_recall.add_argument("query", nargs="+", help="describe what you're looking for")
    p_recall.add_argument("-n", "--limit", type=int, default=5)
    p_recall.add_argument("--source", choices=["browser", "git", "file", "terminal", "manual"])
    p_recall.add_argument("-v", "--verbose", action="store_true", help="show a text snippet")
    p_recall.set_defaults(func=cmd_recall)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
