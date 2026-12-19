# Privacy

PAM is built to keep your work memory on your own computer. This page says exactly what it collects, where it keeps it, and the only ways anything can leave your machine. PAM has **no telemetry**: it never reports usage, errors or anything else to the PAM authors.

## What PAM captures

Nothing is captured until you turn a source on.

| Source | What it reads | How you control it |
|---|---|---|
| Chrome extension | The main text, title and URL of pages on sites in your **allowlist**, a few seconds after the page settles | Allow or remove a site, or pause, from the extension's icon. Chrome itself only lets the extension read the sites you have granted it. Mail, banking, payments, health, password-manager and sign-in sites are never captured, even if allowlisted. Incognito tabs are never captured. |
| Git | Branch, commit message, changed file names and a trimmed diff, for repos where you install the hook | `pam git install-hook` / `uninstall-hook`, per repo |
| Folder watch | Text files of chosen types in the folders you list | `PAM_WATCH_DIRS` (empty by default) |
| Terminal history | Your shell history, grouped by hour | Off unless `PAM_TERMINAL_HISTORY=1` or you run `pam history` |

Before anything is stored, PAM drops very short pages and replaces anything that looks like an API key, token, private key or `password: ...` with `[REDACTED]`.

PAM does not take screenshots, record your screen or log keystrokes.

## Where it's kept

- **Your memory** lives in a local PostgreSQL database (`pam` by default). Raw items are deleted after `PAM_RETENTION_DAYS` (90 by default); summaries, daily notes and facts built from them are kept until you delete them.
- **The models** run locally in Ollama. Your text is sent to `localhost`, not to a cloud AI.
- **Logs** go to `~/Library/Logs/pam/` and can include page titles.
- **Settings and tokens** are in `.env` and `~/.config/pam/`, readable only by you.

The local server listens on `127.0.0.1` only, answers only to `localhost` host names, and needs a private token for every call, so websites you visit can't read or add to your memory.

## What can leave your machine (all opt-in)

| Add-on | What is sent | Where |
|---|---|---|
| **Slack bot** (off unless you add Slack tokens) | Alerts (title, link, date and a one-line reason) and answers to the questions you ask the bot. Answers can quote or summarise items from your memory. | Your own Slack workspace, through your own Slack app |
| **Hosted Jev** (`PAM_JEV=gate` or `replace`, off by default) | For each alert decision: text from the page you're on and one past item (the judge prompt) | TypeSafe's API (`api.typesafe.ai`), under TypeSafe's own terms |

When Jev is on, the server log says so every time it starts. To keep everything on your machine, leave Slack unconfigured and `PAM_JEV=off` (the default).

The Ollama and Homebrew installs, model downloads and `uv sync` download software from the internet but send none of your memory.

## Deleting your data

- One item or fact: `pam facts forget <id>`; for pages, remove the site from the allowlist and wait for retention, or delete rows from the `events` table.
- Everything: stop the server (`scripts/install_launchd.sh uninstall`), then `dropdb pam`, and delete `~/Library/Logs/pam/` and `~/.config/pam/`.
