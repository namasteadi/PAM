import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  DEFAULTS,
  cleanUrl,
  normalizeHost,
  originsFor,
  siteDecision,
} from "../extension/settings.js";

describe("normalizeHost", () => {
  it("trims whitespace, lowercases, strips scheme, path, and www.", () => {
    assert.equal(normalizeHost("  https://WWW.GitHub.COM/user/repo  "), "github.com");
    assert.equal(normalizeHost("http://docs.python.org/3/library/"), "docs.python.org");
    assert.equal(normalizeHost("www.stackoverflow.com"), "stackoverflow.com");
    assert.equal(normalizeHost("   "), "");
  });
});

describe("cleanUrl", () => {
  it("drops the #fragment while preserving path and query parameters", () => {
    assert.equal(
      cleanUrl("https://docs.python.org/3/library/stdtypes.html?highlight=str#text-sequence-type-str"),
      "https://docs.python.org/3/library/stdtypes.html?highlight=str",
    );
    assert.equal(
      cleanUrl("https://github.com/namasteadi/PAM#readme"),
      "https://github.com/namasteadi/PAM",
    );
  });

  it("leaves URLs without fragments unchanged", () => {
    assert.equal(
      cleanUrl("https://stackoverflow.com/questions/123?tab=votes"),
      "https://stackoverflow.com/questions/123?tab=votes",
    );
  });
});

describe("originsFor", () => {
  it("returns http and https origin patterns for the host and its subdomains", () => {
    assert.deepEqual(originsFor("https://www.GitHub.com/org/repo"), [
      "https://github.com/*",
      "https://*.github.com/*",
      "http://github.com/*",
      "http://*.github.com/*",
    ]);
  });

  it("returns an empty array for blank or whitespace-only input", () => {
    assert.deepEqual(originsFor(""), []);
    assert.deepEqual(originsFor("   "), []);
  });
});

describe("siteDecision", () => {
  const baseSettings = { ...DEFAULTS, paused: false };

  it("captures allowlisted domains, www. variants, and subdomains", () => {
    assert.deepEqual(siteDecision("https://github.com/namasteadi/PAM", baseSettings), {
      capture: true,
      reason: "allowlisted",
      host: "github.com",
    });
    assert.deepEqual(siteDecision("https://www.github.com/namasteadi/PAM", baseSettings), {
      capture: true,
      reason: "allowlisted",
      host: "github.com",
    });
    assert.deepEqual(siteDecision("https://gist.github.com/user/abc", baseSettings), {
      capture: true,
      reason: "allowlisted",
      host: "gist.github.com",
    });
    assert.deepEqual(siteDecision("https://a.b.docs.python.org/3/", baseSettings), {
      capture: true,
      reason: "allowlisted",
      host: "a.b.docs.python.org",
    });
  });

  it("rejects look-alike domains that merely end with an allowlisted string", () => {
    for (const url of [
      "https://notgithub.com/namasteadi/PAM",
      "https://evil-github.com/",
      "https://github.com.evil.example/",
    ]) {
      const res = siteDecision(url, baseSettings);
      assert.equal(res.capture, false, `expected ${url} to be rejected`);
      assert.equal(res.reason, "not on allowlist");
    }
  });

  it("rejects non-web protocols and malformed URLs", () => {
    for (const url of [
      "chrome://extensions/",
      "chrome-extension://abcdef/popup.html",
      "file:///Users/alice/notes.md",
      "about:blank",
      "javascript:alert(1)",
      "not a url at all",
    ]) {
      assert.deepEqual(siteDecision(url, baseSettings), {
        capture: false,
        reason: "not a web page",
      });
    }
  });

  it("stops capturing allowlisted sites when paused", () => {
    const pausedSettings = { ...baseSettings, paused: true };
    assert.deepEqual(siteDecision("https://github.com/namasteadi/PAM", pausedSettings), {
      capture: false,
      reason: "paused",
      host: "github.com",
    });
  });

  it("never captures sensitive sites even when explicitly allowlisted", () => {
    const permissive = {
      paused: false,
      allowlist: [
        "mail.google.com",
        "outlook.live.com",
        "proton.me",
        "paypal.com",
        "chase.com",
        "1password.com",
        "mychart.example.org",
        "accounts.github.com",
        "login.example.com",
        "sso.company.com",
        "healthchecks.io",
        "databank.worldbank.org",
      ],
    };

    for (const url of [
      "https://mail.google.com/mail/u/0/",
      "https://outlook.live.com/mail/",
      "https://app.proton.me/",
      "https://www.paypal.com/myaccount/summary",
      "https://secure.chase.com/web/auth/dashboard",
      "https://my.1password.com/home",
      "https://mychart.example.org/visits",
      "https://accounts.github.com/profile",
      "https://login.example.com/",
      "https://sso.company.com/app",
      // Substring patterns (/health/, /bank/) currently also block these harmless hosts.
      "https://healthchecks.io/docs/",
      "https://databank.worldbank.org/home.aspx",
    ]) {
      const res = siteDecision(url, permissive);
      assert.equal(res.capture, false, `expected ${url} to stay blocked`);
      assert.equal(res.reason, "sensitive site, never captured");
    }
  });

  it("blocks sign-in, OAuth, and settings paths on allowlisted sites while keeping normal pages", () => {
    for (const url of [
      "https://github.com/login",
      "https://github.com/en-US/login",
      "https://github.com/users/sign_in",
      "https://github.com/oauth2/authorize?client_id=1",
      "https://github.com/settings/tokens",
      "https://github.com/namasteadi/PAM/settings/secrets",
      "https://github.com//settings/profile",
    ]) {
      const res = siteDecision(url, baseSettings);
      assert.equal(res.capture, false, `expected ${url} to be blocked`);
      assert.equal(res.reason, "sign-in or settings page, never captured");
    }

    // Repositories or articles merely named "login" are still captured.
    assert.deepEqual(siteDecision("https://github.com/someorg/login", baseSettings), {
      capture: true,
      reason: "allowlisted",
      host: "github.com",
    });
    assert.deepEqual(
      siteDecision("https://developer.mozilla.org/en-US/docs/Web/Security/Login", baseSettings),
      {
        capture: true,
        reason: "allowlisted",
        host: "developer.mozilla.org",
      },
    );
  });
});
