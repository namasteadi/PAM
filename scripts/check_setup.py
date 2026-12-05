"""Phase 0 smoke test: is everything installed and talking to each other?

Run with: uv run python scripts/check_setup.py
"""

import sys

import ollama
import psycopg
from pgvector.psycopg import register_vector

from pam import config


def check_python() -> None:
    v = sys.version_info
    assert v >= (3, 12), f"need Python 3.12+, got {v.major}.{v.minor}"
    print(f"ok  python {v.major}.{v.minor}.{v.micro}")


def check_ollama() -> list[float]:
    client = ollama.Client(host=config.OLLAMA_HOST)
    reply = client.chat(
        model=config.CHAT_MODEL,
        messages=[{"role": "user", "content": "Reply with exactly one word: hello"}],
        think=False,
    )
    text = reply.message.content.strip()
    assert text, "chat model returned empty text"
    print(f"ok  chat   {config.CHAT_MODEL}: {text[:60]!r}")

    emb = client.embed(model=config.EMBED_MODEL, input="testing PAM embeddings").embeddings[0]
    assert len(emb) == config.EMBED_DIM, f"expected {config.EMBED_DIM} dims, got {len(emb)}"
    print(f"ok  embed  {config.EMBED_MODEL}: {len(emb)} dims")
    return emb


def check_postgres(emb: list[float]) -> None:
    import numpy as np

    with psycopg.connect(config.DATABASE_URL) as conn:
        version = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        assert version, "pgvector extension missing: run db/001_events.sql"
        print(f"ok  postgres with pgvector {version[0]}")
        register_vector(conn)
        # Insert a throwaway row, search for it, then roll back so the table stays clean.
        with conn.transaction(force_rollback=True):
            conn.execute(
                "INSERT INTO events (source, url, title, text, embedding) VALUES (%s, %s, %s, %s, %s)",
                ("check", "pam://check", "setup check", "testing PAM embeddings", np.array(emb)),
            )
            row = conn.execute(
                "SELECT title, embedding <=> %s AS distance FROM events ORDER BY distance LIMIT 1",
                (np.array(emb),),
            ).fetchone()
            assert row and row[0] == "setup check", f"nearest-neighbour query returned {row}"
            print(f"ok  nearest neighbour: {row[0]!r} at cosine distance {row[1]:.4f}")


if __name__ == "__main__":
    check_python()
    emb = check_ollama()
    check_postgres(emb)
    print("\nAll Phase 0 checks passed.")
