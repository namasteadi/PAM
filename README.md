# PAM — Personal Assistant Memory

PAM remembers what you work on (the web pages you read, your git commits, the notes in folders you choose) and tells you when you start something you've done before:

> "You did something similar on 12 Oct — here's the link."

You can search it by meaning (`pam recall "that article about postgres indexes"`), ask it questions (`pam ask "what did I work on yesterday?"`), look things up online through your own SearXNG (`pam web "..."`), and it writes you a short daily note. **Everything runs on your Mac with local models.** Nothing is sent anywhere unless you turn on an optional add-on. See [PRIVACY.md](https://github.com/namasteadi/PAM/blob/main/PRIVACY.md) for exactly what it captures and keeps.

## What you need

- A Mac with Apple Silicon (M1 or newer). Linux and Windows are planned.
- [Homebrew](https://brew.sh) and Google Chrome.
- 8 GB of memory or more (16 GB+ recommended), and 4-20 GB of free disk for the local models (the installer picks a model that fits).

## Install (macOS, Apple Silicon)

One line in Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/namasteadi/PAM/main/install.sh | bash
```

It installs [uv](https://docs.astral.sh/uv/) if you don't have it, installs PAM with `uv tool install pam-memory`, and runs **`pam setup`**, which:

1. checks [Homebrew](https://brew.sh) (install it first if you don't have it),
2. installs and starts Postgres 18 with pgvector, or reuses a Postgres already running on port 5432,
3. installs and starts [Ollama](https://ollama.com),
4. picks a chat model that fits your Mac's memory and downloads it, plus the embedding model (it shows the size and asks first),
5. writes your settings to `~/.config/pam/pam.env`,
6. creates the `pam` database and its tables,
7. asks which extra things to remember (folders of notes, terminal history),
8. offers optional [web search](#search-the-web-optional-via-your-own-searxng): it uses a SearXNG you already run, or starts one in Docker if you say yes,
9. starts PAM in the background, at every login,
10. prints the Chrome extension steps and your pairing token.

Prefer to see each step? Run them yourself:

```bash
brew install uv
uv tool install pam-memory     # or: pip install pam-memory
pam setup                      # add --yes to accept every default
```

Run `pam setup` again any time: it keeps what works and fixes what's missing. **`pam doctor`** checks every piece and prints the command that fixes each problem. **`pam update`** upgrades PAM and its tables and restarts it.

### Models

`pam setup` picks the chat model from your Mac's memory:

| Mac memory | Chat model | Download |
|---|---|---|
| under 16 GB | `qwen3.5:4b` | about 3 GB |
| 16-47 GB | `qwen3.5:9b` | about 6 GB |
| 48 GB or more | `qwen3.8:27b` | about 17 GB |

Choose another with `pam setup --model <name>` or `PAM_CHAT_MODEL` in `~/.config/pam/pam.env`. The embedding model is `nomic-embed-text` (about 270 MB); it must stay at 768 dims to match the database.

**Not using Ollama?** PAM also works with any OpenAI-compatible local server (LM Studio, llama.cpp's `llama-server`, Jan, vLLM). Before `pam setup`, add to `~/.config/pam/pam.env`:

```bash
PAM_LLM_BACKEND=openai
PAM_LLM_BASE_URL=http://localhost:1234/v1   # your server's address
PAM_CHAT_MODEL=<the chat model your server has loaded>
PAM_EMBED_MODEL=<an embedding model with 768 dims, e.g. nomic-embed-text-v1.5>
```

### Where things live

| What | Where |
|---|---|
| Settings | `~/.config/pam/pam.env` (a checkout's `.env` is read first and wins) |
| API token | `~/.config/pam/api-token` (only you can read it) |
| Chrome extension files | `~/.config/pam/chrome-extension` |
| Memory | the `pam` database in your local Postgres |
| Logs | `~/Library/Logs/pam/server.log` |
| Background service | `~/Library/LaunchAgents/ai.pam.server.plist` (`pam service status \| restart \| uninstall`) |

### From source (developers)

```bash
git clone https://github.com/namasteadi/PAM.git
cd PAM
uv sync                 # includes JAX for faster prompt trimming
uv run pam setup        # the service runs this checkout and reads its .env
```

Manual setup without the wizard: `brew install postgresql@18 pgvector ollama`, `brew services start postgresql@18 ollama`, `ollama pull nomic-embed-text` and a chat model, copy `.env.example` to `.env`, then `uv run pam migrate --create` and `uv run pam service install`. Homebrew's `pgvector` is built for Postgres 18 and newer; if an older Homebrew Postgres holds port 5432, stop it first (`brew services stop postgresql@17`).

### Try it

After setup, read a couple of pages on an allowed site (for example a Python or MDN docs page), wait a few seconds for the green ✓ on the extension icon, then:

```bash
pam recall "what I just read about"    # finds it by meaning, not keywords
pam ask "what did I read today?"       # the chat agent answers from your memory
pam web "pgvector latest release"      # look it up online (if you turned on web search)
pam doctor                             # every piece checked, with a fix for anything broken
```

## Using PAM

Commands are shown as `pam ...`; in a source checkout type `uv run pam ...`. "Your settings file" is `~/.config/pam/pam.env` (or `.env` in a checkout). Restart PAM after changing it: `pam service restart`.

### The background server

`pam setup` starts it in the background, at every login, restarting if it stops. To run it in a terminal instead while you try things out: `pam service uninstall`, then `pam serve`.

It listens on `http://127.0.0.1:8765` (change with `PAM_PORT`) and only answers to `127.0.0.1` and `localhost`. Check it with `curl http://127.0.0.1:8765/health`.

Every API call needs a local **token**, so web pages you visit can't read or write your memory through this port. Print it with `pam token`. After changing settings, restart with `pam service restart`.

### The Chrome extension

`pam setup` prints these steps too, and tells you if Google Chrome isn't installed (Brave, Edge and Arc also work). Once the Chrome Web Store listing is live you can install **PAM capture** from there and skip to step 4. Until then, load it by hand:

1. Open `chrome://extensions` in Chrome.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose `~/.config/pam/chrome-extension` (`pam setup` copies it there; in a checkout you can also pick the `extension/` folder).
4. Pin **PAM capture** from the puzzle-piece menu so you can see its badge.
5. **Pair it:** click the icon, open **Settings**, paste the output of `pam token` into **Token** and click **Save**. The popup should say "server running, paired".
6. **Grant access:** click **Grant access** in the popup so Chrome lets PAM read the sites on your starter allowlist. Chrome asks before PAM can read any site, and PAM can read only the sites you grant.

What it does:

- On sites in your **allowlist** it reads the page's main text (with Mozilla's Readability, so no menus or ads) a couple of seconds after the page settles, and posts URL, title and text to the local server. A green ✓ on the icon means the page was saved.
- Everything else is ignored. The starter allowlist is developer sites (github.com, stackoverflow.com, developer.mozilla.org, docs.python.org, en.wikipedia.org, news.ycombinator.com). A site entry also covers its subdomains.
- Click the icon to **allow or remove the current site** (Chrome asks you to confirm a new site, and removing a site gives its access back), **pause** capture (badge shows `II`), or edit the allowlist.
- Mail, banking, payments, health, password-manager and sign-in sites are **never** captured, even if allowlisted. Neither are sign-in, password-reset and account-settings pages on the sites you allow (for example `github.com/login` and `github.com/settings/tokens`). Incognito tabs are never captured.

The server then cleans each page before saving it: pages under 200 characters are skipped, the same URL is stored at most once per 30 minutes, and anything that looks like an API key, token, private key or `password: ...` is replaced with `[REDACTED]`.

### Search your memory

```bash
pam recall "that article about vector indexes in postgres"
pam recall -n 10 -v "rate limiting design"   # more results, with snippets and ids
pam recall --json "rate limiting design"    # one JSON array, for scripts
```

Results are ranked by meaning (embedding similarity), not by keywords, so describe the page in your own words. The same search is available at `GET /recall?q=...`. With `--json`, each result has `title`, `url`, `source`, `date` (ISO 8601 timestamp) and `similarity` (cosine similarity, from -1 to 1). No matches produce `[]`; session URLs are null. This format is for memory results only, so it cannot be combined with `--web`. `--source` and `--limit` work as usual.

### Forget a page, commit or file

```bash
pam forget --url https://example.com/page   # every visit to that page
pam forget --site example.com               # that site and its subdomains (not notexample.com)
pam forget --id 412                         # one item; `pam recall -v` shows each item's id
```

It lists what it found and asks before deleting; add `--yes` to skip the question. This removes the saved items only: session summaries, daily notes and facts already written from them are **not** changed (remove a fact with `pam facts forget <id>`). `--id` deletes one visit; `--url` takes all visits to the page. If you visit an allowlisted page again, PAM saves it again.

### Search the web (optional, via your own SearXNG)

PAM can also look things up online, through a [SearXNG](https://docs.searxng.org) you run yourself. SearXNG is a self-hosted metasearch engine: it asks Google, DuckDuckGo, Brave, Wikipedia and others for you and merges the results, with no account, no API key and no tracking. PAM only ever talks to your SearXNG.

```bash
pam web "pgvector latest release"            # web results only, nothing is saved
pam web --time week "ollama release notes"   # only recent pages
pam recall --web "pgvector hnsw settings"    # what you saved, then what the web says
pam ask "what's new in pgvector since I last read about it?"   # memory first, web when it helps
```

In Slack, `web <words>` lists web results instantly, and plain questions can use the web too. The chat agent gets a sixth tool, `search_web(query, time_range?)`, and is told to check your memory first, to search with general words (never private details from your memory), and to say which parts of its answer came from the web.

**Turn it on.** The easy way is `pam setup` (run it again any time):

- if SearXNG already answers on `127.0.0.1:8888` or `:8080`, it offers to use it;
- otherwise, if Docker is running, it offers to start one: a `pam-searxng` container bound to `127.0.0.1:8888` only, restarting with Docker, with its settings (JSON on, a random secret key) in `~/.config/pam/searxng/settings.yml`. It never starts a container unless you say yes, even with `--yes`;
- otherwise it points you here.

To do it by hand, run SearXNG on this Mac (see [its install docs](https://docs.searxng.org/admin/installation.html)) with `json` listed under `search.formats` in its `settings.yml`, then add one line to `~/.config/pam/pam.env` and restart PAM:

```bash
PAM_SEARXNG_URL=http://127.0.0.1:8888
```

To remove the Docker one: `docker rm -f pam-searxng`, then delete the `PAM_SEARXNG_URL` line.

`pam doctor` checks it with a real query, and if SearXNG is already running on port 8888 while PAM_SEARXNG_URL is unset, it tells you the line to add. Optional knobs: `PAM_WEB_RESULTS` (5), `PAM_WEB_TIMEOUT` (10 s), `PAM_WEB_LANGUAGE` (e.g. `en-US`), `PAM_WEB_SAFESEARCH` (0, 1 or 2). The local API has `GET /web?q=...` too.

**Privacy.** Only your search words leave the machine (from SearXNG to the search engines it uses); your memory never does, and web results are not saved to memory. Leave `PAM_SEARXNG_URL` empty and PAM never touches the network for search.

### Ask PAM from Slack (optional)

A Slack bot can answer the same searches, and chat with your memory, so you don't need a terminal. It uses **Socket Mode**: the bot runs inside `pam serve` on your Mac and opens an outgoing connection to Slack, so there's no public URL and no hosting. Your memory stays in your local database; **only the results you ask for (page titles, links and dates) are posted to Slack.**

In Slack:

- DM the bot a question: _what did I learn about pgvector last week?_ (see [Chat with your memory](#chat-with-your-memory-and-alerts-that-learn))
- DM the bot a quick search: `recall postgres vector indexes`
- Mention it in a channel: `@PAM what was I doing on Tuesday?` (replies in a thread)
- Slash command: `/pam recall postgres vector indexes` (only you see the reply)
- Search the web: `web pgvector release notes` (if [web search](#search-the-web-optional-via-your-own-searxng) is set up)
- Other commands: `recent`, `status`, `today`, `facts`, `tuning`, `new`, `help`

**Set up the Slack app** at [api.slack.com/apps](https://api.slack.com/apps) (create one "from scratch", or use an existing bot):

1. **Socket Mode**: turn it on. Create an app-level token with the `connections:write` scope and copy it (`xapp-...`).
2. **OAuth & Permissions → Bot Token Scopes**: add `chat:write`, `app_mentions:read`, `im:history`, `commands`, `reactions:read` and `reactions:write`.
3. **Event Subscriptions**: turn on, then under *Subscribe to bot events* add `app_mention`, `message.im`, `reaction_added` and `reaction_removed` (the last two let you rate alerts with a 👍/👎 reaction).
4. **Slash Commands**: create `/pam` with the description "Search your PAM memory". No request URL is needed in Socket Mode.
5. **App Home**: under *Show Tabs*, turn on the Messages tab and tick *Allow users to send Slash commands and messages from the messages tab*.
6. **Install App**: (re)install to your workspace and copy the Bot User OAuth Token (`xoxb-...`).

**Give PAM the tokens**, without putting them in the repo. Keep each token in a private file and point your settings file at it:

```bash
mkdir -p ~/.config/pam && chmod 700 ~/.config/pam
pbpaste > ~/.config/pam/slack-app-token   # after copying the xapp- token
# copy the xoxb- token, then:
pbpaste > ~/.config/pam/slack-bot-token
chmod 600 ~/.config/pam/slack-*-token
```

Then in your settings file:

```bash
PAM_SLACK_BOT_TOKEN_FILE=~/.config/pam/slack-bot-token
PAM_SLACK_APP_TOKEN_FILE=~/.config/pam/slack-app-token
PAM_SLACK_ALLOWED_USERS=U01234567   # your member ID: Slack profile → ⋯ → Copy member ID
```

`PAM_SLACK_ALLOWED_USERS` matters: the bot only answers these people, so nobody else in the workspace can search your memory. Restart the server, and the log should show `Slack bot starting via Socket Mode (with watchdog)`.

**Staying connected.** A watchdog checks the Slack connection every 30 seconds and rebuilds it from scratch if it's down twice in a row, keeps dropping, or the Mac just woke from sleep. If Slack stays unreachable for 10 minutes you get a macOS pop-up, and another when it's back. `curl -s localhost:8765/health` shows `"slack": {"connected": true, ...}`. While the Mac is asleep nothing runs, so messages sent then are answered only if you resend them after it wakes.

### "You've done this before" alerts

Every page you capture also runs through a small agent loop in the background (`pam/agent.py`):

1. **Retrieve**: find the closest past items in pgvector. Only items older than 24 hours count as "before", items already suggested are never offered again, and anything below a similarity of 0.55 is ignored.
2. **Judge**: the local chat model reads the new page and the best two candidates and answers in strict JSON: `{useful, score, reason}`. Ollama's structured output (a JSON schema in `format=`) guarantees it parses.
3. **Act**:
   - score ≥ 0.8 and no pop-up in the last 20 minutes → **pop-up now**: a macOS notification plus a Slack DM with the link, the reason, and 👍/👎 buttons
   - score ≥ 0.5 (or a strong match during the cooldown) → saved for the **hourly digest**, one Slack DM listing them when Slack is configured, or a macOS pop-up pointing to `pam suggestions` otherwise
   - otherwise → dropped
4. **Learn**: every decision is stored in the `suggestions` table with the judge's score and reason, plus your 👍/👎 (from Slack or `pam feedback <id> up|down`).

Look at what it decided and why:

```bash
pam suggestions          # recent decisions, scores and reasons
pam feedback 12 up       # rate suggestion #12
pam digest               # send the digest now instead of waiting for the hour
uv run python scripts/eval_judge.py   # the judge on 10 hand-made pairs: accuracy, parse rate, latency
```

Optional extras:

- `brew install terminal-notifier` makes clicking a macOS pop-up open the old page (without it PAM uses a plain notification). Then allow it in **System Settings → Notifications → terminal-notifier**; until you do, macOS silently drops its pop-ups and PAM falls back to the plain notification. Make sure **Desktop** is ticked and pick an alert style: **Temporary** (a banner that slides away) or **Persistent** (stays until you click). On older macOS these are called Banners and Alerts. Without Desktop, pop-ups only land in Notification Center (click the clock in the menu bar).
- For the Slack 👍/👎 buttons, turn on **Interactivity & Shortcuts** in your Slack app settings (no URL needed with Socket Mode).

All thresholds are settings and are only the starting point: your ratings move them (see below). The settings are (`PAM_NOTIFY_SCORE`, `PAM_DIGEST_SCORE`, `PAM_NOTIFY_COOLDOWN_MIN`, `PAM_AGENT_EXCLUDE_HOURS`, `PAM_NOTIFY_CHANNELS`, ...); see `pam/config.py`.

#### "This already exists on the web" (optional)

With [web search](#search-the-web-optional-via-your-own-searxng) set up and `PAM_WEB_ALERTS=1`, the same loop also asks whether *someone else* has done what you're working on (`pam/web_alerts.py`):

1. **Query**: the local model turns your commit or file into a short, generic search, like `debounce search input React AbortController`. It's told to leave out names, repos, paths, people and anything confidential, and a rule-based pass then strips whatever still looks private (paths, URLs, emails, hashes, key prefixes). If there's nothing generic to search for, such as meeting notes, nothing is sent.
2. **Search**: only that query goes to your SearXNG.
3. **Judge**: the local model reads the results and says whether one is genuinely the same thing (a library, guide or answer you could reuse), with a score.
4. **Act**: at 0.75 or above you get a pop-up, either on its own (🌐 *Similar on the web*) or inside the "you did this before" pop-up when both match.

It looks at git commits and watched files by default (`PAM_WEB_ALERT_SOURCES=git,file`; add `browser` for pages too). It's rate-limited to 6 searches an hour (`PAM_WEB_ALERT_MAX_PER_HOUR`) and one web pop-up an hour (`PAM_WEB_ALERT_COOLDOWN_MIN`), and never shows the same page twice. `pam suggestions --web` lists every check: the query sent, the result picked and why. Web pages are never saved to your memory. `pam setup` asks whether to turn it on.

### Git commits, folders and terminal history

Browser pages are only part of your work. PAM can also remember:

**Git commits.** Install a post-commit hook in the repos you want remembered. It runs in the background after each commit and never blocks or fails a commit. If a repo already has a post-commit hook, PAM's lines are added to it rather than replacing it.

```bash
pam git install-hook ~/code/my-app ~/code/other-repo
pam git backfill ~/code/my-app --since "90 days ago"   # import past commits (no pop-ups for old work)
pam git uninstall-hook ~/code/my-app
```

Each commit is stored with the repo, branch, message, changed files and a trimmed diff (lockfiles and minified files left out), linked to the commit on GitHub, GitLab, Codeberg or Bitbucket when the repo has such a remote. Secrets in diffs are redacted like everything else.

**Files in folders you choose.** Set folders in your settings file and restart the server:

```bash
PAM_WATCH_DIRS=~/notes,~/code/my-app/docs
```

Text and code files (`.md`, `.txt`, `.py`, `.ts`, ... see `PAM_WATCH_EXTS`) are captured once they stop changing for 10 seconds. Hidden folders, `.git`, `node_modules`, virtualenvs and build folders are skipped, as are files over 300 KB and binary files.

**Terminal history (optional, off by default).** One event per hour of zsh commands, with trivial ones (`ls`, `cd`, ...) dropped and secrets redacted. It needs timestamps in your history, so add `setopt EXTENDED_HISTORY` to `~/.zshrc` first (older lines without timestamps are ignored). Then either import by hand or turn on the hourly import:

```bash
pam history --days 7      # one-off import
PAM_TERMINAL_HISTORY=1           # in settings: import every hour
```

Search any source with `pam recall`, or just one: `pam recall --source git "rate limiter"`.

### Daily notes and lasting facts

Raw captures are compressed into smaller, more meaningful layers by scheduled jobs inside `pam serve`, all run by the local model:

| Layer | What | When | Kept |
|---|---|---|---|
| L0 `events` | every page, commit, file, terminal batch | as it happens | 90 days (`PAM_RETENTION_DAYS`) |
| L1 `sessions` | 2-4 sentence summary of each 10-minute block, with project and topics | every 10 minutes | forever |
| L2 `daily_notes` | the day by project, plus open threads | each evening at 21:05 (`PAM_DAILY_NOTE_HOUR`) | forever |
| L3 `facts` | lasting facts: projects, tools, topics, people, preferences | weekly, Sunday 22:00 (`PAM_FACTS_WEEKDAY`) | forever, editable |

Raw events are only deleted once a session summary covers them, and `pam recall` searches raw events and session summaries together, so old work stays findable after cleanup. Your 👍/👎 feedback is kept even when the events it refers to are deleted.

```bash
pam today                 # today's daily note, written now (also: --yesterday)
pam facts                 # what PAM has learned about you
pam facts add tool pgvector "I use pgvector with HNSW indexes"   # your own fact, pinned
pam facts forget 12       # delete a fact
pam memory sessions       # run a job now: sessions | daily | facts | retention | all
```

In Slack, ask the bot `today`, `yesterday` or `facts`.

The model always returns structured JSON (a schema per job) and PAM renders the markdown itself, so notes never come out garbled. Each call is capped in length and time and retried once, so a stuck generation can't hang a job.

### Chat with your memory, and alerts that learn

**Chat.** Ask the Slack bot (or `pam ask "..."`) a question in plain words:

- _what did I find out about pgvector HNSW settings?_
- _what was I doing yesterday afternoon?_ → then _and the day before?_
- _which repos have I committed to this week?_

This is a hand-written **tool-calling loop** (`pam/chat.py`). The local model can't see your database; it gets five tools (six with web search) and decides which to call:

| Tool | What it returns |
|---|---|
| `search_memory(query, source?)` | closest pages, commits, files and session summaries, with ids, links and dates |
| `read_item(id)` | the full text of one result |
| `daily_note(day)` | the note for a day (today's is written on demand) |
| `activity(days_back, project?)` | 10-minute session summaries, newest first |
| `facts(subject?)` | lasting facts about you and your projects |
| `search_web(query, time_range?)` | live web results from your SearXNG (only when `PAM_SEARXNG_URL` is set; `pam ask --no-web` skips it) |

PAM runs each call against local Postgres, hands the result back to the model, and repeats (up to `PAM_CHAT_MAX_STEPS`, default 6) until the model answers. The Slack reply ends with a small trace of what it looked at, e.g. `search_memory("pgvector hnsw") → read_item(412) · 18s`, so you can see the agent think. Follow-ups in the same DM (or thread) remember the last few turns for 30 minutes; say `new` to start over. Simple commands (`recall`, `recent`, `today`, ...) skip the model and answer instantly. Everything runs on your Mac; only the final answer goes to Slack.

The chat model must support tool calling in Ollama (Qwen 3.x does).

**Alerts that tune themselves.** Rate any alert with its 👍/👎 buttons, or just react 👍/👎 to the Slack message (PAM pre-adds both reactions, so it's one tap; a reaction on a digest rates every item in it). After every 3 new ratings (`PAM_TUNE_EVERY_RATINGS`), `pam/tuning.py` looks at your recent ratings per tier and nudges one knob at a time by a small step:

| Knob | Starts at | Raised when | Lowered when |
|---|---|---|---|
| pop-up score | `PAM_NOTIFY_SCORE` | under 60% of recent pop-ups got 👍 | over 80% did |
| digest score | `PAM_DIGEST_SCORE` | under 40% of digest items got 👍 | over 70% did |
| similarity floor | `PAM_AGENT_MIN_SIMILARITY` | alerts close to the floor are mostly 👎 | they're mostly 👍 |

Each tier needs at least 4 ratings before it moves; scores move 0.05 and the floor 0.02 per step, within fixed bounds, and the digest always stays at least 0.1 below pop-ups. It's plain counting, no model. Every change is saved in the `tuning` table with a reason, and PAM tells you in Slack, e.g. _"1 of your last 5 pop-ups got 👍, so stricter: 0.70 → 0.75"_.

```bash
pam tuning            # current thresholds and recent changes (Slack: `tuning`)
pam tuning --now      # re-check your ratings now
PAM_AUTOTUNE=0               # in settings: turn self-tuning off and use the .env values as-is
```


## Troubleshooting

Start with **`pam doctor`**: it checks Postgres, pgvector, the database tables, Ollama and both models, the token, the background service and the server, and prints the command that fixes each problem. Common ones:

| Symptom | Fix |
|---|---|
| Extension says "not paired" | Paste the output of `pam token` into the extension's Settings → Token |
| Extension says "server not running" | `pam service restart`, then check `~/Library/Logs/pam/server.log` |
| `chat model ... is not pulled` | `ollama pull <model>` (the name `pam doctor` shows) |
| Postgres won't start, port 5432 busy | Another Postgres is running: `brew services list`, then stop the old one |
| No pop-ups | System Settings → Notifications: allow notifications for Script Editor (or terminal-notifier) |

Still stuck? [Open an issue](https://github.com/namasteadi/PAM/issues/new/choose) and paste the output of `pam doctor`.

## Uninstall

```bash
pam service uninstall                 # stop the background server
uv tool uninstall pam-memory          # remove the pam command
dropdb pam                            # delete your memory (can't be undone)
docker rm -f pam-searxng               # only if `pam setup` started SearXNG for you
rm -rf ~/.config/pam ~/Library/Logs/pam
```

Remove the extension from `chrome://extensions`. Postgres and Ollama stay installed for other uses: `brew uninstall postgresql@18 pgvector ollama` removes them (and `ollama rm <model>` frees the model files first).

## Advanced

- **Token saving with JAX**: PAM trims prompts on-device so the local model reads fewer tokens (about a third less for background jobs). On by default; `pam usage` shows the savings.
- **Jev**: an optional hosted decision model for alerts. Off by default; it sends page text to the cloud when on.

Both are explained in [docs/advanced.md](https://github.com/namasteadi/PAM/blob/main/docs/advanced.md), with the full experiment write-ups in [docs/](https://github.com/namasteadi/PAM/tree/main/docs).

## How it works

### Principles

- Everything runs on your Mac. No cloud LLM sees raw data.
- No screenshots, screen recording or keylogging. Only structured sources.
- Hand-written agent loop, no framework (at first).

### Stack

| Piece | Choice |
|---|---|
| Language | Python 3.12+ (uv) |
| Local API | FastAPI on localhost |
| Storage | Postgres + pgvector |
| Local models | Ollama (or any OpenAI-compatible local server): a Qwen chat model sized to your RAM (summarize/judge), `nomic-embed-text` (embeddings) |
| Capture | Chrome extension (MV3 + Readability.js, allowlist + pause), git post-commit hook, folder watcher (watchdog) |
| Jobs | APScheduler |
| Notifications | macOS notifications (terminal-notifier) |
| Prompt trimming | JAX (`jax.numpy` + `jax.jit`, CPU; optional, NumPy fallback) for similarity, de-duplication and sentence selection |

### Architecture

```mermaid
flowchart LR
  CE[Chrome extension] --> API[FastAPI]
  GH[git hook] --> API
  FW[folder watcher] --> API
  API --> PG[(Postgres + pgvector)]
  API --> LOOP[Agent loop: embed → search → judge → act]
  LOOP <--> OL[Ollama]
  LOOP <--> PG
  LOOP --> N[macOS pop-up + 👍/👎]
  N --> PG
  JOBS[Scheduled jobs: summaries, daily notes, facts] <--> PG
  JOBS <--> OL
```

### Memory layers

1. **Raw events**: every page, commit and file (kept ~90 days)
2. **Session summaries**: every 5–10 minutes
3. **Daily notes**: once a day
4. **Lasting facts**: about you and your projects, weekly

## Contributing

Bug reports, ideas and pull requests are welcome: see [CONTRIBUTING.md](https://github.com/namasteadi/PAM/blob/main/CONTRIBUTING.md) for the development setup and how to run the tests. Please follow the [code of conduct](https://github.com/namasteadi/PAM/blob/main/CODE_OF_CONDUCT.md), and report security problems privately ([SECURITY.md](https://github.com/namasteadi/PAM/blob/main/SECURITY.md)).

## Project layout

```
pam/              Python package
  server.py       FastAPI app: POST /events, GET /recall, GET /health (localhost only, token required)
  events.py       store an event (filter, redact, embed, insert) and semantic search
  embed.py        nomic-embed-text embeddings (with search_document / search_query prefixes)
  models.py       the model server: Ollama, or any OpenAI-compatible server
  setup_wizard.py `pam setup`: Homebrew, Postgres, Ollama, models, settings, service, extension
  doctor.py       `pam doctor`: checks every piece and prints a fix for each problem
  migrate.py      applies migrations/NNN_*.sql once each (`schema_migrations` table)
  service.py      the launchd background service (`pam service`)
  migrations/     SQL schema files, applied in order
  filters.py      secret redaction and short-page filter
  slack_bot.py    Slack bot over Socket Mode: chat, commands, 👍/👎 buttons and reactions
  chat.py         chat with your memory: tool-calling loop over local tools
  web.py          optional web search through your own SearXNG (nothing saved to memory)
  web_alerts.py   optional "this already exists on the web" check in the agent loop
  tuning.py       self-tuning alert thresholds from your ratings
  agent.py        the agent loop: retrieve -> judge -> act, decisions saved to `suggestions`
  judge.py        LLM-as-judge prompt with strict JSON output
  notify.py       macOS notifications and Slack DMs with 👍/👎
  digest.py       hourly digest and feedback
  worker.py       background queue for the agent + digest scheduler
  sources/        git commits (hook + backfill), folder watcher, terminal history
  memory.py       layered memory jobs: session summaries, daily notes, facts, retention
  llm.py          one helper for typed JSON answers from the local model
  compress.py     prompt trimming (JAX, or NumPy without it): de-duplication, maximal marginal relevance, sentence extraction
  jev.py          optional alert decisions by TypeSafe's Jev (hosted, off by default)
  usage.py        token counts of every model call (`llm_usage` table) and cloud-price yardstick
  cli.py          `pam setup`, `doctor`, `update`, `migrate`, `service`, `serve`, `token`, `recall`, `web`, `ask`, `tuning`, `today`, `facts`, `memory`, `suggestions`, `feedback`, `digest`, `git`, `history`, `usage`
  config.py       settings from environment / .env
docs/             advanced.md, experiment write-ups, Chrome Web Store listing
extension/        Chrome extension (Manifest V3); vendor/ holds Readability.js (Apache-2.0)
scripts/          eval_judge.py, token_bench.py, jev_bench.py; check_setup.py and install_launchd.sh wrap `pam doctor` and `pam service`
install.sh        the one-line installer (uv + `uv tool install pam-memory` + `pam setup`)
packaging/        Homebrew formula template
tests/            pytest suite (`uv run pytest`; see CONTRIBUTING.md)
.env.example      Settings template; copy to .env (git-ignored)
```

## Roadmap

Shipped (see [CHANGELOG.md](https://github.com/namasteadi/PAM/blob/main/CHANGELOG.md)):

- **v0.1**: browser, git, folder and terminal memory; "you've done this before" alerts; daily notes and facts; chat with your memory; one-line Mac installer.
- **v0.2**: web search through your own SearXNG (`pam web`, `pam recall --web`, web lookups in chat and Slack), set up by `pam setup`.
- **v0.3**: web alerts: pop-ups that also tell you when what you're working on already exists on the web.

Next:

- A proactive assistant that helps while you work (next steps, small side jobs), within a strict nudge budget.
- Linux and Windows, if enough people ask for them on the pinned issue.

## License

Apache License 2.0, see [LICENSE](https://github.com/namasteadi/PAM/blob/main/LICENSE). Third-party components and models are listed in [THIRD_PARTY.md](https://github.com/namasteadi/PAM/blob/main/THIRD_PARTY.md).
