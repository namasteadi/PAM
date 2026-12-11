# Using JAX to cut the tokens PAM sends to its model

A record of the experiment, written to be reused for a post about JAX.
Date: 11 Dec 2026. Branch: `jax-token-saving`.

## 1. The question

PAM (Personal Assistant Memory) is a local-first agent. It captures what I read and change (web pages, git commits, files), compresses that into session summaries, daily notes and facts, alerts me when I return to work I've done before, and answers questions about my memory in Slack. Every one of those steps prompts a local LLM (Ollama, `qwen3.8:27b` on a MacBook Pro).

The question: can a small numerical library running on-device (JAX) shrink those prompts *before* the model reads them, without hurting the answers? And what is that worth?

PAM calls no paid API, so tokens cost model time on the Mac, not dollars. To make the savings concrete I measured both:
- tokens and model time on the Mac, and
- what the same traffic would cost on a cloud model, priced at Anthropic list prices (Claude Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10, Opus 5.5 $4/$20 per million input/output tokens, Dec 2026).

## 2. What JAX is

JAX is Google's open-source Python library for fast numerical computing. Its main parts:
- **`jax.numpy`**: the NumPy API (arrays, matrix maths). Code looks like NumPy.
- **`jax.jit`**: compiles a Python function with XLA (the compiler behind TensorFlow/TPUs) into fused machine code. The first call compiles and later calls run the compiled version.
- **`jax.grad`**: automatic differentiation, which gives the gradient of any numerical function. This is why JAX is popular for training ML models.
- **`jax.vmap`, `jax.lax` loops**: vectorise a function over a batch, and write loops that compile.
- It runs the same code on CPU, GPU or TPU.

