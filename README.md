# PAM — Personal Assistant Memory

A private, local-first agent that remembers what you work on (web pages, code, files) and nudges you when you start something similar to work you've done before:

> "You did something similar on 12 Oct — here's the link."

This is a **learning project** for building agentic AI hands-on. It starts tiny and adds one idea at a time. Phases 0-5 are in place: setup, browser memory with `pam recall`, the live "you've done this before" agent loop with pop-ups, feedback and an hourly digest, memory of git commits, files in chosen folders and (optionally) terminal history, layered memory (session summaries, daily notes and lasting facts), chat with your memory from Slack, and on-device prompt trimming with JAX that cuts the tokens the model reads.

**Privacy:** see [PRIVACY.md](PRIVACY.md) for what PAM captures, where it's kept and what can leave your machine (only opt-in add-ons). Security reports: [SECURITY.md](SECURITY.md).

## Principles

- Everything runs on your Mac. No cloud LLM sees raw data.
- No screenshots, screen recording or keylogging. Only structured sources.
- Hand-written agent loop, no framework (at first).

## Stack

| Piece | Choice |
|---|---|
| Language | Python 3.12+ (uv) |
| Local API | FastAPI on localhost |
| Storage | Postgres + pgvector |
| Local models | Ollama: a Qwen chat model sized to your RAM (summarize/judge), `nomic-embed-text` (embeddings) |
| Capture | Chrome extension (MV3 + Readability.js, allowlist + pause), git post-commit hook, folder watcher (watchdog) |
| Jobs | APScheduler |
| Notifications | macOS notifications (terminal-notifier) |
| Prompt trimming | JAX (`jax.numpy` + `jax.jit`, CPU) for similarity, de-duplication and sentence selection |

## Architecture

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

## Memory layers

1. **Raw events**: every page, commit and file (kept ~90 days)
2. **Session summaries**: every 5–10 minutes
3. **Daily notes**: once a day
4. **Lasting facts**: about you and your projects, weekly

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
8. starts PAM in the background, at every login,
9. prints the Chrome extension steps and your pairing token.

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

## Using PAM (Phase 1: browser memory + recall)

Commands are shown as `pam ...`; in a source checkout type `uv run pam ...`. "Your settings file" is `~/.config/pam/pam.env` (or `.env` in a checkout). Restart PAM after changing it: `pam service restart`.

### 1. The local server

`pam setup` starts it in the background, at every login, restarting if it stops. To run it in a terminal instead while you try things out: `pam service uninstall`, then `pam serve`.

It listens on `http://127.0.0.1:8765` (change with `PAM_PORT`) and only answers to `127.0.0.1` and `localhost`. Check it with `curl http://127.0.0.1:8765/health`.

Every API call needs a local **token**, so web pages you visit can't read or write your memory through this port. Print it with `pam token`. After changing settings, restart with `pam service restart`.

### 2. Load the Chrome extension

Once the Chrome Web Store listing is live you can install **PAM capture** from there and skip to step 4. Until then, load it by hand:

1. Open `chrome://extensions` in Chrome.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose `~/.config/pam/chrome-extension` (`pam setup` copies it there; in a checkout you can also pick the `extension/` folder).
4. Pin **PAM capture** from the puzzle-piece menu so you can see its badge.
5. **Pair it:** click the icon, open **Settings**, paste the output of `pam token` into **Token** and click **Save**. The popup should say "server running, paired".
6. **Grant access:** click **Grant access** in the popup so Chrome lets PAM read the sites on your starter allowlist. Chrome asks before PAM can read any site, and PAM can read only the sites you grant. (Upgrading from 0.1? Do this once after reloading the extension.)

What it does:

- On sites in your **allowlist** it reads the page's main text (with Mozilla's Readability, so no menus or ads) a couple of seconds after the page settles, and posts URL, title and text to the local server. A green ✓ on the icon means the page was saved.
- Everything else is ignored. The starter allowlist is developer sites (github.com, stackoverflow.com, developer.mozilla.org, docs.python.org, en.wikipedia.org, news.ycombinator.com). A site entry also covers its subdomains.
- Click the icon to **allow or remove the current site** (Chrome asks you to confirm a new site, and removing a site gives its access back), **pause** capture (badge shows `II`), or edit the allowlist.
- Mail, banking, payments, health, password-manager and sign-in sites are **never** captured, even if allowlisted. Incognito tabs are never captured.

