"""Settings, read from environment variables, then a local .env, then ~/.config/pam/pam.env.

Earlier sources win: a variable set in the shell beats .env (handy in a git checkout),
which beats the user config file that `pam setup` writes.
"""

import os

from dotenv import load_dotenv

CONFIG_DIR = os.path.expanduser(os.getenv("PAM_CONFIG_DIR", "~/.config/pam"))
CONFIG_FILE = os.path.join(CONFIG_DIR, "pam.env")

load_dotenv()                 # ./.env (development checkout); never overrides the shell
load_dotenv(CONFIG_FILE)      # written by `pam setup`; never overrides the two above

DATABASE_URL = os.getenv("PAM_DATABASE_URL", "postgresql://localhost:5432/pam")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
# Model server: "ollama" (default) or "openai" for any OpenAI-compatible server
# (LM Studio, llama.cpp server, vLLM). LLM_BASE_URL is that server's /v1 address.
LLM_BACKEND = os.getenv("PAM_LLM_BACKEND", "ollama").strip().lower()
LLM_BASE_URL = os.getenv("PAM_LLM_BASE_URL", "http://localhost:1234/v1").rstrip("/")
LLM_API_KEY = os.getenv("PAM_LLM_API_KEY", "local")  # local servers accept any value
CHAT_MODEL = os.getenv("PAM_CHAT_MODEL", "qwen3.5:4b")
EMBED_MODEL = os.getenv("PAM_EMBED_MODEL", "nomic-embed-text")
EMBED_DIM = 768

