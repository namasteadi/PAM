"""Offline unit tests for small pure functions across notify, doctor, memory, git, post, and slack_bot."""

import io
import json
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from pam import config, doctor, memory, notify, slack_bot
from pam.sources import git as git_source
from pam.sources import post as post_source


# --- pam/notify.py -----------------------------------------------------------


def test_slack_link_handles_missing_title_escaping_and_non_http_urls():
    assert notify.slack_link(None, "https://example.com/a") == "<https://example.com/a|(untitled)>"
    assert notify.slack_link("", "http://example.com/a") == "<http://example.com/a|(untitled)>"
    assert (
        notify.slack_link("A | B > C", "https://example.com/x")
        == "<https://example.com/x|A ¦ B › C>"
    )
    assert notify.slack_link("Local file", "file:///tmp/notes.md") == "Local file"
    assert notify.slack_link("No URL", None) == "No URL"
    assert notify.slack_link("Bad | scheme >", "javascript:alert(1)") == "Bad ¦ scheme ›"


def test_feedback_buttons_structure_and_values():
    block = notify.feedback_buttons(42)
    assert block["type"] == "actions"
    assert block["block_id"] == "fb-42"
    elements = block["elements"]
    assert len(elements) == 2
    assert elements[0]["action_id"] == f"{notify.FEEDBACK_ACTION}_up"
    assert elements[0]["value"] == "42:1"
    assert elements[1]["action_id"] == f"{notify.FEEDBACK_ACTION}_down"
    assert elements[1]["value"] == "42:-1"


# --- pam/doctor.py -----------------------------------------------------------


def test_check_token_missing_private_group_readable_and_env(monkeypatch, tmp_path):
    token_file = tmp_path / "api_token"
    monkeypatch.delenv("PAM_API_TOKEN", raising=False)
    monkeypatch.setattr(config, "API_TOKEN_FILE", str(token_file))

    missing = doctor.check_token()
    assert missing.status == "warn"
    assert "not created" in missing.detail

    token_file.write_text("secret-token\n", encoding="utf-8")

    monkeypatch.setattr(doctor.os, "stat", lambda _: SimpleNamespace(st_mode=0o100644))
    world_readable = doctor.check_token()
    assert world_readable.status == "warn"
    assert "readable by others" in world_readable.detail
    assert "chmod 600" in world_readable.fix

    monkeypatch.setattr(doctor.os, "stat", lambda _: SimpleNamespace(st_mode=0o100600))
    private = doctor.check_token()
    assert private.status == "ok"
    assert private.detail == str(token_file)

    monkeypatch.setenv("PAM_API_TOKEN", "from-env")
    from_env = doctor.check_token()
    assert from_env.status == "ok"
    assert "PAM_API_TOKEN" in from_env.detail


def test_check_privacy_flags_each_remote_or_exposed_setting(monkeypatch):
    monkeypatch.setattr(config, "HOST", "127.0.0.1")
    monkeypatch.setattr(config, "JEV_MODE", "off")
    monkeypatch.setattr(config, "LLM_BACKEND", "ollama")
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(config, "SEARXNG_URL", "")
    monkeypatch.setattr(config, "WEB_ALERTS", False)

    all_local = doctor.check_privacy()
    assert len(all_local) == 1
    assert all_local[0].status == "ok"
    assert "stays on this machine" in all_local[0].detail

    monkeypatch.setattr(config, "HOST", "0.0.0.0")
    monkeypatch.setattr(config, "JEV_MODE", "both")
    monkeypatch.setattr(config, "JEV_URL", "https://jev.example")
    monkeypatch.setattr(config, "LLM_BACKEND", "openai")
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(config, "SEARXNG_URL", "https://search.example.com")
    monkeypatch.setattr(config, "WEB_ALERTS", True)

    results = doctor.check_privacy()
    warns = [r for r in results if r.status == "warn"]
    details = "\n".join(r.detail for r in warns)
    assert "PAM_HOST=0.0.0.0" in details
    assert "PAM_JEV=both" in details
    assert "https://api.example.com/v1" in details
    assert "https://search.example.com" in details
    assert any(r.status == "ok" and "web alerts on" in r.detail for r in results)

    monkeypatch.setattr(config, "HOST", "127.0.0.1")
    monkeypatch.setattr(config, "JEV_MODE", "off")
    monkeypatch.setattr(config, "LLM_BACKEND", "ollama")
    monkeypatch.setattr(config, "SEARXNG_URL", "http://127.0.0.1:8888")
    monkeypatch.setattr(config, "WEB_ALERTS", False)

    local_search = doctor.check_privacy()
    assert len(local_search) == 1
    assert local_search[0].status == "ok"
    assert "local SearXNG" in local_search[0].detail


def test_model_present_matches_exact_and_latest_tag():
    have = ["nomic-embed-text:latest", "qwen3.5:4b"]
    assert doctor._model_present("nomic-embed-text", have) is True
    assert doctor._model_present("nomic-embed-text:latest", have) is True
    assert doctor._model_present("qwen3.5:4b", have) is True
    assert doctor._model_present("qwen3.5", have) is False
    assert doctor._model_present("qwen3.5:9b", have) is False


# --- pam/memory.py -----------------------------------------------------------


