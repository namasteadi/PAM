"""Database schema migrations: apply each pam/migrations/NNN_*.sql file once, in order.

Applied files are recorded in `schema_migrations`. Every migration is written to be
safe to re-run (IF NOT EXISTS etc.), so a database created before this table existed
is adopted by simply running them all once.
"""

import logging
from importlib import resources

import psycopg

from pam import config

log = logging.getLogger("pam.migrate")

TABLE = """CREATE TABLE IF NOT EXISTS schema_migrations (
    name        text PRIMARY KEY,
    applied_at  timestamptz NOT NULL DEFAULT now()
)"""


def available() -> list[tuple[str, str]]:
    """(name, sql) for every migration shipped with this version, in order."""
    files = resources.files("pam.migrations")
    return sorted((f.name, f.read_text()) for f in files.iterdir() if f.name.endswith(".sql"))


def pending(conn: psycopg.Connection) -> list[str]:
    """Migrations not applied yet. Read-only: `pam doctor` calls it on your live database."""
    exists = conn.execute("SELECT to_regclass('schema_migrations')").fetchone()[0]
    done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")} if exists else set()
    return [name for name, _ in available() if name not in done]


def migrate(url: str | None = None) -> list[str]:
    """Apply what's missing. Returns the names applied (empty if up to date)."""
    applied = []
    with psycopg.connect(url or config.DATABASE_URL, autocommit=True) as conn:
        conn.execute(TABLE)
        todo = set(pending(conn))
        for name, sql in available():
            if name not in todo:
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (name,))
            log.info("applied migration %s", name)
            applied.append(name)
    return applied


def create_database(url: str | None = None) -> bool:
    """Create the database named in the URL if it doesn't exist. Returns True if created."""
    url = url or config.DATABASE_URL
    base, name = url.rsplit("/", 1)
    name = name.split("?", 1)[0]
    with psycopg.connect(base + "/postgres", autocommit=True) as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            return False
        admin.execute(f'CREATE DATABASE "{name}"')
        return True
