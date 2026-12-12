"""Jev wiring, without the network: a fake transport stands in for TypeSafe's API."""

import json

import httpx
import pytest

from pam import config, jev, judge

NOW = judge.Item("pgvector HNSW tuning", None, "Tuning m and ef_construction for HNSW indexes.")
PAST = judge.Item("Speeding up vector search", "https://example.com/hnsw", "HNSW with m=16 gave the best recall.",
                  when="02 Dec 2026")


def fake(p=0.9, status=200, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"detail": "nope"})
        return httpx.Response(200, json={"model": "jev-1.13.0", "answers": {"useful": {"type": "noul", "noul": p}},
                                         "usage": {"input_tokens": 321, "output_tokens": 1}})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(config, "TYPESAFE_API_KEY", "test-key")
    monkeypatch.setattr(config, "USAGE_LOG", False)


def test_ask_sends_state_and_reads_probability():
    seen = []
    ans = jev.ask("NOW: a\n\n---\n\nPAST: b", client=fake(0.83, seen=seen))
    assert ans.p_useful == pytest.approx(0.83)
    assert (ans.model, ans.input_tokens) == ("jev-1.13.0", 321)
    assert seen[0]["state"].startswith("NOW: a")
    assert seen[0]["questions"]["useful"]["type"] == "noul"


def test_ask_raises_on_http_error():
    with pytest.raises(jev.JevError):
        jev.ask("x", client=fake(status=401))


def test_ask_needs_a_key(monkeypatch):
    monkeypatch.setattr(config, "TYPESAFE_API_KEY", None)
    with pytest.raises(jev.JevError):
        jev.ask("x")
    assert not jev.enabled()


def _local_calls(monkeypatch):
    calls = []

    def local(now, past, model=None):
        calls.append(1)
        return judge.Verdict(useful=True, score=0.9, reason="local reason"), 2.0
    monkeypatch.setattr(judge, "local", local)
    return calls


def _jev_answers(monkeypatch, p):
    monkeypatch.setattr(jev, "ask", lambda state, **kw: jev.Answer(p, "jev-1.13.0", 300, 1, 0.1))


def test_replace_mode_never_calls_local_model(monkeypatch):
    calls = _local_calls(monkeypatch)
    _jev_answers(monkeypatch, 0.92)
    v, _ = judge.judge(NOW, PAST, mode="replace")
    assert v.useful and v.score == pytest.approx(0.92)
    assert "Speeding up vector search" in v.reason and "02 Dec 2026" in v.reason
    assert calls == []


def test_gate_drops_clear_no_without_local_model(monkeypatch):
    calls = _local_calls(monkeypatch)
    _jev_answers(monkeypatch, 0.03)
    v, _ = judge.judge(NOW, PAST, mode="gate")
    assert not v.useful and calls == []


def test_gate_passes_maybe_to_local_model(monkeypatch):
    calls = _local_calls(monkeypatch)
    _jev_answers(monkeypatch, 0.4)
    v, _ = judge.judge(NOW, PAST, mode="gate")
    assert v.reason == "local reason" and calls == [1]


def test_jev_failure_falls_back_to_local(monkeypatch):
    calls = _local_calls(monkeypatch)

    def boom(state, **kw):
        raise jev.JevError("down")
    monkeypatch.setattr(jev, "ask", boom)
    v, _ = judge.judge(NOW, PAST, mode="replace")
    assert v.reason == "local reason" and calls == [1]


def test_jev_gets_untrimmed_prompt_while_compression_is_on(monkeypatch):
    """The 27B judge reads the JAX-trimmed prompt; Jev always gets the full one (what was benchmarked)."""
    monkeypatch.setattr(config, "COMPRESS", True)
    monkeypatch.setattr(config, "COMPRESS_JUDGE_CHARS", 200)
    filler = " ".join(f"Unrelated sentence number {i} about gardening and tomatoes." for i in range(20))
    now = judge.Item("pgvector HNSW tuning", None, "Tuning m and ef_construction for HNSW indexes. " + filler)
    past = judge.Item("Speeding up vector search", None, "HNSW with m=16 gave the best recall. " + filler)
    seen = []
    monkeypatch.setattr(jev, "ask", lambda state, **kw: seen.append(state) or jev.Answer(0.03, "jev-1.14.0", 1, 0, 0.1))
    _local_calls(monkeypatch)
    judge.judge(now, past, mode="gate")
    assert seen == [judge.full_prompt(now, past)]
    assert judge.prompt(now, past) != seen[0]
    assert "number 19 about gardening" in seen[0]
