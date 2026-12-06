"""Turn text into a 768-number vector with nomic-embed-text (via Ollama).

nomic-embed-text was trained with task prefixes: stored documents start with
"search_document: " and questions start with "search_query: ". Using them makes
query-to-document matching noticeably better than embedding raw text.
"""

import numpy as np
import ollama

from pam import config

# nomic-embed-text reads ~2k tokens by default; past that Ollama truncates.
# We embed the start of the page, which is usually where the topic is.
MAX_EMBED_CHARS = 6000

_client = ollama.Client(host=config.OLLAMA_HOST)


def _embed(text: str) -> np.ndarray:
    vec = _client.embed(model=config.EMBED_MODEL, input=text, truncate=True).embeddings[0]
    if len(vec) != config.EMBED_DIM:
        raise ValueError(f"expected {config.EMBED_DIM} dims, got {len(vec)}")
    return np.array(vec, dtype=np.float32)


def embed_document(title: str | None, text: str) -> np.ndarray:
    body = f"{title}\n\n{text}" if title else text
    return _embed("search_document: " + body[:MAX_EMBED_CHARS])


def embed_query(query: str) -> np.ndarray:
    return _embed("search_query: " + query)
