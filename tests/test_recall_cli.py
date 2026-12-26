from contextlib import nullcontext
from datetime import datetime, timezone
import json

import numpy as np
import pytest

from pam import cli, config, db, embed, events


def test_recall_json(clean_db, monkeypatch, capsys):
    vector = np.ones(config.EMBED_DIM, dtype=np.float32)
    monkeypatch.setattr(embed, "embed_document", lambda title, text: vector)
    monkeypatch.setattr(embed, "embed_query", lambda query: vector)
    # Reuse the real test DB connection so the CLI can see rollback-only changes.
    monkeypatch.setattr(db, "connect", lambda: nullcontext(clean_db))

    with clean_db.transaction(force_rollback=True):
        clean_db.execute("DELETE FROM sessions")
        date = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        event = events.store_event(
            clean_db, "git", "https://example.org/commit/123", "Index résumé 🚀",
            "Add a vector index to speed up memory searches.", created_at=date,
        )
        assert event.status == "stored"
        clean_db.execute(
            """INSERT INTO sessions (started_at, ended_at, event_ids, project, topics, summary, embedding)
               VALUES (%s, %s, %s, 'PAM', ARRAY['index'], 'Added a vector index', %s)""",
            (date, date, [event.id], vector),
        )

        def recall(*flags):
            cli.main(["recall", "--json", *flags, "vector index"])
            return json.loads(capsys.readouterr().out)

        hits = recall()
        assert len(hits) == 2
        by_source = {hit["source"]: hit for hit in hits}
        assert set(by_source) == {"git", "session"}
        assert datetime.fromisoformat(by_source["git"]["date"]) == date
        assert by_source["git"] == {
            "title": "Index résumé 🚀", "url": "https://example.org/commit/123",
            "source": "git", "date": by_source["git"]["date"], "similarity": pytest.approx(1.0),
        }
        assert by_source["session"]["url"] is None
        assert set(by_source["session"]) == {"title", "url", "source", "date", "similarity"}
        assert by_source["session"]["similarity"] == pytest.approx(1.0)
        assert recall("--source", "git") == [by_source["git"]]
        assert recall("--source", "session") == [by_source["session"]]
        assert len(recall("-n", "1")) == 1
        assert recall("--source", "manual") == []

        cli.main(["recall", "--source", "git", "vector index"])
        assert "100% match" in capsys.readouterr().out


def test_recall_json_and_web_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["recall", "--json", "--web", "vector index"])
    assert exc.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_recall_verbose_shows_ids_to_forget(clean_db, monkeypatch, capsys):
    vector = np.ones(config.EMBED_DIM, dtype=np.float32)
    monkeypatch.setattr(embed, "embed_document", lambda title, text: vector)
    monkeypatch.setattr(embed, "embed_query", lambda query: vector)
    monkeypatch.setattr(db, "connect", lambda: nullcontext(clean_db))
    date = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    event = events.store_event(
        clean_db, "git", "https://example.org/commit/123", "Index commit",
        "Add a vector index to speed up memory searches.", created_at=date,
    )
    clean_db.execute(
        """INSERT INTO sessions (started_at, ended_at, event_ids, summary, embedding)
           VALUES (%s, %s, %s, 'Added a vector index', %s)""",
        (date, date, [event.id], vector),
    )

    cli.main(["recall", "vector index"])
    assert " · id " not in capsys.readouterr().out

    cli.main(["recall", "-v", "--source", "git", "vector index"])
    assert f"100% match · git · id {event.id}\n" in capsys.readouterr().out

    cli.main(["recall", "-v", "--source", "session", "vector index"])
    out = capsys.readouterr().out
    assert "Work session" in out and " · id " not in out
