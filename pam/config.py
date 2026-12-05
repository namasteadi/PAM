"""Settings, read from environment variables (or a local .env file)."""

import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("PAM_DATABASE_URL", "postgresql://localhost:5432/pam")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
CHAT_MODEL = os.getenv("PAM_CHAT_MODEL", "qwen3.5:9b")
EMBED_MODEL = os.getenv("PAM_EMBED_MODEL", "nomic-embed-text")
EMBED_DIM = 768
