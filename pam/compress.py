"""Make prompts smaller before they reach the model, using JAX for the vector math.

Every token the chat model reads costs time on your Mac (or money, on a cloud
model). Much of what PAM used to send was redundant: the same page saved five
times in one session, a long page where only two paragraphs matter, 40 facts
when the job needs ten. This module trims that on-device, with no model calls:

  dedup      drop items whose embeddings are near-copies of an earlier one
  mmr        pick the items most relevant to a query, skipping repeats
             (maximal marginal relevance)
  extract    keep only the sentences of a long text that matter for a query,
             up to a character budget, in their original order

The math is small matrix work (cosine similarity, greedy selection), written
in jax.numpy and compiled with jax.jit. Inputs are padded to a few fixed sizes
so JAX compiles each function a handful of times, not once per call.

Sentence vectors for `extract` are hashed TF-IDF bags of words, not neural
embeddings: computing them is instant, and asking Ollama to embed every
sentence would cost more time than the tokens it saves.

JAX is optional (`pip install "pam-memory[jax]"`). Without it, or with PAM_JAX=0,
the same functions run in plain NumPy and give the same answers; JAX only makes
them faster on big inputs.
"""

import math
import os
import re
import zlib

import numpy as np

os.environ.setdefault("JAX_PLATFORMS", "cpu")  # tiny matrices: the CPU is fastest, and always present

HAVE_JAX = False
if os.getenv("PAM_JAX", "1") != "0":
    try:
        import jax
        import jax.numpy as jnp

        HAVE_JAX = True
    except ImportError:
        pass

if HAVE_JAX:
    _jit = jax.jit
else:
    jnp = np  # the jnp calls below are all NumPy-compatible

    def _jit(fn):
        return fn

HASH_DIM = 4096

_STOP = frozenset("""a an and are as at be by for from has have i if in into is it its of on or so that the
their them then there these this to was were will with you your we our not but can do does did just than too
very also more most such only over out up down about after before what when which who how all any each""".split())


def _bucket(n: int) -> int:
    """Pad sizes to 8, 16, 32, 64, ... so jit compiles once per size class."""
    return max(8, 1 << (max(n, 1) - 1).bit_length())


def _pad_rows(x: np.ndarray, rows: int) -> np.ndarray:
    out = np.zeros((rows, x.shape[1]), dtype=np.float32)
    out[: len(x)] = x
    return out


@_jit
def _normalize(x):
    return x / jnp.maximum(jnp.linalg.norm(x, axis=-1, keepdims=True), 1e-9)


@_jit
def cosine_matrix(a, b):
    """All-pairs cosine similarity between rows of a and rows of b."""
    return _normalize(a) @ _normalize(b).T


@_jit
def _greedy_dedup_jax(sim, valid, threshold):
    """Walk items in order; keep one unless it is a near-copy of an item already kept."""
    n = sim.shape[0]
    idx = jnp.arange(n)

    def step(i, keep):
        earlier = keep & (idx < i)
        closest = jnp.max(jnp.where(earlier, sim[i], -1.0))
        return keep.at[i].set(valid[i] & (closest < threshold))

    return jax.lax.fori_loop(0, n, step, jnp.zeros(n, dtype=bool))


@_jit
def _greedy_mmr_jax(relevance, sim, valid, lam):
    """Order items by maximal marginal relevance: lam*relevance - (1-lam)*similarity to items already picked."""
    n = relevance.shape[0]

    def step(i, state):
        order, picked, max_sim = state
        score = lam * relevance - (1.0 - lam) * max_sim
        score = jnp.where(valid & ~picked, score, -jnp.inf)
        j = jnp.argmax(score)
        return order.at[i].set(j), picked.at[j].set(True), jnp.maximum(max_sim, sim[j])

    order = jnp.zeros(n, dtype=jnp.int32)
    init = (order, jnp.zeros(n, dtype=bool), jnp.full(n, -1.0))
    return jax.lax.fori_loop(0, n, step, init)[0]


def _greedy_dedup_np(sim, valid, threshold):
    n = sim.shape[0]
    keep = np.zeros(n, dtype=bool)
    for i in range(n):
        closest = np.max(np.where(keep, sim[i], -1.0)) if keep.any() else -1.0
        keep[i] = valid[i] and closest < threshold
    return keep


def _greedy_mmr_np(relevance, sim, valid, lam):
    n = relevance.shape[0]
    order = np.zeros(n, dtype=np.int32)
    picked = np.zeros(n, dtype=bool)
    max_sim = np.full(n, -1.0)
    for i in range(n):
        score = np.where(valid & ~picked, lam * relevance - (1.0 - lam) * max_sim, -np.inf)
        j = int(np.argmax(score))
        order[i], picked[j] = j, True
        max_sim = np.maximum(max_sim, sim[j])
    return order


_greedy_dedup = _greedy_dedup_jax if HAVE_JAX else _greedy_dedup_np
_greedy_mmr = _greedy_mmr_jax if HAVE_JAX else _greedy_mmr_np


def as_array(v) -> np.ndarray:
    """A float32 array from a list, an array or a pgvector `Vector` (which is what the database returns)."""
    return np.asarray(v.to_numpy() if hasattr(v, "to_numpy") else v, np.float32)