JAX is often used to write ML research code (Google DeepMind's models and libraries such as Flax and Optax are built on it). Here it plays a smaller role: a compiled vector-maths engine on the laptop CPU.

## 3. Where PAM's tokens went (before)

| Prompt | What it contained |
|---|---|
| Judge ("would this past item help now?"), up to 2 calls per new event with a close past match | first 1,500 chars of the current page + first 1,500 of the past one |
| 10-minute session summary | up to 40 events in the block, first 500 chars each |
| Daily note | every session summary of the day |
| Weekly facts | all existing facts + 7 daily notes |
| Chat (tool loop) | system prompt + tool schemas + search hits (240-char snippets) + `read_item` (first 3,000 chars), re-sent at every step |

Problems seen: the same page or file captured repeatedly in one block, long pages where only a few sentences matter, and "first N characters" cut-offs that keep navigation text and drop the relevant part.

## 4. What I built

### `pam/compress.py` (JAX)
Three operations, no model calls:

1. **Near-duplicate removal (`dedup`)**: cosine similarity between items' stored embeddings (768-d, nomic-embed-text, already in Postgres/pgvector), then a greedy pass that keeps an item only if it's < 0.95 similar to every item already kept. The greedy pass is a `jax.lax.fori_loop` inside a `jax.jit`.
2. **Maximal marginal relevance (`mmr`)**: picks items that are relevant to a query but not repeats of each other: score = λ·relevance − (1−λ)·max similarity to already-picked. Also a jitted `fori_loop`.
3. **Sentence extraction (`extract`)**: splits a text into sentences (long ones cut to 280 chars), turns each sentence and the query into a **hashed TF-IDF vector** (4,096 buckets, crc32 of each word; the TF-IDF weighting is a jitted function), scores sentences by cosine to the query plus a small bonus for the opening sentences, drops off-topic ones (cosine < 0.05), selects with MMR up to a character budget, and returns them in their original order joined with "…".

Design choices worth noting:
- **Padding to fixed sizes** (8, 16, 32, 64…) so `jax.jit` compiles each function once per size class instead of once per input length. The first call in a size class costs ~0.1-0.3 s to compile, and later calls take milliseconds.
- **`JAX_PLATFORMS=cpu`**: the matrices are tiny, so the CPU is the fastest option and needs no GPU setup.
- **Hashed TF-IDF instead of neural sentence embeddings**: embedding each sentence through Ollama would cost more time than the tokens it saves. Hashing is instant and good enough to rank sentences against a query.

### Where it's applied
| Prompt | Before | After |
|---|---|---|
| Judge | 1,500 chars per side | each side keeps the sentences that overlap the other side, up to 700 chars |
| Session summary | 40 events × 500 chars | near-duplicate events dropped (embedding cosine ≥ 0.95), then up to 300 relevant chars per event |
| Daily note | all sessions | near-duplicate sessions dropped |
| Facts | all facts | at most 40, chosen by MMR against the mean embedding of the week's notes |
| Chat `search_memory` / `read_item` | 240 / 3,000 chars | 160 / 1,200 chars relevant to the question (**off by default**, see results) |

Settings: `PAM_COMPRESS=1` (master switch), `PAM_COMPRESS_CHAT=0`, and per-prompt character budgets in `.env.example`.

### Measuring
- **`llm_usage` table** (`db/005_llm_usage.sql`): every model call logs Ollama's `prompt_eval_count`, `eval_count` and durations, and whether trimming was on.
- **`pam usage`**: totals per job and cloud-price equivalents.
- **`scripts/token_bench.py`**: an A/B test on my real memory. It replays recent judge decisions, re-summarises recent session blocks, rewrites recent daily notes, reruns the facts job and asks chat questions, **each twice (trimming off, then on)**, and compares tokens, prompt time and outputs. Each prompt starts with a unique tag so Ollama's prefix cache can't hide tokens (every prompt is counted in full, like an uncached cloud API). It writes nothing to memory. It projects a month from the real per-day call volumes.

### Files
New: `pam/compress.py`, `pam/usage.py`, `db/005_llm_usage.sql`, `scripts/token_bench.py`, `tests/test_compress.py`, this write-up.
Changed: `pam/config.py`, `pam/judge.py`, `pam/memory.py` (prompt builders split out: `daily_prompt`, `facts_prompt`), `pam/chat.py`, `pam/llm.py` (usage logging), `pam/cli.py` (`pam usage`), `README.md`, `pyproject.toml` (`jax>=0.12.1`), `.env.example`, `.gitignore` (`bench-results/`).

### Commands
```bash
uv sync                                   # adds jax 0.12.1, jaxlib, ml-dtypes, opt-einsum, scipy
uv run python -c "import jax; print(jax.__version__, jax.devices())"   # 0.12.1 [CpuDevice(id=0)]
psql -d pam -f db/005_llm_usage.sql
uv run pytest -q tests/test_compress.py tests/test_chat.py tests/test_memory.py tests/test_agent.py
uv run python scripts/token_bench.py              # run 1: everything
uv run python scripts/token_bench.py --chat 0     # run 2: background jobs, chat trimming off
uv run pam usage --days 7
```

## 5. Results

### Run 1: everything trimmed (qwen3.8:27b, 8 min)
| Job | Samples | Avg prompt tokens before → after | Change | Prompt time before → after |
|---|---|---|---|---|
| Judge | 16 | 943 → 593 | −37% | 2.1 s → 1.3 s |
| Session summary | 10 | 625 → 429 | −31% | 1.4 s → 0.9 s |
| Daily note | 3 | 719 → 718 | 0% | 1.6 s → 1.6 s |
| Facts | 1 | 1,448 → 1,450 | 0% | 3.3 s → 3.3 s |
| **Chat** | 5 | 5,590 → 6,877 | **+23%** | 10.4 s → 13.2 s |

Judge decisions matched in 16 of 16 replays.

### What didn't work: chat
Trimming chat made it *more* expensive. On two of five questions the agent made about twice as many tool calls with trimming on (8 vs 4 on a Postgres question, 4 vs 2 on a "what did I change in PAM" question). My best explanation: with shorter snippets the agent sees less per search, so it searches and reads again. Each extra step re-sends the whole conversation, which wipes out the per-result savings. Five questions asked once each is too few to prove this, but the direction was clear enough to switch chat trimming off by default.

The lesson for agent loops: **cutting the size of tool results can increase total tokens** if it makes the agent take more steps. Measure total tokens per answered question, not per call.

### Run 2: background jobs only, chat trimming off (5 min)
| Job | Samples | Avg prompt tokens before → after | Change | Prompt time |
|---|---|---|---|---|
| Judge | 16 | 993 → 598 | −40% | 2.1 s → 1.3 s |
| Session summary | 10 | 624 → 428 | −31% | 1.4 s → 1.0 s |
| Daily note | 3 | 718 → 719 | 0% | 1.6 s → 1.6 s |
| Facts | 1 | 1,450 → 1,450 | 0% | 3.4 s → 3.5 s |

- Judge decisions: 15 of 16 matched (17 of 18 across both runs). The miss: a pair the untrimmed judge scored 0.10 (no alert) and the trimmed judge scored 0.85 (pop-up).
- Daily notes and facts: nothing to trim yet (8 facts, and fact trimming starts above 40; sessions rarely repeat).
- Quality of session summaries: mostly equivalent. One busy 12-event block (2,149 → 1,304 tokens) lost a detail: the trimmed summary missed a code check that the full one mentioned.

### Cost math (run 2)
Per-day volumes from the last 5.4 days of data: judge 18.4 calls, sessions 5.9, daily 0.6, facts 0.1. Chat is excluded because it's unchanged.

Monthly = average tokens per call × calls per day × 30:
- Prompt tokens: **676,327 → 423,603 per month (252,725 fewer, −37%)**
- Model time on the Mac: 0.9 h → 0.7 h per month
- Same traffic on a cloud model (input + output tokens at list prices, no caching):

| Model | Before / month | After / month | Saved / year |
|---|---|---|---|
| Claude Haiku 5.5 | $0.10 | $0.07 | $0.32 |
| Claude Sonnet 5.5 | $2.01 | $1.48 | $6.45 |
| Claude Opus 5.5 | $4.03 | $2.95 | $12.90 |

The dollar amounts are small because one person's PAM prompts are small. The percentage is what carries over: about a third off the background jobs, at no model cost and with almost the same decisions.

## 6. Honest assessment of JAX here
- **It worked and was pleasant**: NumPy-style code, `jit` + `fori_loop` gave compiled greedy selection loops, and it ran on the Mac's CPU with no setup beyond `uv add jax`.
- **It isn't strictly necessary**: at these sizes (≤ 64 items, 4,096-d sparse vectors) plain NumPy would be about as fast. JAX adds roughly 100 MB of dependencies (jaxlib, scipy) and a small compile cost on first use per size.
- **Where JAX would pay off more**: (a) training a small model with `jax.grad`, for example a learned gate that predicts the judge's verdict from cheap features and skips the LLM call when it's confident, which saves whole calls instead of trimming them; (b) much larger batches (re-ranking thousands of memories) or a GPU/TPU.
- **One real bug found by tests**: pgvector returns its own `Vector` type, not a NumPy array, so `len()` failed in `dedup`. It was fixed with an `as_array()` helper.

## 7. Next ideas
1. A learned "skip the judge" gate trained with `jax.grad` on past verdicts and 👍/👎 (saves whole judge calls).
2. Re-test chat trimming with a larger question set, measuring total tokens per answered question, possibly trimming only `read_item` and not search snippets.
3. Reconsider the 0.95 dedup threshold and the 300-char event budget for very busy session blocks.
4. Re-run the benchmark when there are 40+ facts and longer daily notes.
