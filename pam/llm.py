"""One helper for every "ask the local model, get back typed JSON" call."""

import json
import logging
import time
from typing import TypeVar

import httpx
import ollama
from pydantic import BaseModel, ValidationError

from pam import config, usage

log = logging.getLogger("pam.llm")

T = TypeVar("T", bound=BaseModel)

# A stuck generation (models sometimes loop on whitespace inside constrained JSON)
# must never hang a job forever: cap output length and wall-clock time, retry once.
_client = ollama.Client(host=config.OLLAMA_HOST, timeout=180)


def ask(system: str, user: str, schema: type[T], model: str | None = None,
        max_tokens: int = 2048, retries: int = 1, kind: str = "other") -> tuple[T, float]:
    """Send a prompt; Ollama constrains the output to `schema`'s JSON schema. Returns (result, seconds).

    kind: what the call is for (judge, session, daily, facts), for the token log.
    """
    start = time.monotonic()
    for attempt in range(retries + 1):
        try:
            resp = _client.chat(
                model=model or config.CHAT_MODEL,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                format=schema.model_json_schema(),
                think=False,
                # A little temperature on the retry helps it escape a loop.
                options={"temperature": 0 if attempt == 0 else 0.3, "num_predict": max_tokens},
            )
            usage.record(kind, resp, model)
            return schema.model_validate(json.loads(resp.message.content)), time.monotonic() - start
        except (json.JSONDecodeError, ValidationError, httpx.TimeoutException) as e:
            log.warning("model output unusable (attempt %d): %s", attempt + 1, str(e)[:200])
            if attempt == retries:
                raise
    raise AssertionError("unreachable")