The server then cleans each page before saving it: pages under 200 characters are skipped, the same URL is stored at most once per 30 minutes, and anything that looks like an API key, token, private key or `password: ...` is replaced with `[REDACTED]`.

### 3. Search your memory

```bash
pam recall "that article about vector indexes in postgres"
pam recall -n 10 -v "rate limiting design"   # more results, with snippets
```

Results are ranked by meaning (embedding similarity), not by keywords, so describe the page in your own words. The same search is available at `GET /recall?q=...`.

### 4. Ask PAM from Slack (optional)

A Slack bot can answer the same searches, and (Phase 5) chat with your memory, so you don't need a terminal. It uses **Socket Mode**: the bot runs inside `pam serve` on your Mac and opens an outgoing connection to Slack, so there's no public URL and no hosting. Your memory stays in your local database; **only the results you ask for (page titles, links and dates) are posted to Slack.**

In Slack:

- DM the bot a question: _what did I learn about pgvector last week?_ (see [Chat with your memory](#8-chat-with-your-memory-and-self-tuning-alerts-phase-5))
- DM the bot a quick search: `recall postgres vector indexes`
- Mention it in a channel: `@PAM what was I doing on Tuesday?` (replies in a thread)
- Slash command: `/pam recall postgres vector indexes` (only you see the reply)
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

### 5. "You've done this before" (the agent loop)

Every page you capture also runs through a small agent loop in the background (`pam/agent.py`):

1. **Retrieve**: find the closest past items in pgvector. Only items older than 24 hours count as "before", items already suggested are never offered again, and anything below a similarity of 0.55 is ignored.
2. **Judge**: the local chat model reads the new page and the best two candidates and answers in strict JSON: `{useful, score, reason}`. Ollama's structured output (a JSON schema in `format=`) guarantees it parses.
3. **Act**:
   - score ≥ 0.8 and no pop-up in the last 20 minutes → **pop-up now**: a macOS notification plus a Slack DM with the link, the reason, and 👍/👎 buttons
   - score ≥ 0.5 (or a strong match during the cooldown) → saved for the **hourly digest**, one Slack DM listing them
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

All thresholds are settings and are only the starting point: from Phase 5 your ratings move them (see below). The settings are (`PAM_NOTIFY_SCORE`, `PAM_DIGEST_SCORE`, `PAM_NOTIFY_COOLDOWN_MIN`, `PAM_AGENT_EXCLUDE_HOURS`, `PAM_NOTIFY_CHANNELS`, ...); see `pam/config.py`.

### 6. Code, files and terminal (Phase 3)

Browser pages are only part of your work. PAM can also remember:

**Git commits.** Install a post-commit hook in the repos you want remembered. It runs in the background after each commit and never blocks or fails a commit. If a repo already has a post-commit hook, PAM's lines are added to it rather than replacing it.

```bash
pam git install-hook ~/code/my-app ~/code/other-repo
pam git backfill ~/code/my-app --since "90 days ago"   # import past commits (no pop-ups for old work)
pam git uninstall-hook ~/code/my-app
```

Each commit is stored with the repo, branch, message, changed files and a trimmed diff (lockfiles and minified files left out), linked to the commit on GitHub/GitLab when the repo has such a remote. Secrets in diffs are redacted like everything else.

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

### 7. Layered memory (Phase 4)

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

### 8. Chat with your memory and self-tuning alerts (Phase 5)

**Chat.** Ask the Slack bot (or `pam ask "..."`) a question in plain words:

- _what did I find out about pgvector HNSW settings?_
- _what was I doing yesterday afternoon?_ → then _and the day before?_
- _which repos have I committed to this week?_

This is a hand-written **tool-calling loop** (`pam/chat.py`). The local model can't see your database; it gets five tools and decides which to call:

| Tool | What it returns |
|---|---|
| `search_memory(query, source?)` | closest pages, commits, files and session summaries, with ids, links and dates |
| `read_item(id)` | the full text of one result |
| `daily_note(day)` | the note for a day (today's is written on demand) |
| `activity(days_back, project?)` | 10-minute session summaries, newest first |
| `facts(subject?)` | lasting facts about you and your projects |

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


### 9. Token saving with JAX

Every token the chat model reads costs time on your Mac (and would cost money on a cloud model). PAM now trims each prompt on-device before the model sees it, using small [JAX](https://docs.jax.dev) functions in `pam/compress.py`. No extra model calls are made.

| Prompt | Before | With compression |
|---|---|---|
| Judge ("would this past item help now?") | first 1,500 characters of each item | the sentences of each item that overlap the other one, up to 700 characters |
| 10-minute session summary | up to 40 events, first 500 characters each | near-identical events dropped (cosine ≥ 0.95 on their stored embeddings), then the sentences of each event that match what the block is about, up to 300 characters |
| Daily note | every session of the day | sessions that repeat an earlier one dropped |
| Weekly facts | every existing fact | at most 40, the ones closest to this week's notes (picked with maximal marginal relevance) |
| Chat: `search_memory` (off by default, `PAM_COMPRESS_CHAT=1` to try it) | 240-character snippets | near-duplicate hits dropped; 160 characters relevant to the question |
| Chat: `read_item` (off by default, `PAM_COMPRESS_CHAT=1` to try it) | first 3,000 characters | the passages that relate to the question, up to 1,200 characters |

How it works: cosine similarity, greedy de-duplication and maximal marginal relevance are written in `jax.numpy` and compiled with `jax.jit` (inputs are padded to a few fixed sizes so each compiles once). Sentences are compared with hashed TF-IDF vectors, which are instant to compute; embedding every sentence with Ollama would cost more time than it saves.

It is on by default, except for chat. Turn it all off with `PAM_COMPRESS=0` in your settings file; the budgets are in `.env.example`.

**Results on my memory** (qwen3.8:27b, December 2026): judge prompts got 37% smaller (943 → 593 tokens on average) with the same decision in 17 of 18 replays (the other went from no alert to a pop-up), and session summary prompts got 31% smaller (625 → 429). Daily notes and facts were unchanged, as there is little to trim at their current size. Trimming chat made the agent look things up more, so it read more tokens overall (5,590 → 6,877 on 5 questions); that is why it is off by default.

**See what it saves.** Every model call's token counts are logged to the `llm_usage` table:

```bash
pam usage --days 7
```

`pam usage` also prices the traffic at cloud list prices, as a yardstick (PAM itself calls no paid API). Note that Ollama doesn't count the start of a prompt it has cached from the previous call, so these numbers are a little lower than a cloud API would bill.

**Benchmark on your own memory.** This replays recent judge decisions, session summaries, daily notes, the facts job and a few chat questions twice, with compression off and on, and compares tokens, time and answers. It saves nothing to your memory; results go to `bench-results/` (git-ignored, since they contain snippets of your data). It takes 20-40 minutes with a ~27B model.

```bash
uv run python scripts/token_bench.py            # options: --judge 16 --sessions 10 --days 3 --chat 5
```

The full write-up of this experiment is in [docs/jax-experiment.md](docs/jax-experiment.md).

### 10. Alert decisions with Jev (optional, sends data to the cloud)

[Jev](https://typesafe.ai/blog/introducing-system-one-models-and-jev) is TypeSafe's hosted "System One" model. Instead of writing text, it answers typed questions (yes/no, multiple choice, a score) with calibrated probabilities, in well under a second. It's priced per input token ($0.042 per million, Dec 2026), and output is free. In PAM it can make the alert judge's decision ("would this past item help now?"); `pam/jev.py` asks it one yes/no question and uses the probability as the judge score.

**Privacy:** with hosted Jev on, the judge prompt (text from the page you're on and one past page) is sent to TypeSafe's API. Everything else in PAM stays on your Mac. It is off by default, and when it's on the server log says so at every start. See [PRIVACY.md](PRIVACY.md).

**Run it locally instead:** `PAM_JEV_URL` can point to any server that speaks the same `/v1/systemone` API, for example [OpenJev](https://github.com/GitHub30/OpenJev) with a small open model (`openjev serve -m Qwen/Qwen2.5-1.5B-Instruct --host 127.0.0.1 --port 8000 --device mps --dtype float16`, then `PAM_JEV_URL=http://127.0.0.1:8000/v1/systemone` and any non-empty key). Nothing then leaves your Mac. In my tests, small open models (1.5B and 3B) were not accurate enough to gate alerts. Hosted Jev was: as a gate at 0.3 it skipped about half the local judge calls without losing an alert. See docs/jev-experiment.md.

| `PAM_JEV` | What happens |
|---|---|
| `off` (default) | the local model judges, as before |
| `gate` | Jev answers first. Below `PAM_JEV_GATE` (0.15) the item is dropped with no local model call; otherwise the local model judges and writes the reason |
| `replace` | Jev decides alone; pop-ups say "You looked at <title> on <date>." because Jev writes no text |

If a Jev call fails, PAM uses the local judge for that decision. Jev calls are logged to `llm_usage` with model `jev-…`.

```bash
# get a key at https://console.typesafe.ai/keys (new signups were paused in late 2026), save it outside the repo, then in your settings file:
PAM_TYPESAFE_API_KEY_FILE=~/path/outside/the/repo/typesafe-api-key
PAM_JEV=gate
```

**Benchmark on your own memory.** Replays recent judge decisions and the hand-labelled pairs from `eval_judge.py` through the local model and Jev and works out gate mode for several gate values:

```bash
uv run python scripts/jev_bench.py --send --judge 30    # --send confirms that prompts go to TypeSafe
```

The write-up of this experiment is in [docs/jev-experiment.md](docs/jev-experiment.md). It combines with JAX trimming: the local judge reads the trimmed prompt, Jev always gets the untrimmed one (that's what was benchmarked).

### Tests

```bash
uv run pytest
```

The tests create a separate `pam_test` database and need Postgres and Ollama running (with `nomic-embed-text` and your chat model pulled). `PAM_JAX=0 uv run pytest` runs the NumPy path of the prompt trimming instead of JAX.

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
  cli.py          `pam setup`, `doctor`, `update`, `migrate`, `service`, `serve`, `token`, `recall`, `ask`, `tuning`, `today`, `facts`, `memory`, `suggestions`, `feedback`, `digest`, `git`, `history`, `usage`
  config.py       settings from environment / .env
docs/             write-ups (jax-experiment.md, jev-experiment.md)
extension/        Chrome extension (Manifest V3); vendor/ holds Readability.js (Apache-2.0)
scripts/          eval_judge.py, token_bench.py, jev_bench.py; check_setup.py and install_launchd.sh wrap `pam doctor` and `pam service`
install.sh        the one-line installer (uv + `uv tool install pam-memory` + `pam setup`)
packaging/        Homebrew formula template
tests/            pytest suite
.env.example      Settings template; copy to .env (git-ignored)
```

## Roadmap

- **Phase 0** ✅: setup (Postgres, pgvector, Ollama, repo)
- **Phase 1 (v1)** ✅: Chrome capture + `recall "query"` semantic search
- **Phase 2** ✅: live "you've done this before" loop with judge, rate limit, feedback, hourly digest
- **Phase 3** ✅: git, folder and terminal sources
- **Phase 4** ✅: layered memory and retention
- **Phase 5** ✅: smarter agent (self-tuning thresholds, chat with your memory, tool use)
- **Token saving** ✅: JAX prompt trimming, token log (`pam usage`) and A/B benchmark
- **Phase 6**: Slack / Notion / Calendar sources

## License

Apache License 2.0, see [LICENSE](LICENSE). Third-party components and models are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
