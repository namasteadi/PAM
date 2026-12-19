"""The OpenAI-compatible model backend (pam/models.py), with the HTTP server faked."""

from types import SimpleNamespace as NS

from pam import config, models


def test_history_converts_to_openai_with_matching_call_ids():
    history = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "q"},
        NS(role="assistant", content="", tool_calls=[
            NS(function=NS(name="search", arguments={"query": "x"})),
            NS(function=NS(name="facts", arguments={}))]),
        {"role": "tool", "tool_name": "facts", "content": "[]"},
        {"role": "tool", "tool_name": "search", "content": "[1]"},
    ]
    out = models.to_openai_messages(history)
    calls = out[2]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["search", "facts"]
    assert calls[0]["function"]["arguments"] == '{"query": "x"}'
    ids = {c["function"]["name"]: c["id"] for c in calls}
    assert out[3] == {"role": "tool", "tool_call_id": ids["facts"], "content": "[]"}
    assert out[4]["tool_call_id"] == ids["search"]


def test_openai_chat_returns_ollama_shape(monkeypatch):
    sent = {}

    def fake_post(path, body, timeout):
        sent.update(path=path, body=body)
        return {"choices": [{"message": {"content": None, "tool_calls": [
                    {"id": "c1", "function": {"name": "search", "arguments": '{"query": "pg"}'}}]}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 7}}

    monkeypatch.setattr(config, "LLM_BACKEND", "openai")
    monkeypatch.setattr(models, "_openai_post", fake_post)
    resp = models.chat(model="m", messages=[{"role": "user", "content": "hi"}],
                       tools=[{"type": "function"}], format={"type": "object"}, think=False,
                       options={"temperature": 0.2, "num_predict": 50})
    assert sent["path"] == "/chat/completions"
    assert sent["body"]["max_tokens"] == 50 and sent["body"]["temperature"] == 0.2
    assert sent["body"]["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert "think" not in sent["body"]
    assert resp.message.tool_calls[0].function.arguments == {"query": "pg"}
    assert (resp.prompt_eval_count, resp.eval_count) == (120, 7)


def test_openai_embed(monkeypatch):
    monkeypatch.setattr(config, "LLM_BACKEND", "openai")
    monkeypatch.setattr(models, "_openai_post", lambda path, body, timeout: {"data": [{"embedding": [0.5, 0.25]}]})
    assert models.embed("nomic", "text") == [0.5, 0.25]
