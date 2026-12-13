"""End-to-end through the HTTP API: store pages, then find them by meaning."""

from fastapi.testclient import TestClient

from tests.test_filters import FAKE_KEY

PAGES = [
    ("https://example.com/sourdough", "How to bake sourdough bread",
     "Feed your starter the night before. Mix flour, water and salt, then stretch and fold the dough "
     "every half hour. Shape the loaf, proof it overnight in the fridge and bake in a hot Dutch oven. " * 3),
    ("https://example.com/pgvector", "Vector search in Postgres with pgvector",
     "pgvector adds a vector column type to Postgres. Create an HNSW index with vector_cosine_ops and "
     "query nearest neighbours with the <=> cosine distance operator to find similar embeddings. " * 3),
    ("https://example.com/marathon", "Training plan for your first marathon",
     "Build weekly mileage slowly, add one long run each weekend, include easy recovery days and taper "
     "for three weeks before race day. Practice your race-day nutrition on long runs. " * 3),
]


def client(conn):
    from pam import server

    server._conn = conn
    return TestClient(server.app, headers={"X-PAM-Token": "test-token"})


def test_store_and_recall_by_meaning(clean_db):
    c = client(clean_db)
    for url, title, text in PAGES:
        r = c.post("/events", json={"source": "browser", "url": url, "title": title, "text": text})
        assert r.json()["status"] == "stored", r.json()

    rows = clean_db.execute("SELECT count(*) FROM events WHERE embedding IS NOT NULL").fetchone()
    assert rows[0] == 3

    # No shared keywords with the pgvector page's title: this tests meaning, not words.
    hits = c.get("/recall", params={"q": "finding similar items in a SQL database", "limit": 3}).json()
    assert hits[0]["url"] == "https://example.com/pgvector"

    hits = c.get("/recall", params={"q": "getting ready for a long running race", "limit": 3}).json()
    assert hits[0]["url"] == "https://example.com/marathon"


def test_secrets_are_redacted_before_storing(clean_db):
    c = client(clean_db)
    text = f"My deployment notes. The API key is {FAKE_KEY}. " + "Deploy steps follow here. " * 20
    r = c.post("/events", json={"url": "https://example.com/notes", "title": "notes", "text": text})
    assert r.json()["status"] == "stored"
    stored = clean_db.execute("SELECT text FROM events WHERE id = %s", (r.json()["id"],)).fetchone()[0]
    assert FAKE_KEY not in stored
    assert "[REDACTED]" in stored


def test_short_pages_and_repeat_visits_are_skipped(clean_db):
    c = client(clean_db)
    assert c.post("/events", json={"url": "https://x.test/a", "text": "too short"}).json()["status"] == "skipped"

    url, title, text = PAGES[0]
    first = c.post("/events", json={"url": url, "title": title, "text": text}).json()
    again = c.post("/events", json={"url": url, "title": title, "text": text}).json()
    assert first["status"] == "stored"
    assert again == {"status": "skipped", "id": first["id"], "reason": "same URL stored recently"}
