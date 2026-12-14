from pam import filters

FAKE_KEY = "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 3
FAKE_AWS = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so secret scanners don't flag the test


def test_redacts_api_keys_and_tokens():
    text = (
        f"Set ANTHROPIC_API_KEY to {FAKE_KEY} and use ghp_{'x' * 36}.\n"
        f"Also {FAKE_AWS} and password: hunter2hunter2"
    )
    out = filters.redact_secrets(text)
    assert FAKE_KEY not in out
    assert "ghp_" not in out
    assert FAKE_AWS not in out
    assert "hunter2hunter2" not in out
    assert "password: [REDACTED]" in out
    assert out.count(filters.REDACTED) == 4


def test_leaves_normal_text_alone():
    text = "The token bucket algorithm limits request rates. Passwords should be hashed with argon2."
    assert filters.redact_secrets(text) == text


def test_short_text_is_flagged():
    assert filters.too_short("tiny")
    assert not filters.too_short("word " * 100)


def test_whitespace_is_normalized():
    assert filters.normalize_whitespace("a   b\n\n\n\nc  ") == "a b\n\nc"
