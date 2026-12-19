"""`pam setup`, `pam doctor` and migrations: the parts that run without Homebrew or a model."""

import os
import stat

from pam import doctor, migrate, setup_wizard


def test_model_follows_ram():
    assert setup_wizard.pick_model(8)[0] == "qwen3.5:4b"
    assert setup_wizard.pick_model(16)[0] == "qwen3.5:9b"
    assert setup_wizard.pick_model(36)[0] == "qwen3.5:9b"
    assert setup_wizard.pick_model(64)[0] == "qwen3.8:27b"


def test_settings_file_merges_and_is_private(tmp_path):
    path = str(tmp_path / "pam" / "pam.env")
    setup_wizard.write_env(path, {"PAM_CHAT_MODEL": "a", "PAM_WATCH_DIRS": "~/notes"})
    setup_wizard.write_env(path, {"PAM_CHAT_MODEL": "b"})
    assert setup_wizard.read_env(path) == {"PAM_CHAT_MODEL": "b", "PAM_WATCH_DIRS": "~/notes"}
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_migrations_apply_once(db_conn):
    # db_conn's fixture already migrated the test database
    assert migrate.pending(db_conn) == []
    assert [n for n, _ in migrate.available()][0] == "001_events.sql"
    assert migrate.migrate(db_conn.info.dsn) == []


def test_pending_does_not_write(db_conn):
    """`pam doctor` must not change a database that predates schema_migrations."""
    db_conn.execute("DROP TABLE schema_migrations")
    db_conn.commit()
    assert len(migrate.pending(db_conn)) == len(migrate.available())
    db_conn.rollback()
    assert db_conn.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is None
    assert migrate.migrate(db_conn.info.dsn)  # adopts the old database: applies all, all idempotent
    assert migrate.pending(db_conn) == []


def test_doctor_exit_code(capsys):
    ok = doctor.Result("ok", "a", "fine")
    warn = doctor.Result("warn", "b", "hmm", "do x")
    assert doctor.report([ok, warn]) == 0
    assert doctor.report([ok, doctor.Result("fail", "c", "broken", "pam migrate")]) == 1
    out = capsys.readouterr().out
    assert "fix: pam migrate" in out and "1 problem(s)" in out
