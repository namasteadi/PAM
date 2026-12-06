"""Database access: plain SQL with psycopg 3."""

import psycopg
from pgvector.psycopg import register_vector

from pam import config


def connect() -> psycopg.Connection:
    """Open a connection that understands the pgvector `vector` type."""
    conn = psycopg.connect(config.DATABASE_URL, autocommit=True)
    register_vector(conn)
    return conn
