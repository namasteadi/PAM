"""Git commits as memory.

A post-commit hook (installed per repo with `pam git install-hook`) runs
`pam git capture` in the background after every commit. It sends the repo,
branch, message, changed files and a trimmed diff. Secrets are redacted by the
server like any other event.

`pam git backfill` imports past commits so PAM has a history to compare with.
"""

import os
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from pam import db, events
from pam.sources.post import post_event

MAX_DIFF_CHARS = 3000
# Generated files make diffs noisy and add nothing to "what did I work on".
DIFF_EXCLUDES = [":(exclude)*.lock", ":(exclude)*lock.json", ":(exclude)*.min.js", ":(exclude)*.svg",
                 ":(exclude)*.ipynb", ":(exclude)*.map"]
HOOK_MARKER = "# pam-capture"


def _git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def commit_url(repo: str, sha: str) -> str:
    """A web link for supported forges, otherwise a local reference."""
    try:
        remote = _git(repo, "remote", "get-url", "origin").strip()
    except subprocess.CalledProcessError:
        remote = ""
    try:
        # Convert scp-style remotes to a URI before extracting host and repository.
        parsed = urlsplit(remote if "://" in remote else "ssh://" + remote.replace(":", "/", 1))
        host = parsed.hostname
        path = parsed.path.strip("/").removesuffix(".git")
        if parsed.scheme in ("http", "https", "ssh", "git") and path and host in (
            "github.com", "gitlab.com", "codeberg.org", "bitbucket.org"
        ):
            action = "commits" if host == "bitbucket.org" else "commit"
            return f"https://{host}/{path}/{action}/{sha}"
    except ValueError:
        pass  # Malformed remotes still have a usable local reference.
    return f"git://{Path(repo).resolve()}@{sha}"


def describe_commit(repo: str, rev: str = "HEAD") -> dict:
    repo = _git(repo, "rev-parse", "--show-toplevel").strip()
    sha, when, subject = _git(repo, "log", "-1", "--format=%H%x00%cI%x00%s", rev).strip().split("\x00")
    body = _git(repo, "log", "-1", "--format=%b", rev).strip()
    # Trailers (Co-Authored-By, Signed-off-by, ...) are noise for "what did I work on".
    body = "\n".join(line for line in body.splitlines()
                     if not re.match(r"^[A-Za-z-]+-by:\s", line, re.IGNORECASE)).strip()
    try:
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    except subprocess.CalledProcessError:
        branch = "?"
    files = _git(repo, "show", "--stat=120", "--format=", rev).strip()
    diff = _git(repo, "show", "--format=", "--no-color", "--unified=1", rev, "--", ".", *DIFF_EXCLUDES)
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n… (diff trimmed)"
    name = Path(repo).name
    text = (f"Repository: {name} (branch {branch})\nCommit: {subject}\n"
            + (f"\n{body}\n" if body else "")
            + f"\nFiles changed:\n{files}\n\nDiff:\n{diff}")
    return {
        "source": "git",
        "url": commit_url(repo, sha),
        "title": f"{name}: {subject}",
        "text": text,
        "created_at": when,
        "once": True,
    }


def capture(repo: str, rev: str = "HEAD") -> dict:
    """Called by the hook: send one commit to the server (so the agent loop runs)."""
    return post_event(describe_commit(repo, rev))


def backfill(repo: str, since: str = "90 days ago", limit: int = 500) -> tuple[int, int]:
    """Store past commits directly (no pop-ups for old work). Returns (stored, skipped)."""
    shas = _git(repo, "log", f"--since={since}", f"--max-count={limit}", "--no-merges", "--format=%H").split()
    stored = skipped = 0
    with db.connect() as conn:
        for sha in reversed(shas):
            e = describe_commit(repo, sha)
            r = events.store_event(conn, e["source"], e["url"], e["title"], e["text"],
                                   created_at=datetime.fromisoformat(e["created_at"]), once=True)
            stored += r.status == "stored"
            skipped += r.status != "stored"
    return stored, skipped


# --- hook install --------------------------------------------------------------

def _hooks_dir(repo: str) -> Path:
    path = _git(repo, "rev-parse", "--git-path", "hooks").strip()
    p = Path(path)
    return p if p.is_absolute() else Path(_git(repo, "rev-parse", "--show-toplevel").strip()) / p


def hook_script() -> str:
    pam_dir = Path(__file__).resolve().parents[2]
    uv = shutil.which("uv") or "uv"
    return (
        f"{HOOK_MARKER}: send this commit to PAM in the background; never blocks or fails the commit\n"
        f'( "{uv}" run --quiet --directory "{pam_dir}" pam git capture --repo "$(git rev-parse --show-toplevel)" '
        f">/dev/null 2>&1 & ) || true\n"
    )


def install_hook(repo: str) -> str:
    hooks = _hooks_dir(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "post-commit"
    if hook.exists():
        current = hook.read_text()
        if HOOK_MARKER in current:
            return f"already installed in {hook}"
        hook.write_text(current.rstrip("\n") + "\n\n" + hook_script())  # keep the existing hook
        action = "added to existing"
    else:
        hook.write_text("#!/bin/sh\n" + hook_script())
        action = "installed"
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return f"{action} {hook}"


def uninstall_hook(repo: str) -> str:
    hook = _hooks_dir(repo) / "post-commit"
    if not hook.exists() or HOOK_MARKER not in hook.read_text():
        return "no PAM hook found"
    kept = [blk for blk in hook.read_text().split("\n\n") if HOOK_MARKER not in blk]
    rest = "\n\n".join(kept).strip()
    if rest in ("", "#!/bin/sh"):
        hook.unlink()
        return f"removed {hook}"
    hook.write_text(rest + "\n")
    return f"removed PAM lines from {hook}"


if __name__ == "__main__":  # debugging: python -m pam.sources.git <repo>
    print(describe_commit(sys.argv[1] if len(sys.argv) > 1 else os.getcwd())["text"])
