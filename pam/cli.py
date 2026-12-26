"""Command line: `pam setup`, `pam serve`, `pam recall "query"` and friends."""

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
    if config.HOST not in ("127.0.0.1", "localhost", "::1"):
        logging.getLogger("pam").warning(
            "PAM_HOST=%s: the server is reachable from other machines. Your memory is protected "
            "only by the API token. Use 127.0.0.1 unless you really need this.", config.HOST)
    from pam import jev

    if jev.enabled():
        logging.getLogger("pam").warning(
            "Jev is ON (PAM_JEV=%s): alert-judge prompts, with text from your pages, are sent to %s. "
            "Set PAM_JEV=off to keep everything on this machine.", config.JEV_MODE, config.JEV_URL)
    config.api_token()  # create it on first run, so `pam token` and the extension agree
    from pam import migrate

    try:
        if applied := migrate.migrate():  # an upgrade may bring new tables
            logging.getLogger("pam").info("applied migrations: %s", ", ".join(applied))
    except Exception as e:  # serve anyway; `pam doctor` says what's wrong
        logging.getLogger("pam").error("database migrations failed: %s", e)
    uvicorn.run("pam.server:app", host=config.HOST, port=args.port, reload=args.reload)


def cmd_setup(args: argparse.Namespace) -> None:
    from pam import setup_wizard

    sys.exit(setup_wizard.main(yes=args.yes, model=args.model, use_brew=not args.no_brew,
                               service_install=not args.no_service))


def cmd_doctor(args: argparse.Namespace) -> None:
    from pam import doctor

    sys.exit(doctor.report(doctor.run(deep=args.deep)))


def cmd_migrate(args: argparse.Namespace) -> None:
    from pam import migrate

    if args.create and migrate.create_database():
        print("created the database")
    applied = migrate.migrate()
    print("applied: " + ", ".join(applied) if applied else "database is up to date")


def cmd_service(args: argparse.Namespace) -> None:
    from pam import service

    if args.action == "install":
        service.install()
    elif args.action == "uninstall":
        service.uninstall()
    elif args.action == "restart":
        service.restart()
    else:
        service.status()


def cmd_update(args: argparse.Namespace) -> None:
    import os
    import shutil
    import subprocess

    from pam import service

    def run(cmd, cwd=None):
        print("$ " + " ".join(cmd))
        subprocess.run(cmd, check=True, cwd=cwd)

    if root := service.checkout_root():
        run(["git", "pull", "--ff-only"], cwd=root)
        run(["uv", "sync"], cwd=root)
    elif shutil.which("uv"):
        run(["uv", "tool", "upgrade", "pam-memory"])
    else:
        run([sys.executable, "-m", "pip", "install", "--upgrade", "pam-memory"])
    # Run the new code, not this already-loaded old copy.
    run([sys.executable, "-m", "pam", "migrate"])
    from pam import setup_wizard

    if ext := setup_wizard.extension_dir():
        print(f"extension files refreshed in {ext}: click reload on chrome://extensions")
    if sys.platform == "darwin" and os.path.exists(service.PLIST):
        service.install()  # rewrites the plist too, in case its paths changed
        print("PAM restarted")


def cmd_token(args: argparse.Namespace) -> None:
    """Print the local API token, to paste into the Chrome extension."""
    print(config.api_token())


def _print_web(query: str, limit: int, time_range: str | None = None, verbose: bool = True) -> int:
    """Print web results; returns 1 if web search failed (so the command can exit non-zero)."""
    from pam import web

    try:
        hits = web.search(query, limit, time_range=time_range)
    except web.WebSearchError as e:
        print(f"Web search unavailable: {e}")
        return 1
    if not hits:
        print("The web search found nothing.")
    for i, h in enumerate(hits, 1):
        print(f"{i}. {h.title}")
        print(f"   {h.domain}" + (f" · {h.published[:10]}" if h.published else ""))
        print(f"   {h.url}")
        if verbose and h.snippet:
            print(f"   {h.snippet}")
        print()
    return 0


def cmd_web(args: argparse.Namespace) -> None:
    sys.exit(_print_web(" ".join(args.query), args.limit, args.time, verbose=not args.quiet))