def dedup(vectors, threshold: float = 0.95) -> list[int]:
    """Indices of items to keep, in their original order. A None vector is always kept."""
    n = len(vectors)
    if n <= 1:
        return list(range(n))
    vectors = [None if v is None else as_array(v) for v in vectors]
    dim = next((len(v) for v in vectors if v is not None), 0)
    if dim == 0:
        return list(range(n))
    mat = np.stack([np.zeros(dim, np.float32) if v is None else v for v in vectors])
    size = _bucket(n)
    padded = _pad_rows(mat, size)
    sim = np.array(cosine_matrix(padded, padded))
    has_vec = np.array([v is not None for v in vectors] + [False] * (size - n))
    sim[~has_vec, :] = -1.0  # items without a vector never count as copies
    sim[:, ~has_vec] = -1.0
    valid = np.arange(size) < n
    keep = np.array(_greedy_dedup(jnp.asarray(sim), jnp.asarray(valid), threshold))
    return [i for i in range(n) if keep[i]]


def mmr(query, vectors, k: int, lam: float = 0.7) -> list[int]:
    """Up to k indices, best first: relevant to `query` and not repeating each other."""
    n = len(vectors)
    if n == 0 or k <= 0:
        return []
    size = _bucket(n)
    mat = _pad_rows(np.stack([as_array(v) for v in vectors]), size)
    rel = np.array(cosine_matrix(np.asarray(query, np.float32)[None, :], mat))[0]
    sim = np.array(cosine_matrix(mat, mat))
    valid = np.arange(size) < n
    order = np.array(_greedy_mmr(jnp.asarray(rel), jnp.asarray(sim), jnp.asarray(valid), lam))
    return [int(i) for i in order[: min(k, n)]]


# --- Sentence-level extraction -----------------------------------------------

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[a-z0-9_][a-z0-9_\-\.]*[a-z0-9_]|[a-z0-9]", re.I)
MAX_PIECE = 280  # long run-on "sentences" (code, lists) are cut into pieces this size


def _pieces(text: str) -> list[str]:
    out = []
    for s in _SENT_SPLIT.split(text):
        s = " ".join(s.split())
        while len(s) > MAX_PIECE:
            cut = s.rfind(" ", 0, MAX_PIECE)
            cut = cut if cut > MAX_PIECE // 2 else MAX_PIECE
            out.append(s[:cut])
            s = s[cut:].lstrip()
        if s:
            out.append(s)
    return out


def _tokens(text: str) -> list[str]:
    return [w for w in (m.group(0).lower() for m in _WORD.finditer(text)) if w not in _STOP and len(w) > 1]


def _counts(texts: list[str]) -> np.ndarray:
    mat = np.zeros((len(texts), HASH_DIM), np.float32)
    for i, t in enumerate(texts):
        for w in _tokens(t):
            mat[i, zlib.crc32(w.encode()) % HASH_DIM] += 1.0
    return mat


@_jit
def _tfidf(counts):
    df = jnp.sum(counts > 0, axis=0)
    idf = jnp.log((counts.shape[0] + 1.0) / (df + 1.0)) + 1.0
    return jnp.where(counts > 0, 1.0 + jnp.log(jnp.maximum(counts, 1.0)), 0.0) * idf


def text_vectors(texts: list[str]) -> np.ndarray:
    """Hashed TF-IDF vectors (one row per text), weighted across this small collection."""
    size = _bucket(len(texts))
    return np.array(_tfidf(jnp.asarray(_pad_rows(_counts(texts), size))))[: len(texts)]


def extract(text: str, query: str, budget: int, lam: float = 0.75, lead_bonus: float = 0.15,
            min_relevance: float = 0.05) -> str:
    """Shorten `text` to about `budget` characters, keeping the sentences that matter for `query`.

    The first sentences get a small bonus (pages usually say what they are about
    up front). Kept sentences stay in their original order; a gap is shown as " … ".
    Text already within budget is returned unchanged.
    """
    text = " ".join(text.split()) if "\n" not in text else text.strip()
    if len(text) <= budget:
        return text
    pieces = _pieces(text)
    if len(pieces) <= 1:
        return text[:budget]
    vecs = text_vectors(pieces + [query or ""])
    piece_vecs, qvec = vecs[:-1], vecs[-1]
    if not qvec.any():  # no query words: fall back to "most central" sentences
        qvec = piece_vecs.mean(axis=0)
    size = _bucket(len(pieces))
    mat = _pad_rows(piece_vecs, size)
    rel = np.array(cosine_matrix(qvec[None, :], mat))[0]
    # Off-topic sentences are never worth their tokens, even to fill the budget
    # (the opening two stay eligible: they often say what the text is).
    off_topic = np.zeros(size, dtype=bool)
    off_topic[2: len(pieces)] = rel[2: len(pieces)] < min_relevance
    rel[: len(pieces)] += lead_bonus * np.exp(-np.arange(len(pieces)) / 3.0)
    sim = np.array(cosine_matrix(mat, mat))
    valid = (np.arange(size) < len(pieces)) & ~off_topic
    order = np.array(_greedy_mmr(jnp.asarray(rel), jnp.asarray(sim), jnp.asarray(valid), lam))

    chosen, used = [], 0
    for i in order[: int(valid.sum())]:
        i = int(i)
        cost = len(pieces[i]) + 3
        if used + cost > budget:
            if used == 0:  # always return something
                return pieces[i][:budget]
            continue
        chosen.append(i)
        used += cost
    chosen.sort()
    out, prev = [], None
    for i in chosen:
        if prev is not None:
            out.append(" " if i == prev + 1 else " … ")
        out.append(pieces[i])
        prev = i
    if chosen and chosen[0] > 0:
        out.insert(0, "… ")
    return "".join(out)


def approx_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token for English) for logs and tests."""
    return math.ceil(len(text) / 4)