# Local API server
HOST = os.getenv("PAM_HOST", "127.0.0.1")
PORT = int(os.getenv("PAM_PORT", "8765"))
# Host names the server answers to. Anything else is refused, which blocks
# DNS-rebinding attacks from web pages.
ALLOWED_HOSTS = [h.strip() for h in os.getenv("PAM_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
# Every API call must carry this token in the X-PAM-Token header. It's created on
# first use; `pam token` prints it so you can paste it into the extension.
API_TOKEN_FILE = os.path.expanduser(os.getenv("PAM_API_TOKEN_FILE", os.path.join(CONFIG_DIR, "api-token")))

# Capture filters
MIN_TEXT_CHARS = int(os.getenv("PAM_MIN_TEXT_CHARS", "200"))
# Ignore a page we already stored with the same URL in this many minutes.
DEDUP_MINUTES = int(os.getenv("PAM_DEDUP_MINUTES", "30"))


def _secret(name: str) -> str | None:
    """Read NAME from the environment, or from the file named by NAME_FILE.

    The _FILE form lets you keep tokens in a private file outside the repo.
    """
    if value := os.getenv(name):
        return value.strip()
    if path := os.getenv(name + "_FILE"):
        path = os.path.expanduser(path)
        if os.path.exists(path):
            with open(path) as f:
                return f.read().strip() or None
    return None


# Slack (optional). Both tokens are needed for the bot to start.
SLACK_BOT_TOKEN = _secret("PAM_SLACK_BOT_TOKEN")    # xoxb-...
SLACK_APP_TOKEN = _secret("PAM_SLACK_APP_TOKEN")    # xapp-... (Socket Mode)
# Only these Slack user IDs may query PAM. Your memory is private: keep this to yourself.
SLACK_ALLOWED_USERS = {u.strip() for u in os.getenv("PAM_SLACK_ALLOWED_USERS", "").split(",") if u.strip()}

# Agent loop (Phase 2). Similarities are 1 - cosine distance (higher = closer).
AGENT_ENABLED = os.getenv("PAM_AGENT_ENABLED", "1") == "1"
AGENT_EXCLUDE_HOURS = float(os.getenv("PAM_AGENT_EXCLUDE_HOURS", "24"))  # "before" means older than this
AGENT_CANDIDATES = int(os.getenv("PAM_AGENT_CANDIDATES", "5"))           # how many past items to retrieve
AGENT_JUDGE_TOP = int(os.getenv("PAM_AGENT_JUDGE_TOP", "2"))             # how many of those the model judges
AGENT_MIN_SIMILARITY = float(os.getenv("PAM_AGENT_MIN_SIMILARITY", "0.55"))  # below this, don't even ask the judge
NOTIFY_SCORE = float(os.getenv("PAM_NOTIFY_SCORE", "0.8"))               # judge score for a pop-up now
DIGEST_SCORE = float(os.getenv("PAM_DIGEST_SCORE", "0.5"))               # judge score for the hourly digest
NOTIFY_COOLDOWN_MIN = float(os.getenv("PAM_NOTIFY_COOLDOWN_MIN", "20"))  # at most one pop-up per this many minutes
DIGEST_EVERY_MIN = float(os.getenv("PAM_DIGEST_EVERY_MIN", "60"))

# Where pop-ups go: any of "macos", "slack" (comma-separated).
NOTIFY_CHANNELS = {c.strip() for c in os.getenv("PAM_NOTIFY_CHANNELS", "macos,slack").split(",") if c.strip()}
# Slack user who receives pop-ups; defaults to the first allowed user.
SLACK_NOTIFY_USER = os.getenv("PAM_SLACK_NOTIFY_USER") or next(iter(sorted(SLACK_ALLOWED_USERS)), None)

# Folder watcher (Phase 3): comma-separated folders; empty = off.
WATCH_DIRS = [os.path.expanduser(d.strip()) for d in os.getenv("PAM_WATCH_DIRS", "").split(",") if d.strip()]
WATCH_EXTS = {e.strip().lower() for e in os.getenv(
    "PAM_WATCH_EXTS",
    ".md,.markdown,.txt,.rst,.org,.py,.js,.ts,.tsx,.jsx,.go,.rs,.java,.kt,.swift,.rb,.sql,.sh,.toml,.yaml,.yml",
).split(",") if e.strip()}
WATCH_MAX_BYTES = int(os.getenv("PAM_WATCH_MAX_BYTES", str(300_000)))
WATCH_SETTLE_SECONDS = float(os.getenv("PAM_WATCH_SETTLE_SECONDS", "10"))  # wait until a file stops changing

# Terminal history import (Phase 3, optional, off by default).
TERMINAL_HISTORY = os.getenv("PAM_TERMINAL_HISTORY", "0") == "1"
HISTFILE = os.path.expanduser(os.getenv("PAM_HISTFILE", os.getenv("HISTFILE", "~/.zsh_history")))

# Layered memory (Phase 4)
SESSION_MINUTES = int(os.getenv("PAM_SESSION_MINUTES", "10"))        # L1 block length
SESSION_MAX_BLOCKS_PER_RUN = int(os.getenv("PAM_SESSION_MAX_BLOCKS", "30"))  # catch up gently on a backlog
DAILY_NOTE_HOUR = int(os.getenv("PAM_DAILY_NOTE_HOUR", "21"))          # local time, 0-23
FACTS_WEEKDAY = os.getenv("PAM_FACTS_WEEKDAY", "sun")                  # day of the weekly facts job
RETENTION_DAYS = int(os.getenv("PAM_RETENTION_DAYS", "90"))            # raw events older than this are deleted

# Smarter agent (Phase 5)
# Self-tuning alerts: the values above are the starting point; your 👍/👎 then move them (see tuning.py).
AUTOTUNE = os.getenv("PAM_AUTOTUNE", "1") == "1"
TUNE_EVERY_RATINGS = int(os.getenv("PAM_TUNE_EVERY_RATINGS", "3"))   # re-check after this many new ratings
# Chat with your memory: the model may call tools up to this many rounds before it must answer.
CHAT_MAX_STEPS = int(os.getenv("PAM_CHAT_MAX_STEPS", "6"))
CHAT_HISTORY_MIN = int(os.getenv("PAM_CHAT_HISTORY_MIN", "30"))     # forget a conversation after this idle time

# Token saving (JAX): trim prompts on-device before they reach the model (see compress.py).
# Needs the optional JAX extra for speed (`pam-memory[jax]`); without it NumPy does the same work.
COMPRESS = os.getenv("PAM_COMPRESS", "1") == "1"
# Chat is off by default: with shorter snippets the chat agent did more lookups
# and used more tokens overall in the benchmark.
COMPRESS_CHAT = os.getenv("PAM_COMPRESS_CHAT", "0") == "1"
COMPRESS_DUP_SIM = float(os.getenv("PAM_COMPRESS_DUP_SIM", "0.95"))        # embeddings this close = same item
COMPRESS_JUDGE_CHARS = int(os.getenv("PAM_COMPRESS_JUDGE_CHARS", "700"))    # per item shown to the judge (was 1500)
COMPRESS_EVENT_CHARS = int(os.getenv("PAM_COMPRESS_EVENT_CHARS", "300"))    # per event in a session prompt (was 500)
COMPRESS_READ_CHARS = int(os.getenv("PAM_COMPRESS_READ_CHARS", "1200"))     # chat read_item text (was 3000)
COMPRESS_SNIPPET_CHARS = int(os.getenv("PAM_COMPRESS_SNIPPET_CHARS", "160"))  # chat search snippets (was 240)
COMPRESS_MAX_FACTS = int(os.getenv("PAM_COMPRESS_MAX_FACTS", "40"))         # existing facts shown to the facts job

# Jev (TypeSafe's hosted "System One" model) for alert decisions: off | gate | replace. See pam/jev.py.
# With gate or replace on, judge prompts (page text) are sent to TypeSafe's API.
JEV_MODE = os.getenv("PAM_JEV", "off").strip().lower()
TYPESAFE_API_KEY = _secret("PAM_TYPESAFE_API_KEY")
JEV_URL = os.getenv("PAM_JEV_URL", "https://api.typesafe.ai/v1/systemone")
JEV_MODEL = os.getenv("PAM_JEV_MODEL", "jev-latest")
JEV_GATE = float(os.getenv("PAM_JEV_GATE", "0.15"))        # gate mode: below this, drop without the local judge
JEV_TIMEOUT = float(os.getenv("PAM_JEV_TIMEOUT", "10"))
JEV_PRICE_PER_M = float(os.getenv("PAM_JEV_PRICE_PER_M", "0.042"))  # USD per million input tokens (Dec 2026)
# Log every model call's token counts to the llm_usage table (see `pam usage`).
USAGE_LOG = os.getenv("PAM_USAGE_LOG", "1") == "1"


def api_token() -> str:
    """The local API token: PAM_API_TOKEN, or the token file (created if missing)."""
    if value := os.getenv("PAM_API_TOKEN"):
        return value.strip()
    if os.path.exists(API_TOKEN_FILE):
        with open(API_TOKEN_FILE) as f:
            if token := f.read().strip():
                return token
    import secrets

    os.makedirs(os.path.dirname(API_TOKEN_FILE), mode=0o700, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(API_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return token