def cmd_recall(args: argparse.Namespace) -> None:
    from pam import db, events

    query = " ".join(args.query)
    with db.connect() as conn:
        hits = events.search_memory(conn, query, limit=args.limit, source=args.source)
    if args.json:
        import json

        print(json.dumps([
            {"title": h.title, "url": h.url, "source": h.source,
             "date": h.created_at.isoformat(), "similarity": 1 - h.distance}
            for h in hits
        ]))
        return
    if args.web:
        print("From your memory\n")
    if not hits:
        print("No memories yet. Browse some allowlisted pages with the extension on.")
        if args.web:
            print("\nFrom the web\n")
            _print_web(query, args.limit, verbose=args.verbose)
        return
    for i, h in enumerate(hits, 1):
        when = h.created_at.astimezone().strftime("%a %d %b %Y, %H:%M")
        # Cosine distance runs 0 (same meaning) to 2 (opposite); show it as a 0-100 match.
        match = max(0, round((1 - h.distance) * 100))
        print(f"{i}. {h.title or '(untitled)'}")
        # -v also shows the id that `pam forget --id` takes (session summaries have negative ids; they can't be forgotten)
        ident = f" · id {h.id}" if args.verbose and h.id > 0 else ""
        print(f"   {when} · {match}% match · {h.source}{ident}")
        if h.url:
            print(f"   {h.url}")
        if args.verbose or h.source == "session":
            print(f"   {h.snippet.replace(chr(10), ' ')}…")
        print()
    if args.web:
        print("From the web\n")
        _print_web(query, args.limit, verbose=args.verbose)


FORGET_SHOW = 20


