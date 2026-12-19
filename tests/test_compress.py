"""Prompt compression (pam/compress.py): pure JAX/numpy, no database or model needed."""

from types import SimpleNamespace as NS

import numpy as np
from pgvector import Vector

from pam import compress, config, judge, usage

PAGE = (
    "pgvector adds vector similarity search to Postgres. It supports exact and approximate nearest "
    "neighbour search. HNSW indexes build slowly but query fast. The m parameter sets graph connectivity. "
    "Our office cafeteria serves pizza on Fridays. The weather was nice all week. IVFFlat needs a training "
    "step with lists. Set hnsw.ef_search per query to trade recall for speed. Subscribe to our newsletter."
)


def test_dedup_drops_near_copies_and_keeps_order():
    rng = np.random.default_rng(0)
    a, b, c = rng.normal(size=(3, 768)).astype(np.float32)
    vecs = [a, b, a + 0.01 * rng.normal(size=768).astype(np.float32), None, c, b]
    assert compress.dedup(vecs, 0.95) == [0, 1, 3, 4]
    assert compress.dedup([], 0.95) == []
    assert compress.dedup([a], 0.95) == [0]


def test_dedup_and_mmr_accept_pgvector_vectors():
    a, b = Vector([1.0, 0.0, 0.0]), Vector([0.0, 1.0, 0.0])
    assert compress.dedup([a, b, a, None], 0.95) == [0, 1, 3]
    assert compress.mmr(b.to_numpy(), [a, b], k=1) == [1]


def test_mmr_prefers_relevant_and_skips_repeats():
    rng = np.random.default_rng(1)
    a, b, c = rng.normal(size=(3, 64)).astype(np.float32)
    order = compress.mmr(b + 0.6 * c, [a, b, b * 1.01, c], k=3, lam=0.6)
    assert order[0] in (1, 2) and order[1] == 3  # the other copy of b comes after c


def test_extract_keeps_on_topic_sentences_within_budget():
    out = compress.extract(PAGE, "tuning HNSW recall ef_search", 200)
    assert len(out) <= 200
    assert "ef_search" in out and "HNSW" in out
    assert "pizza" not in out and "newsletter" not in out
    assert compress.extract("short text", "anything", 200) == "short text"


def test_extract_keeps_original_order():
    out = compress.extract(PAGE, "IVFFlat HNSW", 220)
    assert out.index("HNSW indexes") < out.index("IVFFlat")


def test_judge_prompt_is_smaller_with_compression(monkeypatch):
    now = judge.Item("Tuning pgvector HNSW recall", None, PAGE * 4)
    past = judge.Item("ef_search notes", None, ("Set hnsw.ef_search higher for better recall. " + PAGE) * 3)
    monkeypatch.setattr(config, "COMPRESS", False)
    full = judge.prompt(now, past)
    monkeypatch.setattr(config, "COMPRESS", True)
    small = judge.prompt(now, past)
    assert len(small) < 0.6 * len(full)
    assert "ef_search" in small


def test_usage_reads_ollama_counters():
    resp = NS(prompt_eval_count=812, eval_count=64, prompt_eval_duration=1_500_000_000, total_duration=4_000_000_000)
    call = usage.from_response(resp)
    assert (call.prompt_tokens, call.output_tokens, call.prompt_ms, call.total_ms) == (812, 64, 1500, 4000)
    assert usage.from_response(NS()).prompt_tokens == 0
    assert round(usage.dollars(1_000_000, 0, "Claude Sonnet 5.5"), 2) == 2.00


def test_numpy_fallback_matches_jax():
    """Without JAX (PAM_JAX=0 or not installed) the NumPy path gives the same picks."""
    import importlib
    import os
    import random

    random.seed(1)
    vecs = [np.array([random.random() for _ in range(16)], np.float32) for _ in range(12)]
    vecs[5] = vecs[2] * 1.001   # a near-copy
    query = vecs[7]
    text = "Postgres stores vectors. The weather was nice. pgvector adds HNSW indexes to Postgres. Lunch was late."

    def run():
        return (compress.dedup(vecs), compress.mmr(query, vecs, 5),
                compress.extract(text, "postgres vector index", 80))

    with_default = run()
    old = os.environ.get("PAM_JAX")
    os.environ["PAM_JAX"] = "0"
    try:
        numpy_mod = importlib.reload(compress)
        assert not numpy_mod.HAVE_JAX
        assert run() == with_default
    finally:
        if old is None:
            os.environ.pop("PAM_JAX")
        else:
            os.environ["PAM_JAX"] = old
        importlib.reload(compress)
