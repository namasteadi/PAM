"""Integration tests use a separate `pam_test` database so your real memory is untouched.

Legacy integration tests need Postgres (with pgvector) and local Ollama.
New model-dependent tests can request the local fake_model fixture instead.
"""

import os

import psycopg
import pytest

TEST_DB = os.getenv("PAM_TEST_DATABASE_URL", "postgresql://localhost:5432/pam_test")
os.environ["PAM_DATABASE_URL"] = TEST_DB  # must happen before pam.config is imported
os.environ["PAM_API_TOKEN"] = "test-token"  # never touch the real token file
os.environ["PAM_ALLOWED_HOSTS"] = "127.0.0.1,localhost,testserver"  # TestClient's host
# Keep optional external integrations off regardless of ./.env or ~/.config/pam/pam.env;
# python-dotenv never overwrites an existing env var, even when set to "".
os.environ["PAM_SLACK_BOT_TOKEN"] = ""
os.environ["PAM_SLACK_BOT_TOKEN_FILE"] = ""
os.environ["PAM_SLACK_APP_TOKEN"] = ""
os.environ["PAM_SLACK_APP_TOKEN_FILE"] = ""
os.environ["PAM_SLACK_ALLOWED_USERS"] = ""
os.environ["PAM_SLACK_NOTIFY_USER"] = ""
os.environ["PAM_JEV"] = "off"
os.environ["PAM_TYPESAFE_API_KEY"] = ""
os.environ["PAM_TYPESAFE_API_KEY_FILE"] = ""
os.environ["PAM_SEARXNG_URL"] = ""
os.environ["PAM_WEB_ALERTS"] = "0"

# Existing real-model and semantic embedding tests deliberately use local Ollama;
# a contributor's application settings must never send test text or credentials
# to a hosted OpenAI-compatible service (or a remote Ollama host).
os.environ["PAM_LLM_BACKEND"] = "ollama"
os.environ["PAM_LLM_BASE_URL"] = "http://127.0.0.1:1234/v1"
os.environ["PAM_LLM_API_KEY"] = "test-key"
os.environ["OLLAMA_HOST"] = "http://127.0.0.1:11434"
# HTTP clients must not send local test requests through an environment proxy.
for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
    os.environ[name] = os.environ[name.lower()] = ""
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"


@pytest.fixture
def fake_model(monkeypatch):
    """Exercise the real OpenAI client against an isolated stand-in on a free port."""
    from pam import config
    from tests.fake_model import FakeModel

    with FakeModel() as server:
        for attr, value in {
            "LLM_BACKEND": "openai",
            "LLM_BASE_URL": server.url,
            "LLM_API_KEY": "test-key",
        }.items():
            monkeypatch.setattr(config, attr, value)
            monkeypatch.setenv(f"PAM_{attr}", value)
        yield server



@pytest.fixture(scope="session")
def db_conn():
    admin_url = TEST_DB.rsplit("/", 1)[0] + "/postgres"
    name = TEST_DB.rsplit("/", 1)[1]
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.execute(f'CREATE DATABASE "{name}"')
    from pam import migrate

    migrate.migrate(TEST_DB)

    from pam import db

    conn = db.connect()
    yield conn
    conn.close()


@pytest.fixture
def clean_db(db_conn):
    db_conn.execute("TRUNCATE events, suggestions, web_suggestions, tuning, sessions, daily_notes, facts RESTART IDENTITY")
    return db_conn
