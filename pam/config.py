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
