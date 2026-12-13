"""The local server must not answer web pages: wrong host, no token, or another origin."""

from fastapi.testclient import TestClient

from pam import server


def test_api_calls_need_the_token():
    c = TestClient(server.app)
    assert c.get("/recall", params={"q": "x"}).status_code == 401
    assert c.post("/events", json={"text": "x" * 300}).status_code == 401
    bad = TestClient(server.app, headers={"X-PAM-Token": "wrong"})
    assert bad.get("/recall", params={"q": "x"}).status_code == 401


def test_unknown_host_names_are_refused():
    # A DNS-rebinding page reaches us with its own host name in the Host header.
    c = TestClient(server.app, base_url="http://evil.example", headers={"X-PAM-Token": "test-token"})
    assert c.get("/recall", params={"q": "x"}).status_code == 400


def test_only_the_extension_passes_the_cors_preflight():
    c = TestClient(server.app)
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,x-pam-token"}
    site = c.options("/events", headers={"Origin": "https://evil.example", **pre})
    assert "access-control-allow-origin" not in site.headers
    ext = "chrome-extension://" + "a" * 32
    ok = c.options("/events", headers={"Origin": ext, **pre})
    assert ok.headers.get("access-control-allow-origin") == ext


def test_token_file_is_created_private(tmp_path, monkeypatch):
    import os
    import stat

    from pam import config

    monkeypatch.delenv("PAM_API_TOKEN")
    monkeypatch.setattr(config, "API_TOKEN_FILE", str(tmp_path / "pam" / "api-token"))
    first = config.api_token()
    assert len(first) >= 40 and config.api_token() == first
    assert stat.S_IMODE(os.stat(config.API_TOKEN_FILE).st_mode) == 0o600
