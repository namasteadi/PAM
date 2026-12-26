# Changelog

Notable changes to PAM. Versions follow the `version` in `pyproject.toml`; a GitHub release publishes to PyPI.

## 0.3.2 (2026-12-29)

### Added
- `pam recall --json` prints a JSON array of memory results for scripts.
- `pam forget --url`, `--site` or `--id` deletes saved pages, commits or files after listing them and asking (`--yes` skips the question). `--site` covers subdomains, not look-alikes such as `notexample.com`. Session summaries, daily notes and facts already written from them are not changed. `pam recall -v` now shows each item's id (#23).
- `pam setup` checks that Google Chrome is installed. If not, it says PAM still remembers git commits and folders, and links the download for web pages (#9).
- `pam doctor` checks free disk space for models and whether the chat model fits your Mac's memory. ([#31](https://github.com/namasteadi/PAM/pull/31))
- `GET /recall` on the local API also returns session summaries, takes a `source` filter, and includes each result's `source`. Session summaries have a negative `id` and a null `url`. ([#28](https://github.com/namasteadi/PAM/pull/28))

### Fixed
- The macOS digest pop-up points to `pam suggestions` when Slack is not configured.
- Commit links support SSH URLs, Codeberg and Bitbucket remotes, and strip trailing slashes (#19).
- `pam service` actions print one status message instead of duplicate lines or a stray `None`.
- When a watched file changes again within 30 minutes, PAM now saves the latest version once the wait is over, instead of keeping the old one until the next edit. Saving a file without changes no longer adds a copy. ([#50](https://github.com/namasteadi/PAM/pull/50))
- `Co-Authored-By` and similar lines are left out of saved commits whatever their capitalization. ([#49](https://github.com/namasteadi/PAM/pull/49))
- Secrets with a prefix in their name (`DB_PASSWORD=...`, `AWS_SECRET_ACCESS_KEY=...`, `dbPassword: ...`) and passwords inside links such as `postgres://user:password@host` are now redacted before anything is stored. Items saved earlier are not changed.
- The Chrome extension (0.2.1) no longer captures sign-in, password-reset and account-settings pages on allowed sites, such as `github.com/login` and `github.com/settings/tokens`.

## 0.3.1 (2026-12-21)

### Changed
- README roadmap brought up to date: v0.1, v0.2 (web search) and v0.3 (web alerts) are listed as shipped, with the proactive assistant and Linux/Windows as next. This is the project description on PyPI. The installer, `pam doctor` and CONTRIBUTING no longer call the current version "v0.1".
- README links are now full GitHub links, so they work on the PyPI page too (they were 404s there).

## 0.3.0 (2026-12-21)

### Added
- **Web alerts** (`PAM_WEB_ALERTS=1`, off by default): when you commit or edit a watched file, PAM also checks whether the same thing already exists on the web, and pops up "Similar on the web", on its own or alongside "you did this before". It uses generic queries written by the local model and filtered for private details, at most 6 an hour. `pam suggestions --web` shows every check. `pam setup` asks whether to turn it on. ([#13](https://github.com/namasteadi/PAM/pull/13))
- Web results drop tracking parameters (`utm_*`, `srsltid`, ...).
- With Jev on, every Jev call logs its score in `llm_usage.score` (migration 006), so a gate-mode trial can be reviewed. No page text is logged. ([#14](https://github.com/namasteadi/PAM/pull/14))

## 0.2.0 (2026-12-21)

### Added
- **Web search through your own SearXNG** (off until `PAM_SEARXNG_URL` is set): `pam web`, `pam recall --web`, a `search_web` tool for the chat agent (`pam ask --no-web` to skip it), a `web` command in Slack, and `GET /web` on the local API. Only search words leave your Mac, and web results are never saved to memory. ([#10](https://github.com/namasteadi/PAM/pull/10))
- `pam setup` offers web search: it uses a SearXNG already running on port 8888 or 8080, or, if you say yes, starts one in Docker bound to localhost. `pam doctor` checks it with a real query. ([#11](https://github.com/namasteadi/PAM/pull/11))

## 0.1.0 (2026-12-21)

First public release: capture from Chrome, git, folders and terminal history; semantic recall; chat with your memory; "you've done this before" alerts that tune themselves; daily notes and facts; Slack bot.
