# Contributing to PAM

Thanks for helping! PAM is small and readable on purpose: plain Python, a hand-written agent loop, no framework. Changes that keep it that way are the easiest to merge.

## Ways to help

- **Report a bug**: open an issue with the bug template and paste the output of `pam doctor`.
- **Suggest an idea**: open an issue with the feature template. For anything big, please discuss it in an issue before you write code.
- **Fix something**: issues labelled [`good first issue`](../../labels/good%20first%20issue) are small and well described.
- **Linux or Windows**: PAM is macOS-only for now. Vote on (or help with) the pinned platform issue.

## Set up a development copy

You need macOS (Apple Silicon), [Homebrew](https://brew.sh) and [uv](https://docs.astral.sh/uv/).

```bash
# 1. Fork the repo on GitHub, then:
git clone https://github.com/<you>/PAM.git
cd PAM
uv sync                       # installs PAM and the dev tools into .venv
uv run pam setup --no-service # Postgres + pgvector, Ollama, models, database
```

`--no-service` keeps your copy from replacing an installed PAM's background service. Run the server in a terminal with `uv run pam serve` instead.

## Run the tests

```bash
uv run pytest                     # everything (needs Postgres and Ollama running)
uv run pytest -m "not chat_model" # skip the slow tests that need the chat model
uv run pytest -m e2e              # real server/CLI/Git hook; Postgres, no Ollama
PAM_JAX=0 uv run pytest tests/test_compress.py   # the NumPy path of prompt trimming
node --test tests/test_extension_settings.mjs tests/extension/*.test.mjs   # Chrome extension site rules (no services needed)
```

Tests that request the `fake_model` fixture run the real OpenAI-compatible client
against a predictable local HTTP server, without Ollama. The fixture starts on a
free loopback port and offers `queue_chat(...)` for custom responses, including
malformed JSON. The stand-in embeds shared words similarly; it does not measure
model quality. The existing real-model and semantic retrieval tests still use
local Ollama. Test settings override the application model backend, endpoint and
key, even if a contributor has a hosted endpoint in their `.env`.

The tests use their own `pam_test` database, never your memory. The `e2e` test
creates and removes a separate `pam_e2e_<random>` database on the same test
cluster, so the test user needs permission to create databases and pgvector.
Use a PostgreSQL URI without query parameters for `PAM_TEST_DATABASE_URL`.
It uses a temporary config, a random loopback port and the local stand-in model,
with notifications, folder watching and external integrations disabled. CI runs
e2e separately and includes its result in the required `tests` check. Every pull
request runs the tests automatically on GitHub; the `chat_model` tests run only
locally, so please run them yourself if you touched the agent, judge, chat or
memory jobs.

## Make a change

1. Create a branch: `git switch -c fix-something`.
2. Keep the change focused: one fix or feature per pull request.
3. Add or update a test for what you changed.
4. If users will notice the change, update the README.
5. Open a pull request and fill in the template. A maintainer reviews it; small follow-up requests are normal.

### Style

- Python 3.12, type hints where they help, short functions, docstrings that say *why*.
- Settings go in `pam/config.py` with a default that works, and in `.env.example` with a one-line comment.
- Database changes are a new numbered file in `pam/migrations/` (for example `006_something.sql`). Write it so it's safe to run twice (`IF NOT EXISTS`), and never edit an old migration.
- Privacy first: nothing leaves the user's machine unless they turn it on, and new capture sources skip sensitive sites and redact secrets.

## Licence

PAM is licensed under [Apache-2.0](LICENSE). By opening a pull request you agree that your contribution is licensed the same way (section 5 of the licence).

## Conduct

Be kind. See the [code of conduct](CODE_OF_CONDUCT.md).