def cmd_forget(args: argparse.Namespace) -> None:
    from pam import db, events

    with db.connect() as conn:
        found = events.find_for_forget(conn, url=args.url, site=args.site, event_id=args.id)
        if not found:
            print("Nothing in your memory matches that.")
            return
        print(f"Found {len(found)} item(s):\n")
        for f in found[:FORGET_SHOW]:
            when = f.created_at.astimezone().strftime("%d %b %Y %H:%M")
            print(f"  #{f.id}  {when}  {f.source:<8} {f.title or '(untitled)'}")
            if f.url:
                print(f"      {f.url}")
        if len(found) > FORGET_SHOW:
            print(f"  ...and {len(found) - FORGET_SHOW} more")
        print("\nThis deletes the saved items only. Session summaries, daily notes and facts already written")
        print("from them are not changed (remove a fact with `pam facts forget <id>`).")
        if not args.yes:
            try:
                answer = input(f"\nDelete {len(found)} item(s)? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().lower() not in ("y", "yes"):
                print("Nothing deleted.")
                return
        print(f"Deleted {events.forget(conn, [f.id for f in found])} item(s).")


def cmd_suggestions(args: argparse.Namespace) -> None:
    from pam import db

    if args.web:
        with db.connect() as conn:
            rows = conn.execute(
                """SELECT w.id, w.created_at, w.decision, w.score, w.query, w.title, w.url, w.reason, w.why, e.title
                   FROM web_suggestions w JOIN events e ON e.id = w.event_id ORDER BY w.id DESC LIMIT %s""",
                (args.limit,)).fetchall()
        if not rows:
            print("No web checks yet. They run when PAM_WEB_ALERTS=1 and web search is set up.")
        for wid, at, decision, score, query, title, url, reason, why, now_t in rows:
            print(f"web#{wid} {at.astimezone():%d %b %H:%M} {decision.upper():6} "
                  f"score={score if score is None else round(score, 2)}")
            print(f"   now:    {now_t}\n   query:  {query or '(no search)'}")
            if url:
                print(f"   web:    {title}\n           {url}")
            print(f"   {reason or ''}\n   ({why})\n")
        return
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


def cmd_memory(args: argparse.Namespace) -> None:
    from datetime import date

    from pam import db, memory

    with db.connect() as conn:
        if args.job in ("sessions", "all"):
            print(f"sessions: wrote {memory.summarise_sessions(conn, max_blocks=args.max_blocks)}")
        if args.job in ("daily", "all"):
            if args.date:
                note = memory.write_daily_note(conn, date.fromisoformat(args.date))
                print(note or "No sessions that day.")
            else:
                print(f"daily notes: wrote {memory.write_daily_notes(conn)}")
        if args.job in ("facts", "all"):
            added, updated = memory.update_facts(conn)
            print(f"facts: {added} added, {updated} updated")
        if args.job == "retention":
            print(f"retention: deleted {memory.apply_retention(conn)} raw events")


def cmd_today(args: argparse.Namespace) -> None:
    from datetime import date, timedelta

    from pam import db, memory

    day = date.today() - timedelta(days=1 if args.yesterday else 0)
    with db.connect() as conn:
        memory.summarise_sessions(conn)
        note = memory.write_daily_note(conn, day)
    print(note or "Nothing captured that day yet.")


def cmd_facts(args: argparse.Namespace) -> None:
    from pam import db, memory

    with db.connect() as conn:
        if args.facts_cmd == "add":
            print(f"saved fact #{memory.add_fact(conn, args.kind, args.subject, ' '.join(args.statement))} (pinned)")
            return
        if args.facts_cmd == "forget":
            n = conn.execute("DELETE FROM facts WHERE id = %s", (args.id,)).rowcount
            print("forgotten" if n else f"no fact #{args.id}")
            return
        rows = conn.execute(
            "SELECT id, kind, subject, statement, last_seen, pinned FROM facts ORDER BY kind, subject"
        ).fetchall()
    if not rows:
        print("No facts yet. They are distilled weekly from daily notes (or run: pam memory facts).")
    for fid, kind, subject, statement, last_seen, pinned in rows:
        print(f"#{fid} [{kind}] {subject}{' 📌' if pinned else ''}: {statement}  (last seen {last_seen:%d %b})")


def cmd_ask(args: argparse.Namespace) -> None:
    from pam import chat, db

    with db.connect() as conn:
        ans = chat.ask(conn, " ".join(args.question), use_web=not args.no_web)
    print(ans.text)
    if ans.steps:
        print(f"\n(looked at: {ans.trace()} · {ans.seconds:.0f}s)")


def cmd_tuning(args: argparse.Namespace) -> None:
    from pam import db, tuning

    with db.connect() as conn:
        if args.now:
            print(tuning.retune(conn, force=True) or "No change.")
        print(tuning.report(conn).replace("*", ""))


def cmd_usage(args: argparse.Namespace) -> None:
    from pam import db, usage

    with db.connect() as conn:
        print(usage.report(conn, args.days))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pam", description="Personal Assistant Memory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="run the local capture server")
    p_serve.add_argument("--port", type=int, default=config.PORT)
    p_serve.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    p_serve.add_argument("--no-slack", action="store_true", help="don't start the Slack bot")
    p_serve.set_defaults(func=cmd_serve)

    p_setup = sub.add_parser("setup", help="install and configure everything PAM needs (run this first)")
    p_setup.add_argument("--yes", "-y", action="store_true", help="accept the defaults, ask nothing")
    p_setup.add_argument("--model", help="chat model to use instead of the one picked for your RAM")
    p_setup.add_argument("--no-brew", action="store_true", help="don't install anything; use what's running")
    p_setup.add_argument("--no-service", action="store_true", help="don't install the background service")
    p_setup.set_defaults(func=cmd_setup)

    p_doc = sub.add_parser("doctor", help="check that every piece works, with a fix for each problem")
    p_doc.add_argument("--deep", action="store_true", help="also ask the chat model a question")
    p_doc.set_defaults(func=cmd_doctor)

    p_mig = sub.add_parser("migrate", help="create or upgrade the database tables")
    p_mig.add_argument("--create", action="store_true", help="create the database first if it's missing")
    p_mig.set_defaults(func=cmd_migrate)

    p_svc = sub.add_parser("service", help="the background service that runs PAM at login (macOS)")
    p_svc.add_argument("action", choices=["install", "uninstall", "restart", "status"], nargs="?", default="status")
    p_svc.set_defaults(func=cmd_service)

    p_up = sub.add_parser("update", help="upgrade PAM, its tables and the extension files, then restart")
    p_up.set_defaults(func=cmd_update)

    p_tok = sub.add_parser("token", help="print the local API token (paste it into the Chrome extension)")
    p_tok.set_defaults(func=cmd_token)

    p_recall = sub.add_parser("recall", help="search your memory by meaning")
    p_recall.add_argument("query", nargs="+", help="describe what you're looking for")
    p_recall.add_argument("-n", "--limit", type=int, default=5)
    p_recall.add_argument("--source", choices=["browser", "git", "file", "terminal", "manual", "session"])
    p_recall.add_argument("-v", "--verbose", action="store_true", help="show a text snippet")
    output = p_recall.add_mutually_exclusive_group()
    output.add_argument("-w", "--web", action="store_true", help="also search the web (needs PAM_SEARXNG_URL)")
    output.add_argument("--json", action="store_true", help="print memory results as a JSON array")
    p_recall.set_defaults(func=cmd_recall)

    p_forget = sub.add_parser("forget", help="delete saved pages, commits or files from your memory")
    which = p_forget.add_mutually_exclusive_group(required=True)
    which.add_argument("--url", help="every visit to this exact page or link")
    which.add_argument("--site", help="a site and its subdomains, e.g. example.com")
    which.add_argument("--id", type=int, help="one item, by the id `pam recall -v` shows")
    p_forget.add_argument("--yes", "-y", action="store_true", help="don't ask first")
    p_forget.set_defaults(func=cmd_forget)

    p_web = sub.add_parser("web", help="search the web through your own SearXNG (nothing is saved)")
    p_web.add_argument("query", nargs="+")
    p_web.add_argument("-n", "--limit", type=int, default=config.WEB_RESULTS)
    p_web.add_argument("--time", choices=["day", "week", "month", "year"], help="only recent results")
    p_web.add_argument("-q", "--quiet", action="store_true", help="titles and links only")
    p_web.set_defaults(func=cmd_web)

    p_ask = sub.add_parser("ask", help="ask your memory a question (chat agent with tools)")
    p_ask.add_argument("question", nargs="+")
    p_ask.add_argument("--no-web", action="store_true", help="answer from memory only, even if web search is set up")
    p_ask.set_defaults(func=cmd_ask)

    p_tune = sub.add_parser("tuning", help="alert thresholds and how your ratings changed them")
    p_tune.add_argument("--now", action="store_true", help="re-check your ratings now")
    p_tune.set_defaults(func=cmd_tuning)

    p_use = sub.add_parser("usage", help="tokens the model read and wrote, and what compression saved")
    p_use.add_argument("--days", type=float, default=7)
    p_use.set_defaults(func=cmd_usage)

    p_sug = sub.add_parser("suggestions", help="what the agent decided recently, and why")
    p_sug.add_argument("-n", "--limit", type=int, default=10)
    p_sug.add_argument("--web", action="store_true", help="the web checks instead (PAM_WEB_ALERTS)")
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

    p_mem = sub.add_parser("memory", help="run a layered-memory job now")
    p_mem.add_argument("job", choices=["sessions", "daily", "facts", "retention", "all"])
    p_mem.add_argument("--date", help="for daily: write the note for this YYYY-MM-DD")
    p_mem.add_argument("--max-blocks", type=int, default=None, help="for sessions: how many blocks this run")
    p_mem.set_defaults(func=cmd_memory)

    p_today = sub.add_parser("today", help="today's daily note, written now")
    p_today.add_argument("--yesterday", action="store_true")
    p_today.set_defaults(func=cmd_today)

    p_facts = sub.add_parser("facts", help="lasting facts PAM keeps about you")
    facts_sub = p_facts.add_subparsers(dest="facts_cmd")
    f = facts_sub.add_parser("add", help="add or correct a fact yourself (pinned)")
    f.add_argument("kind", choices=["project", "tool", "topic", "person", "preference", "other"])
    f.add_argument("subject")
    f.add_argument("statement", nargs="+")
    f = facts_sub.add_parser("forget", help="delete a fact")
    f.add_argument("id", type=int)
    p_facts.set_defaults(func=cmd_facts)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
