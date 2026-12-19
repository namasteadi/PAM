# Chrome Web Store submission

Everything needed to publish **PAM capture** on the Chrome Web Store, in the order the [developer dashboard](https://chrome.google.com/webstore/devconsole) asks for it. Copy each block into the matching field.

| What | Where |
|---|---|
| Upload zip | `uv run python scripts/build_extension_zip.py` → `dist/pam-chrome-extension-<version>.zip` |
| Store icon (128×128) | [`extension/icons/icon128.png`](../../extension/icons/icon128.png) |
| Screenshots (1280×800) | [`assets/screenshot-*.png`](assets/) (5) |
| Small promo tile (440×280) | [`assets/promo-small-440x280.png`](assets/promo-small-440x280.png) |
| Privacy policy | [`privacy-policy.md`](privacy-policy.md), hosted at https://gist.github.com/namasteadi/4ca12c954a3c5a5884e9d3404233db2c until the repo is public |

## Before you submit

- [ ] Developer account registered and the one-time $5 fee paid ([register](https://chrome.google.com/webstore/devconsole/register)); contact email verified under **Account**.
- [x] The privacy policy is at a URL anyone can open: https://gist.github.com/namasteadi/4ca12c954a3c5a5884e9d3404233db2c (the repo stays private until launch). Keep the gist in step with `privacy-policy.md` if either changes.
- [ ] Load `dist/pam-chrome-extension-<version>.zip` unpacked once on your Mac with a running `pam serve`, and check: Grant access works, an allowlisted page gets the green ✓, a site not on the list is ignored.
- [ ] Bump `version` in `extension/manifest.json` for every new upload (the store refuses a version it has seen).

## Store listing tab

**Name** (from the manifest): `PAM capture`

**Summary** (from the manifest description, 132 characters max):

> Sends the main text of pages on sites you allow to your local PAM server. Nothing leaves your machine.

**Category:** Productivity › Tools (Developer Tools also fits)

**Language:** English

**Description:**

```text
PAM capture is the browser half of PAM (Personal Assistant Memory), a free, open-source memory that runs entirely on your own computer.

On the sites you choose, PAM capture saves the main text of each page you read to the PAM server on your machine. Later you can search everything you've read in plain words ("that article about vector indexes in Postgres"), and PAM can remind you when you start on something you've looked into before.

PRIVATE BY DESIGN
• Pages go only to the PAM server on your own computer (127.0.0.1). No accounts, no cloud, no analytics, no ads.
• Capture is off everywhere except the sites on your allowlist, and Chrome asks you before PAM can read each new site.
• Mail, banking, payments, health, password-manager and sign-in pages are never read, even if you add them. Incognito windows are never read.
• Only the readable text is saved (using Mozilla's Readability), never form fields, passwords, keystrokes or screenshots.

EASY TO CONTROL
• Allow or remove the site you're on with one click.
• Pause all capture from the toolbar; the badge shows II while paused.
• A green ✓ on the icon tells you a page was saved.

REQUIRES THE PAM APP
This extension does nothing on its own. It needs PAM running on your computer (a Mac with Apple Silicon; the PAM installer sets up PostgreSQL and Ollama for the local models). Install PAM, run `pam token`, and paste the token into the extension's settings to pair them.

PAM is open source under the Apache 2.0 license: https://github.com/namasteadi/PAM
```

**Homepage URL:** `https://github.com/namasteadi/PAM`

**Support URL:** `https://github.com/namasteadi/PAM/issues`

**Graphics:** store icon, the five screenshots in order (`1-saved` first), and the small promo tile. A marquee tile (1400×560) and a video are optional; skip them for now.

**Mature content:** off.

## Privacy practices tab

**Single purpose:**

```text
Save the readable text of web pages on sites the user has allowed to the user's own PAM server running on their computer, so they can search what they have read.
```

**Permission justifications:**

| Permission | Justification to paste |
|---|---|
| `storage` | Stores the user's allowlist of sites, whether capture is paused, the local server address and the pairing token for the user's own PAM server, in local extension storage. |
| `scripting` | Registers the page-reading script only for the sites the user has allowlisted and granted access to, so it never runs on any other site. |
| `activeTab` | When the user opens the popup, reads the current tab's address to show whether this site is being captured and to offer "Allow this site". |
| Host permission `http://127.0.0.1/*`, `http://localhost/*` | Sends page text to, and checks the health of, the PAM server that runs on the user's own computer. No other server is contacted. |
| Optional host permissions `https://*/*`, `http://*/*` | Requested one site at a time, only when the user clicks "Allow this site" or adds a site to their allowlist, so the extension can read pages on that site. Access to a site is given back when the user removes it. |

**Are you using remote code?** No. All JavaScript, including Mozilla's Readability library, is in the package.

**Data usage**, what the extension collects (tick these):

- [x] **Website content** (page text and title)
- [x] **Web history** (the URLs of pages captured on allowlisted sites)
- Leave everything else unticked: no personally identifiable information, health, financial, authentication, personal communications, location or user activity (no keystrokes, clicks or mouse tracking).

The data goes only to the user's own computer, but ticking these is the safe reading of Google's form, because the extension does read them.

**Certifications** (tick all three):

- [x] I do not sell or transfer user data to third parties, outside of the approved use cases.
- [x] I do not use or transfer user data for purposes that are unrelated to my item's single purpose.
- [x] I do not use or transfer user data to determine creditworthiness or for lending purposes.

**Privacy policy URL:** `https://gist.github.com/namasteadi/4ca12c954a3c5a5884e9d3404233db2c`

## Test instructions tab (for reviewers)

```text
PAM capture needs the PAM app running on the same computer; without it the popup shows "server not running" and nothing is captured or sent anywhere.

To test end to end (a Mac with Apple Silicon):
1. Install PAM from https://github.com/namasteadi/PAM (README, "Install"), then run: pam serve
2. Run: pam token, and paste the token into the extension popup under Settings → Token, then Save. The popup shows "server running, paired".
3. Click "Grant access" to allow the starter sites (github.com, stackoverflow.com, developer.mozilla.org, docs.python.org, en.wikipedia.org, news.ycombinator.com).
4. Open https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API and wait about 3 seconds: the icon shows a green ✓ and the popup says "saved to memory".
5. Open a site not on the list: nothing is captured, and the popup offers "Allow this site".

No account or login is needed.
```

## Distribution tab

- **Visibility:** Public. (Pick **Unlisted** if you want the store link live before the January 12 launch without it showing up in search, then switch to Public on launch day.)
- **Regions:** all regions.
- **Pricing:** free.

## Submitting

When every tab is green, click **Submit for review**. Tick **Defer publishing** if you want to approve and then publish by hand on launch day: once approved you have 30 days to press **Publish**. Reviews usually take a few days; an extension that asks for access to all sites up front gets a slower, in-depth review, which is why this version asks for sites one at a time.

## Making the screenshots again

The screenshots show the real popup. To redo them after a UI change, take new ones on your Mac (1280×800, or 640×400), or ask Claude to regenerate them the same way: render `popup.html` in headless Chrome against a stub server, and place it over a browser frame with the caption.
