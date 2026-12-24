from datetime import datetime, timezone

import pytest

from pam import notify


@pytest.mark.parametrize(
    ("channels", "slack_ready", "expected_suffix"),
    [
        (["macos"], True, "See pam suggestions."),
        (["macos", "slack"], False, "See pam suggestions."),
        (["macos", "slack"], True, "See Slack."),
    ],
)
def test_digest_points_to_configured_channel(monkeypatch, channels, slack_ready, expected_suffix):
    client = object() if slack_ready else None
    lookups = []
    popups = []
    posts = []

    def slack_client():
        lookups.append(True)
        return client

    def post(target, **kwargs):
        posts.append(target)
        return "channel", "timestamp"

    monkeypatch.setattr(notify.config, "NOTIFY_CHANNELS", channels)
    monkeypatch.setattr(notify, "_slack_client", slack_client)
    monkeypatch.setattr(notify, "macos", lambda title, message: popups.append((title, message)))
    monkeypatch.setattr(notify, "_post", post)

    result = notify.digest([{
        "suggestion_id": 1, "title": "Past work", "url": None,
        "created_at": datetime.now(timezone.utc), "reason": "Related", "now_title": "Current work",
    }])

    assert popups == [("PAM digest", f"1 past item related to what you worked on this hour. {expected_suffix}")]
    assert len(lookups) == ("slack" in channels)
    if "slack" in channels and slack_ready:
        assert posts == [client]
        assert result == ("channel", "timestamp")
    else:
        assert not posts
        assert result is None
