"""`pam setup`, `pam doctor` and migrations: the parts that run without Homebrew or a model."""

import os
import stat

from pam import doctor, migrate, setup_wizard
from tests.conftest import TEST_DB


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
    assert migrate.migrate(TEST_DB) == []


def test_pending_does_not_write(db_conn):
    """`pam doctor` must not change a database that predates schema_migrations."""
    db_conn.execute("DROP TABLE schema_migrations")
    db_conn.commit()
    assert len(migrate.pending(db_conn)) == len(migrate.available())
    db_conn.rollback()
    assert db_conn.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is None
    assert migrate.migrate(TEST_DB)  # adopts the old database: applies all, all idempotent
    assert migrate.pending(db_conn) == []


def test_doctor_exit_code(capsys):
    ok = doctor.Result("ok", "a", "fine")
    warn = doctor.Result("warn", "b", "hmm", "do x")
    assert doctor.report([ok, warn]) == 0
    assert doctor.report([ok, doctor.Result("fail", "c", "broken", "pam migrate")]) == 1
    out = capsys.readouterr().out
    assert "fix: pam migrate" in out and "1 problem(s)" in out


def test_service_status_prints_once(monkeypatch, tmp_path, capsys):
    from pam import service
    from pam.cli import main

    monkeypatch.setattr(service, "PLIST", tmp_path / "pam.plist")
    main(["service", "status"])
    assert capsys.readouterr().out.splitlines() == ["Not installed. Run: pam service install"]

    service.PLIST.touch()
    monkeypatch.setattr(service, "running", lambda: True)
    main(["service", "status"])
    assert capsys.readouterr().out.splitlines() == [
        f"Installed ({service.PLIST}); loaded. Logs: {service.LOG_FILE}"
    ]


def test_service_actions_print_once(monkeypatch, capsys, tmp_path):
    from pam import config, service
    from pam.cli import main

    # Exercise real service functions without creating a launch agent on the host.
    monkeypatch.setattr(service, "_require_macos", lambda: None)
    monkeypatch.setattr(service, "_launchctl", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "PLIST", tmp_path / "pam.plist")
    monkeypatch.setattr(service, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(service, "LOG_FILE", service.LOG_DIR / "server.log")
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))

    main(["service", "install"])
    assert service.PLIST.exists()
    assert capsys.readouterr().out.splitlines() == [
        f"Installed {service.LABEL}: PAM starts at login and restarts if it stops. Logs: {service.LOG_FILE}"
    ]
    main(["service", "restart"])
    assert capsys.readouterr().out.splitlines() == ["Restarted PAM."]
    main(["service", "uninstall"])
    assert not service.PLIST.exists()
    assert capsys.readouterr().out.splitlines() == [
        f"Removed {service.LABEL}. Your memory (the database) is untouched."
    ]


def test_doctor_disk_and_memory(monkeypatch):
    from collections import namedtuple

    from pam import config

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda _: usage(0, 0, 5 * 2**30))
    assert doctor.check_disk().status == "warn"
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda _: usage(0, 0, 50 * 2**30))
    assert doctor.check_disk().status == "ok"

    monkeypatch.setattr(setup_wizard, "ram_gb", lambda: 8.0)
    monkeypatch.setattr(config, "CHAT_MODEL", "qwen3.5:9b")
    r = doctor.check_memory()
    assert r.status == "warn" and r.fix == "use a smaller model: pam setup --model qwen3.5:4b"
    monkeypatch.setattr(config, "CHAT_MODEL", "qwen3.5:4b")
    assert doctor.check_memory().status == "ok"
    monkeypatch.setattr(config, "CHAT_MODEL", "my-custom:70b")
    r = doctor.check_memory()
    assert r.status == "ok" and "skipped" in r.detail


def test_find_chrome(tmp_path):
    apps = tmp_path / "Applications"
    apps.mkdir()
    assert setup_wizard.find_chrome([str(apps)]) is None
    (apps / setup_wizard.CHROME_APP).mkdir()
    assert setup_wizard.find_chrome([str(tmp_path / "missing"), str(apps)]) == str(apps / setup_wizard.CHROME_APP)


def test_chrome_notice_only_when_missing(tmp_path):
    assert any("Brave" in line and "Arc" in line for line in setup_wizard.chrome_notice([str(tmp_path)]))
    assert setup_wizard.CHROME_URL in "\n".join(setup_wizard.chrome_notice([str(tmp_path)]))
    (tmp_path / setup_wizard.CHROME_APP).mkdir()
    assert setup_wizard.chrome_notice([str(tmp_path)]) == []
