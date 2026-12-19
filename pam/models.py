"""One door to the model server, so PAM can run on Ollama or any OpenAI-compatible server.

PAM_LLM_BACKEND=ollama (default) talks to Ollama with its own client.
PAM_LLM_BACKEND=openai talks to anything that speaks the OpenAI chat API:
LM Studio, llama.cpp's llama-server, vLLM, Jan, LocalAI, or Ollama's own /v1.

Both paths return Ollama-shaped objects (resp.message.content, resp.message.tool_calls,
prompt_eval_count, eval_count, ...) so the rest of PAM, and the token log, don't care
which server answered.
"""

import json
import time
from types import SimpleNamespace

import httpx

from pam import config

_ollama_clients: dict[float, object] = {}


def _ollama(timeout: float):
    if timeout not in _ollama_clients:
        import ollama

        _ollama_clients[timeout] = ollama.Client(host=config.OLLAMA_HOST, timeout=timeout)
    return _ollama_clients[timeout]


def _openai_post(path: str, body: dict, timeout: float) -> dict:
    url = config.LLM_BASE_URL.rstrip("/") + path
    r = httpx.post(url, json=body, timeout=timeout,
                   headers={"Authorization": f"Bearer {config.LLM_API_KEY}"})
    r.raise_for_status()
    return r.json()


# --- chat ---------------------------------------------------------------------

def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def to_openai_messages(messages: list) -> list[dict]:
    """Ollama-style history -> OpenAI messages. Tool results get the id of the call they answer."""
    out: list[dict] = []
    pending: list[tuple[str, str]] = []   # (call id, tool name) not answered yet
    for i, m in enumerate(messages):
        role = _get(m, "role")
        if role == "tool":
            name = _get(m, "tool_name") or _get(m, "name")
            idx = next((j for j, (_, n) in enumerate(pending) if n == name), 0 if pending else None)
            call_id = pending.pop(idx)[0] if idx is not None else f"call_{i}"
            out.append({"role": "tool", "tool_call_id": call_id, "content": _get(m, "content") or ""})
            continue
        msg = {"role": role, "content": _get(m, "content") or ""}
        calls = _get(m, "tool_calls") or []
        if role == "assistant" and calls:
            msg["tool_calls"] = []
            for k, c in enumerate(calls):
                fn = _get(c, "function")
                call_id = _get(c, "id") or f"call_{i}_{k}"
                args = _get(fn, "arguments") or {}
                msg["tool_calls"].append({"id": call_id, "type": "function", "function": {
                    "name": _get(fn, "name"),
                    "arguments": args if isinstance(args, str) else json.dumps(args)}})
                pending.append((call_id, _get(fn, "name")))
        out.append(msg)
    return out


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def _openai_chat(model, messages, tools=None, format=None, options=None, timeout=180.0, **_):
    options = options or {}
    body: dict = {"model": model, "messages": to_openai_messages(messages)}
    if "temperature" in options:
        body["temperature"] = options["temperature"]
    if "num_predict" in options:
        body["max_tokens"] = options["num_predict"]
    if tools:
        body["tools"] = tools
    if format:
        body["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "answer", "schema": format, "strict": True}}
    start = time.monotonic()
    data = _openai_post("/chat/completions", body, timeout)
    ms = int((time.monotonic() - start) * 1000)
    choice = (data.get("choices") or [{}])[0].get("message") or {}
    calls = [SimpleNamespace(id=c.get("id"), function=SimpleNamespace(
                 name=c["function"]["name"], arguments=_parse_args(c["function"].get("arguments"))))
             for c in choice.get("tool_calls") or []]
    u = data.get("usage") or {}
    message = SimpleNamespace(role="assistant", content=choice.get("content") or "", tool_calls=calls or None)
    # Ollama's counters are nanoseconds; the OpenAI API doesn't split prompt time, so it stays 0.
    return SimpleNamespace(message=message, prompt_eval_count=u.get("prompt_tokens", 0),
                           eval_count=u.get("completion_tokens", 0), prompt_eval_duration=0,
                           total_duration=ms * 1_000_000)


def chat(*, model: str, messages: list, timeout: float = 180.0, **kw):
    """Ollama's client.chat signature (model, messages, tools, format, think, options)."""
    if config.LLM_BACKEND == "openai":
        return _openai_chat(model, messages, timeout=timeout, **kw)
    return _ollama(timeout).chat(model=model, messages=messages, **kw)


# --- embeddings ---------------------------------------------------------------

def embed(model: str, text: str, timeout: float = 60.0) -> list[float]:
    if config.LLM_BACKEND == "openai":
        data = _openai_post("/embeddings", {"model": model, "input": text}, timeout)
        return data["data"][0]["embedding"]
    return _ollama(timeout).embed(model=model, input=text, truncate=True).embeddings[0]


def list_models(timeout: float = 5.0) -> list[str]:
    """Model names the server has, for `pam doctor`."""
    if config.LLM_BACKEND == "openai":
        r = httpx.get(config.LLM_BASE_URL.rstrip("/") + "/models", timeout=timeout,
                      headers={"Authorization": f"Bearer {config.LLM_API_KEY}"})
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    return [m.model for m in _ollama(timeout).list().models]