def test_block_start_aligns_edges_and_converts_timezones(monkeypatch):
    monkeypatch.setattr(config, "SESSION_MINUTES", 10)

    exact = datetime(2026, 4, 15, 14, 20, 0, 0, tzinfo=timezone.utc)
    assert memory._block_start(exact) == datetime(2026, 4, 15, 14, 20, 0, tzinfo=timezone.utc)

    end_of_block = datetime(2026, 4, 15, 14, 29, 59, 999999, tzinfo=timezone.utc)
    assert memory._block_start(end_of_block) == datetime(2026, 4, 15, 14, 20, 0, tzinfo=timezone.utc)

    # +05:30 crosses an hour boundary when converted to UTC (19:57+05:30 == 14:27Z -> 14:20Z).
    ist = timezone(timedelta(hours=5, minutes=30))
    ts_ist = datetime(2026, 4, 15, 19, 57, 45, tzinfo=ist)
    assert memory._block_start(ts_ist) == datetime(2026, 4, 15, 14, 20, 0, tzinfo=timezone.utc)

    # -04:00 crosses midnight into next UTC day (23:55-04:00 == 03:55Z next day -> 03:50Z).
    edt = timezone(timedelta(hours=-4))
    ts_edt = datetime(2026, 4, 15, 23, 55, 12, tzinfo=edt)
    assert memory._block_start(ts_edt) == datetime(2026, 4, 16, 3, 50, 0, tzinfo=timezone.utc)


def test_daily_note_markdown_renders_sections_and_optional_open_threads():
    note = memory.DailyNote(
        sections=[
            memory.ProjectSection(project="PAM", bullets=["  Added unit tests  ", "Checked doctor warnings"]),
            memory.ProjectSection(project="Other", bullets=["Reviewed PRs"]),
        ],
        open_threads=["  Follow up on issue #37 "],
    )
    assert note.markdown() == (
        "## PAM\n"
        "- Added unit tests\n"
        "- Checked doctor warnings\n\n"
        "## Other\n"
        "- Reviewed PRs\n\n"
        "## Open threads\n"
        "- Follow up on issue #37"
    )

    no_threads = memory.DailyNote(
        sections=[memory.ProjectSection(project="PAM", bullets=["Shipped release"])],
        open_threads=[],
    )
    assert no_threads.markdown() == "## PAM\n- Shipped release"


# --- pam/sources/git.py ------------------------------------------------------


def test_describe_commit_trims_long_diff_excludes_lockfiles_and_drops_trailers(tmp_path):
    repo = tmp_path / "sample-repo"
    repo.mkdir()

    def run_git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)

    run_git("init")
    run_git("config", "user.name", "Test User")
    run_git("config", "user.email", "test@example.com")

    (repo / "app.py").write_text("\n".join(f"line_{i} = '{'x' * 60}'" for i in range(120)) + "\n", encoding="utf-8")
    (repo / "package-lock.json").write_text('{"secret_lock_marker": "LOCKFILE_SHOULD_BE_EXCLUDED"}\n', encoding="utf-8")
    (repo / "poetry.lock").write_text("LOCK_TWO = 'POETRY_LOCK_SHOULD_BE_EXCLUDED'\n", encoding="utf-8")
    run_git("add", ".")
    run_git(
        "commit",
        "-m",
        "Add feature module",
        "-m",
        "Kept explanation line.\n\nCo-authored-by: Helper <helper@example.com>\nSigned-off-by: Test <test@example.com>",
    )

    entry = git_source.describe_commit(str(repo))
    assert entry["source"] == "git"
    assert entry["title"] == "sample-repo: Add feature module"
    assert "Kept explanation line." in entry["text"]
    assert "Co-authored-by" not in entry["text"]
    assert "Signed-off-by" not in entry["text"]

    diff_section = entry["text"].split("\nDiff:\n", 1)[1]
    assert "LOCKFILE_SHOULD_BE_EXCLUDED" not in diff_section
    assert "POETRY_LOCK_SHOULD_BE_EXCLUDED" not in diff_section
    assert diff_section.endswith("\n… (diff trimmed)")
    assert len(diff_section.removesuffix("\n… (diff trimmed)")) == git_source.MAX_DIFF_CHARS


# --- pam/sources/post.py -----------------------------------------------------


def test_post_event_sends_token_url_and_json_payload(monkeypatch):
    monkeypatch.setattr(config, "HOST", "127.0.0.1")
    monkeypatch.setattr(config, "PORT", 9876)
    monkeypatch.setattr(config, "api_token", lambda: "tok-xyz-123")

    captured = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse(b'{"status": "stored", "id": 7}')

    monkeypatch.setattr(post_source.urllib.request, "urlopen", fake_urlopen)

    result = post_source.post_event({"source": "git", "title": "hello"}, timeout=12)
    assert result == {"status": "stored", "id": 7}
    assert captured["url"] == "http://127.0.0.1:9876/events"
    assert captured["method"] == "POST"
    assert captured["headers"]["x-pam-token"] == "tok-xyz-123"
    assert captured["headers"]["content-type"] == "application/json"
    assert captured["body"] == {"source": "git", "title": "hello"}
    assert captured["timeout"] == 12


# --- pam/slack_bot.py --------------------------------------------------------


def test_md_to_slack_converts_headings_and_keeps_other_lines():
    md = (
        "# Daily Note\n"
        "## Project Alpha\n"
        "- Fixed issue #37 in parser\n"
        "### Sub-section\n"
        "###### Deep heading\n"
        "Plain text without heading"
    )
    assert slack_bot._md_to_slack(md) == (
        "*Daily Note*\n"
        "*Project Alpha*\n"
        "- Fixed issue #37 in parser\n"
        "*Sub-section*\n"
        "*Deep heading*\n"
        "Plain text without heading"
    )
