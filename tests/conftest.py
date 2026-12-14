"""Integration tests use a separate `pam_test` database so your real memory is untouched.

They need Postgres (with pgvector) and Ollama running, like the app itself.
"""

import os
import pathlib

import psycopg
import pytest

TEST_DB = os.getenv("PAM_TEST_DATABASE_URL", "postgresql://localhost:5432/pam_test")
os.environ["PAM_DATABASE_URL"] = TEST_DB  # must happen before pam.config is imported
os.environ["PAM_API_TOKEN"] = "test-token"  # never touch the real token file
os.environ["PAM_ALLOWED_HOSTS"] = "127.0.0.1,localhost,testserver"  # TestClient's host

SCHEMAS = sorted((pathlib.Path(__file__).parent.parent / "db").glob("*.sql"))


@pytest.fixture(scope="session")
def db_conn():
    admin_url = TEST_DB.rsplit("/", 1)[0] + "/postgres"
    name = TEST_DB.rsplit("/", 1)[1]
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        for schema in SCHEMAS:
            c.execute(schema.read_text())

    from pam import db

    conn = db.connect()
    yield conn
    conn.close()


@pytest.fixture
def clean_db(db_conn):
    db_conn.execute("TRUNCATE events, suggestions, tuning RESTART IDENTITY")
    return db_conn
