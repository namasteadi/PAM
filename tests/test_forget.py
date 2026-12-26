"""`pam forget`: choosing what to delete, and deleting only that."""

from pam import events


def test_site_matches_subdomains_but_not_lookalikes():
    on = events.host_matches
    assert on("https://example.com/page", "example.com")
    assert on("https://www.example.com/page", "example.com")
    assert on("https://a.b.example.com", "example.com")
    assert on("https://example.com:8080/x?y=1#z", "example.com")
    assert on("https://EXAMPLE.com/", "Example.COM")
    assert not on("https://notexample.com/", "example.com")
    assert not on("https://example.com.evil.org/", "example.com")
    assert not on("https://evil.org/?next=example.com", "example.com")
    assert not on("https://example.com@evil.org/", "example.com")
    assert not on("https://example.org/", "example.com")
    assert not on("https://example.com/", "www.example.com")  # a narrower site doesn't match its parent


def test_site_accepts_a_pasted_link_and_ignores_non_urls():
    assert events.site_host("https://Example.com/some/page") == "example.com"
    assert events.site_host("  example.com/  ") == "example.com"
    assert events.host_matches("https://docs.example.com/a", "https://example.com/other")
    assert not events.host_matches(None, "example.com")
    assert not events.host_matches("/Users/me/notes/example.com.md", "example.com")  # a file path
    assert not events.host_matches("https://[broken/", "example.com")
    assert not events.host_matches("https://example.com/", "")
