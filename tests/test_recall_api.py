import numpy as np
from fastapi.testclient import TestClient

from pam import config, embed, events, server


def test_recall_events_and_sessions(clean_db, monkeypatch):
    vector = np.ones(config.EMBED_DIM, dtype=np.float32)
    monkeypatch.setattr(embed, "embed_document", lambda title, text: vector)
    monkeypatch.setattr(embed, "embed_query", lambda query: vector)
    monkeypatch.setattr(server, "conn", lambda: clean_db)

    # Keep this test's changes rollback-only.
    with clean_db.transaction(force_rollback=True):
        clean_db.execute("DELETE FROM sessions")
        url = "https://example.org/commits/123"
        event = events.store_event(
            clean_db, "git", url, "Vector index", "Add a vector index to speed up memory searches."
        )
        assert event.status == "stored"
        sid = clean_db.execute(
            """INSERT INTO sessions (started_at, ended_at, event_ids, project, topics, summary, embedding)
               VALUES (now() - interval '10 minutes', now(), %s, 'PAM', ARRAY['index'],
                       'Added a vector index', %s) RETURNING id""",
            ([event.id], vector),
        ).fetchone()[0]
        clean_db.execute("UPDATE events SET session_id = %s WHERE id = %s", (sid, event.id))

        with TestClient(server.app, headers={"X-PAM-Token": "test-token"}) as client:
            def recall(**params):
                response = client.get("/recall", params={"q": "vector index", **params})
                assert response.status_code == 200
                return response.json()

            hits = recall()
            assert len(hits) == 2
            for hit in hits:
                assert {"id", "source", "title", "url", "created_at", "distance"} <= hit.keys()
            by_source = {hit["source"]: hit for hit in hits}
            assert by_source["git"]["id"] == event.id
            assert by_source["git"]["url"] == url
            assert by_source["session"]["id"] == -sid
            assert by_source["session"]["url"] is None
            assert recall(source="session") == [by_source["session"]]
            assert recall(source="git") == [by_source["git"]]
            assert len(recall(limit=1)) == 1
            assert client.get("/recall", params={"q": "index", "source": "unknown"}).status_code == 422

            # Simulate retention removing the raw event after summarisation.
            deleted = clean_db.execute(
                "DELETE FROM events WHERE id = %s RETURNING id", (event.id,)
            ).fetchone()
            assert deleted == (event.id,)
            assert recall() == [by_source["session"]]
