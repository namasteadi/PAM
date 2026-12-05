# PAM — Personal Assistant Memory

A private, local-first agent that remembers what you work on (web pages, code, files) and nudges you when you start something similar to work you've done before:

> "You did something similar on 12 Oct — here's the link."

This is a **learning project** for building agentic AI hands-on. It starts tiny and adds one idea at a time. No code yet; this README is the plan in short.

📄 Full plan: [PAM (Personal Assistant Memory): Plan v1 (Notion)](https://app.notion.com/p/42df24c2d00981bba982efc966c99b8c)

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
| Local models | Ollama: `qwen3.5:9b` (summarize/judge), `nomic-embed-text` (embeddings) |
| Capture | Chrome extension (MV3 + Readability.js, allowlist + pause), git post-commit hook, folder watcher (watchdog) |
| Jobs | APScheduler |
| Notifications | macOS notifications (terminal-notifier) |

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

## Local setup

On your Mac, the project lives in `~/Adish/Claude/AgenticAI/PAM`:

```bash
mkdir -p ~/Adish/Claude/AgenticAI
cd ~/Adish/Claude/AgenticAI
git clone https://github.com/namasteadi/PAM.git PAM
```

## Roadmap

- **Phase 0**: setup (Postgres, pgvector, Ollama, repo)
- **Phase 1 (v1)**: Chrome capture + `recall "query"` semantic search
- **Phase 2**: live "you've done this before" loop with judge, rate limit, feedback, hourly digest
- **Phase 3**: git and folder sources
- **Phase 4**: layered memory and retention
- **Phase 5**: smarter agent (self-tuning thresholds, chat with your memory, tool use)
- **Phase 6**: Slack / Notion / Calendar sources

Tasks are tracked in Linear (project per phase).
