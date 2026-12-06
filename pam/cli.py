"""Command line: `pam serve` and `pam recall "query"`."""

import argparse
import sys

from pam import config


def cmd_serve(args: argparse.Namespace) -> None:
    import logging

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from pam import worker

    worker.start()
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


def cmd_suggestions(args: argparse.Namespace) -> None:
    from pam import db

    with db.connect() as conn:
        rows = conn.execute(
            """SELECT s.id, s.created_at, s.decision, s.score, s.feedback, e.title, p.title, s.reason, s.why
               FROM suggestions s JOIN events e ON e.id = s.event_id
               LEFT JOIN events p ON p.id = s.past_event_id
               ORDER BY s.id DESC LIMIT %s""",
            (args.limit,),
        ).fetchall()
    if not rows:
        print("No suggestions yet.")
    for sid, at, decision, score, fb, now_t, past_t, reason, why in rows:
        mark = {1: " 👍", -1: " 👎"}.get(fb, "")
        print(f"#{sid} {at.astimezone():%d %b %H:%M} {decision.upper():6} score={score if score is None else round(score, 2)}{mark}")
        print(f"   now:  {now_t}\n   past: {past_t}\n   {reason}\n   ({why})\n")


def cmd_feedback(args: argparse.Namespace) -> None:
    from pam import db, digest

    with db.connect() as conn:
        ok = digest.record_feedback(conn, args.id, 1 if args.vote == "up" else -1)
    print("Thanks, saved." if ok else f"No suggestion #{args.id}.")


def cmd_digest(args: argparse.Namespace) -> None:
    from pam import db, digest

    with db.connect() as conn:
        n = digest.send(conn)
    print(f"Sent a digest with {n} item(s)." if n else "Nothing waiting for the digest.")


def cmd_git(args: argparse.Namespace) -> None:
    from pam.sources import git

    if args.git_cmd == "capture":
        r = git.capture(args.repo, args.rev)
        print(r.get("status"), r.get("reason") or f"event #{r.get('id')}")
    elif args.git_cmd == "install-hook":
        for repo in args.repos:
            print(f"{repo}: {git.install_hook(repo)}")
    elif args.git_cmd == "uninstall-hook":
        for repo in args.repos:
            print(f"{repo}: {git.uninstall_hook(repo)}")
    elif args.git_cmd == "backfill":
        for repo in args.repos:
            stored, skipped = git.backfill(repo, since=args.since)
            print(f"{repo}: stored {stored} commit(s), skipped {skipped}")


def cmd_history(args: argparse.Namespace) -> None:
    from pam.sources import terminal

    stored, skipped = terminal.import_history(since_days=args.days)
    print(f"stored {stored} hour(s) of terminal history, skipped {skipped}")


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

    p_sug = sub.add_parser("suggestions", help="what the agent decided recently, and why")
    p_sug.add_argument("-n", "--limit", type=int, default=10)
    p_sug.set_defaults(func=cmd_suggestions)

    p_fb = sub.add_parser("feedback", help="rate a suggestion")
    p_fb.add_argument("id", type=int)
    p_fb.add_argument("vote", choices=["up", "down"])
    p_fb.set_defaults(func=cmd_feedback)

    p_dg = sub.add_parser("digest", help="send the digest of medium matches now")
    p_dg.set_defaults(func=cmd_digest)

    p_git = sub.add_parser("git", help="remember git commits")
    git_sub = p_git.add_subparsers(dest="git_cmd", required=True)
    g = git_sub.add_parser("capture", help="send one commit (the hook runs this)")
    g.add_argument("--repo", default=".")
    g.add_argument("--rev", default="HEAD")
    for name, help_ in (("install-hook", "capture every new commit in these repos"),
                        ("uninstall-hook", "stop capturing commits in these repos")):
        g = git_sub.add_parser(name, help=help_)
        g.add_argument("repos", nargs="+")
    g = git_sub.add_parser("backfill", help="import past commits (no pop-ups)")
    g.add_argument("repos", nargs="+")
    g.add_argument("--since", default="90 days ago")
    p_git.set_defaults(func=cmd_git)

    p_hist = sub.add_parser("history", help="import terminal history (zsh), one event per hour")
    p_hist.add_argument("--days", type=float, default=7)
    p_hist.set_defaults(func=cmd_history)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
