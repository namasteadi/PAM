# Third-party components

PAM's own code is under the [Apache License 2.0](LICENSE). It builds on the projects below. Licenses were checked in December 2026; check the project itself for the current terms.

## Bundled in this repo

| Component | Where | License |
|---|---|---|
| Mozilla Readability.js | `extension/vendor/Readability.js` | Apache-2.0 ([license file](extension/vendor/Readability-LICENSE.md)) |

## Python packages (installed with PAM, not bundled)

| Package | License |
|---|---|
| JAX (optional extra `pam-memory[jax]`) | Apache-2.0 |
| NumPy | BSD-3-Clause |
| FastAPI | MIT |
| uvicorn | BSD-3-Clause |
| psycopg 3 | LGPL-3.0 (PAM only imports it; you can swap in any build) |
| pgvector (Python) | MIT |
| ollama (Python client) | MIT |
| slack-bolt | MIT |
| APScheduler | MIT |
| watchdog | Apache-2.0 |
| websocket-client | Apache-2.0 |
| python-dotenv | BSD-3-Clause |
| tzlocal | MIT |
| httpx | BSD-3-Clause |
| certifi (via httpx) | MPL-2.0 (used unmodified) |
| pytest (development only) | MIT |

## Services and tools you install yourself

| Tool | License |
|---|---|
| PostgreSQL | PostgreSQL License |
| pgvector extension | PostgreSQL License |
| Ollama | MIT |
| uv | Apache-2.0 / MIT |
| terminal-notifier (optional) | MIT |

## Models (downloaded by you through Ollama, not part of this repo)

| Model | License |
|---|---|
| nomic-embed-text | Apache-2.0 |
| Qwen3.5 (e.g. `qwen3.5:9b`) | Apache-2.0 |
| Qwen3.8 27B (`qwen3.8:27b`) | Apache-2.0 |

If you pick another chat model, its own license applies to your use of it.

## Optional hosted service

**TypeSafe Jev** (`PAM_JEV=gate|replace`) is a hosted API, not software in this repo. PAM only contains its own client code for it. Using it means accepting TypeSafe's terms and sending text to their servers; it is off by default. See [PRIVACY.md](PRIVACY.md).

[OpenJev](https://github.com/GitHub30/OpenJev) (MIT), a local server with the same API, is mentioned in the docs but not bundled.
