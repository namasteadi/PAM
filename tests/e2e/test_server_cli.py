"""Exercise the real server, database, CLI and Git hook with a loopback model."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
import pytest

pytestmark = pytest.mark.e2e
TOKEN = secrets.token_urlsafe(24)


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for(check, description, server=None, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server is not None and server.poll() is not None:
            pytest.fail(f"server exited ({server.returncode}) waiting for {description}")
        if result := check():
            return result
        time.sleep(0.1)
    pytest.fail(f"timed out waiting for {description}")


@pytest.fixture
def isolated_env(tmp_path, fake_model):
    # Never inherit a contributor's real PAM settings, even when set in .env.
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    test_url = os.environ.get("PAM_TEST_DATABASE_URL", "postgresql://localhost:5432/pam_test")
    parts = urlsplit(test_url)
    assert parts.scheme in ("postgresql", "postgres") and not parts.query, (
        "PAM_TEST_DATABASE_URL must be a PostgreSQL URI without query parameters for e2e"
    )
    # Use a new unpredictable database name on the test cluster, not pam_test or pam.
    name = f"pam_e2e_{uuid4().hex}"
    database_url = urlunsplit(parts._replace(path=f"/{name}"))
    admin_url = urlunsplit(parts._replace(path="/postgres"))
    port = _free_port()
    while port == 8765:  # never start a test server on the application default
        port = _free_port()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PAM_", "GIT_", "PG"))}
    env.update({
        "HOME": str(home),
        "PYTHON_DOTENV_DISABLED": "1",
        "PAM_DATABASE_URL": database_url,
        "PAM_CONFIG_DIR": str(config_dir),
        "PAM_API_TOKEN_FILE": str(config_dir / "api-token"),
        "PAM_API_TOKEN": TOKEN,
        "PAM_HOST": "127.0.0.1",
        "PAM_PORT": str(port),
        "PAM_ALLOWED_HOSTS": "127.0.0.1,localhost",
        "PAM_LLM_BACKEND": "openai",
        "PAM_LLM_BASE_URL": fake_model.url,
        "PAM_LLM_API_KEY": "test-key",
        "PAM_NOTIFY_CHANNELS": "",
        "PAM_SLACK_BOT_TOKEN": "", "PAM_SLACK_APP_TOKEN": "",
        "PAM_JEV": "off", "PAM_SEARXNG_URL": "", "PAM_WEB_ALERTS": "0",
        "PAM_WATCH_DIRS": "", "PAM_TERMINAL_HISTORY": "0",
        "PAM_USAGE_LOG": "0", "PAM_JAX": "0",
        "PAM_DIGEST_EVERY_MIN": "1440", "PAM_SESSION_MINUTES": "1440",
        # Keep scheduled daily/fact jobs away from the queued chat response.
        "TZ": "UTC", "PAM_DAILY_NOTE_HOUR": str((datetime.now(timezone.utc).hour + 12) % 24),
        # The hook invokes uv from a temporary Git repo. Use the already synced
        # test environment without downloading anything or reinstalling PAM.
        "UV_PROJECT_ENVIRONMENT": sys.prefix, "UV_NO_SYNC": "1", "UV_OFFLINE": "1",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
    })
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[key] = env[key.lower()] = ""
    env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"

    # The CLI is responsible for creating and migrating the DB. Drop only the
    # test-generated name, even if the CLI failed partway through migration.
    with psycopg.connect(admin_url, autocommit=True) as admin:
        assert not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    try:
        assert "created the database" in _pam(env, "migrate", "--create")
        yield env
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def _run(env, *args, cwd=None):
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, f"{args[0]} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def _pam(env, *args):
    # This is the same CLI entry point used by the installed background service.
    return _run(env, sys.executable, "-m", "pam", *args)


@contextmanager
def _serve(env, log_path):
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-m", "pam", "serve", "--no-slack"],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{env['PAM_PORT']}",
                              headers={"X-PAM-Token": TOKEN}, timeout=2, trust_env=False) as client:
                def paired():
                    try:
                        response = client.get("/health")
                        return response.is_success and response.json().get("paired") is True
                    except httpx.TransportError:
                        return False

                _wait_for(paired, "paired health endpoint", proc)
                yield client, proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            log.flush()
            print(f"\n--- pam server log ({log_path.name}) ---\n{log_path.read_text()}")


def _post(client, title, url, text, when):
    response = client.post("/events", json={"source": "browser", "title": title,
                           "url": url, "text": text, "created_at": when.isoformat()})
    response.raise_for_status()
    item = response.json()
    assert item["status"] == "stored", item
    return item["id"]


def _find_git(env, git_repo, proc):
    sha = _run(env, "git", "rev-parse", "HEAD", cwd=git_repo).strip()
    url = f"git://{git_repo.resolve()}@{sha}"

    def captured():
        with psycopg.connect(env["PAM_DATABASE_URL"]) as conn:
            return conn.execute("SELECT title FROM events WHERE source = 'git' AND url = %s", (url,)).fetchone()

    title, = _wait_for(captured, "post-commit hook capture", proc)
    assert "calibration marker" in title
    return url


def test_real_server_command_line_and_restart(isolated_env, fake_model, tmp_path):
    env = isolated_env
    now = datetime.now(timezone.utc)
    paragraph = "orchard calibration aperture alignment optics " * 10
    old_url, new_url = "https://old.example.test/optics", "https://new.example.test/optics"
    # Construct a fake credential known to match the redactor, never a real secret.
    fake_key = "dummy-secret-" + "1234567890"
    with _serve(env, tmp_path / "server-first.log") as (client, proc):
        old = _post(client, "Old optics calibration", old_url, paragraph, now - timedelta(days=3))
        new = _post(client, "New optics calibration", new_url, paragraph, now)

        def found_suggestion():
            output = _pam(env, "suggestions")
            return output if "NOTIFY" in output and "Old optics calibration" in output else None

        suggestion = _wait_for(found_suggestion, "matching suggestion", proc)
        assert "New optics calibration" in suggestion
        with psycopg.connect(env["PAM_DATABASE_URL"]) as conn:
            sid, past, decision = conn.execute(
                "SELECT id, past_event_id, decision FROM suggestions WHERE event_id = %s", (new,)
            ).fetchone()
        assert (past, decision) == (old, "notify")
        hits = json.loads(_pam(env, "recall", "--json", "--source", "browser", "orchard optics calibration"))
        assert {hit["url"] for hit in hits} >= {old_url, new_url}

        # Verify the chat round trips an actual search result to the model.
        fake_model.queue_tool_call("search_memory", {"query": "orchard optics calibration", "source": "browser"})
        fake_model.queue_chat("The optics calibration appears in your saved pages.")
        answer = _pam(env, "ask", "--no-web", "Where is my optics calibration?")
        assert "The optics calibration appears in your saved pages." in answer
        assert "search_memory" in answer
        tool_messages = [message for path, body in fake_model.requests if path.endswith("/chat/completions")
                         for message in body["messages"] if message["role"] == "tool"]
        assert any(old_url in m["content"] and new_url in m["content"] for m in tool_messages)
        assert "Thanks, saved." in _pam(env, "feedback", str(sid), "up")

        secret_event = _post(client, "Synthetic configuration", "https://example.test/config",
                             ("synthetic configuration value " * 12) + f" api_key={fake_key}", now)
        with psycopg.connect(env["PAM_DATABASE_URL"]) as conn:
            saved_text, = conn.execute("SELECT text FROM events WHERE id = %s", (secret_event,)).fetchone()
            assert fake_key not in saved_text
            assert "api_key=[REDACTED]" in saved_text
            assert conn.execute("SELECT feedback FROM suggestions WHERE id = %s", (sid,)).fetchone() == (1,)
        assert not any(fake_key in json.dumps(body) for _, body in fake_model.requests)

        repo = tmp_path / "test-repository"
        repo.mkdir()
        _run(env, "git", "init", "--template=", cwd=repo)
        _run(env, "git", "config", "user.name", "PAM Test", cwd=repo)
        _run(env, "git", "config", "user.email", "pam-test@example.test", cwd=repo)
        assert "installed" in _pam(env, "git", "install-hook", str(repo))
        (repo / "notes.txt").write_text("Synthetic notes on optics calibration.\n")
        _run(env, "git", "add", "notes.txt", cwd=repo)
        _run(env, "git", "commit", "-m", "Add calibration marker", cwd=repo)
        git_url = _find_git(env, repo, proc)
        git_hits = json.loads(_pam(env, "recall", "--json", "--source", "git", "calibration marker"))
        assert any(hit["url"] == git_url for hit in git_hits)

    with _serve(env, tmp_path / "server-restarted.log") as (client, proc):
        hits = client.get("/recall", params={"q": "orchard optics calibration", "source": "browser"})
        hits.raise_for_status()
        assert {hit["id"] for hit in hits.json()} >= {old, new, secret_event}
        assert "👍" in _pam(env, "suggestions")
        with psycopg.connect(env["PAM_DATABASE_URL"]) as conn:
            assert conn.execute("SELECT feedback FROM suggestions WHERE id = %s", (sid,)).fetchone() == (1,)
            saved_text, = conn.execute("SELECT text FROM events WHERE id = %s", (secret_event,)).fetchone()
            assert fake_key not in saved_text and "api_key=[REDACTED]" in saved_text
        git_hits = json.loads(_pam(env, "recall", "--json", "--source", "git", "calibration marker"))
        assert any(hit["url"] == git_url for hit in git_hits)
