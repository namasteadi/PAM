"""Settings, read from environment variables (or a local .env file)."""

import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("PAM_DATABASE_URL", "postgresql://localhost:5432/pam")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
CHAT_MODEL = os.getenv("PAM_CHAT_MODEL", "qwen3.5:9b")
EMBED_MODEL = os.getenv("PAM_EMBED_MODEL", "nomic-embed-text")
EMBED_DIM = 768

# Local API server
HOST = os.getenv("PAM_HOST", "127.0.0.1")
PORT = int(os.getenv("PAM_PORT", "8765"))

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
