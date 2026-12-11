# Using Jev, a decision model, to cut the tokens PAM sends to its LLM

A record of the experiment, written to be reused for a post. It follows the JAX experiment (on its own branch, `jax-token-saving`) and uses the same benchmark method, so the numbers compare directly.
Date: 11 Dec 2026. Branch: `jev-judge`, based on `main`. Independent of the JAX branch; it carries only the token log (`llm_usage`, `pam usage`) from that work, so results compare with the same baseline.

> **Status:** the code and benchmark are built and unit-tested. Sections 5-7 are filled in after the benchmark runs with a TypeSafe API key.

## 1. The question

PAM (Personal Assistant Memory) is a local-first agent on my Mac. It captures what I read and change, summarises it in layers, alerts me when I return to work I've done before, and answers questions in Slack. Every step prompts a local LLM (Ollama, `qwen3.8:27b`).

The JAX experiment made prompts smaller. This one asks a different question: **can some LLM calls be replaced by a model built for decisions, instead of trimmed?**

## 2. What Jev is

[Jev](https://typesafe.ai/blog/introducing-system-one-models-and-jev) (TypeSafe, early access since Oct 2026) is what TypeSafe calls a **System One model**: fast, intuitive decisions instead of slow, written reasoning.
- **Input:** a `state` (text, JSON, or a list) and one or more typed questions.
- **Question types:** `noul` (yes/no, answers with a probability 0-1), `choice` (pick one label, with probabilities per label and a confidence), `score` (a level on your scale), `box` (image region).
- **Output:** typed answers only, never free text. It can't produce invalid JSON or an out-of-range label, but it can still give a valid wrong answer.
- **Training:** "Reinforcement Learning for Calibrated Decisions" (RLCD), which optimises for calibrated probabilities. It samples all answers in parallel instead of token by token.
- **Speed and price (vendor claims):** 70-500 ms end to end. $0.042 per million input tokens, and output tokens are free. A 32k-token context.
- **Access:** hosted API only (`POST https://api.typesafe.ai/v1/systemone`, bearer key from console.typesafe.ai), Python SDK `typesafe-sdk`, no public weights.
- **Known weak spots (TypeSafe's own docs):** counting, arithmetic and date comparison, and accuracy on large noisy state. Independent reports put typical speed-ups nearer 7x than the 194x headline.

## 3. Where Jev fits in PAM, and where it doesn't

| PAM step | Output it needs | Jev? |
|---|---|---|
| Alert judge ("would this past item help now?") | useful yes/no, a 0-1 score, a one-line reason | **Yes** for the decision and the score. Not for the reason. |
| 10-minute session summary | written summary | No |
| Daily note, weekly facts | written text | No |
| Chat agent | tool calls and written answers | No |

Only one job fits, but it's the biggest background job: in the JAX benchmark the judge was about 550k of PAM's ~676k background prompt tokens a month (18.4 calls a day × ~990 tokens).

The reason line matters: it's what the pop-up says. So there are two ways to use Jev:
- **Gate:** Jev answers first. A clear "no" (probability below a gate value, 0.15 by default) is dropped without calling the local model. Anything else goes to the local judge, which also writes the reason. This saves whole LLM calls and leaves quality untouched for the alerts that are shown.
- **Replace:** Jev decides every pair, and the pop-up uses a template: "You looked at "<title>" on <date>."

**Trade-off up front:** PAM was fully local. With Jev on, the judge prompt (text from the current page and one past page) goes to TypeSafe's API.

## 4. What I built

### `pam/jev.py`
- One `noul` question, written from the local judge's system prompt, with `criteria` for true ("same specific task, problem, tool or topic") and false ("only generic overlap, or adds nothing").
- The `state` is exactly the judge's user prompt (`NOW: … --- PAST: …`), so both models see the same text.
- Plain `httpx` call, no SDK dependency. Reads `usage.input_tokens` from the response and logs it to `llm_usage` with model `jev-<version>`.
- Any error (network, HTTP status, unexpected answer) raises `JevError`, and the judge falls back to the local model.

### `pam/judge.py`
- `judge()` now routes by mode (`PAM_JEV=off|gate|replace`, default `off`). `local()` is the old judge. `from_jev()` turns a probability into a `Verdict` (useful = p ≥ 0.5, score = p, template reason).
- The rest of the agent loop (`decide()`, thresholds, self-tuning from 👍/👎) is unchanged: Jev's probability is used as the judge score against the same pop-up (0.8) and digest (0.5) thresholds.

### Settings
`PAM_JEV`, `PAM_TYPESAFE_API_KEY` or `PAM_TYPESAFE_API_KEY_FILE` (the key stays outside the repo), `PAM_JEV_GATE`, `PAM_JEV_MODEL` (`jev-latest`), `PAM_JEV_TIMEOUT`, `PAM_JEV_PRICE_PER_M`.

### Measuring: `scripts/jev_bench.py`
Same approach as `token_bench.py`, on my real memory:
- Replays the last N judge decisions from the `suggestions` table, plus the 10 hand-labelled pairs from `eval_judge.py`.
- Each pair runs through two arms: **local** (the original judge, untrimmed prompt) and **jev** (the same prompt). The baseline is the same as in the JAX benchmark.
- Gate mode is computed from those two arms for gate values 0.05-0.30, with no extra calls: Jev's answer, plus the local verdict only when p ≥ gate.
- Local prompts start with a unique tag so Ollama's prefix cache can't hide tokens, as in the JAX benchmark.
- Quality: agreement with the original judge's decision (drop / digest / pop-up), accuracy on the labelled pairs, and agreement with my 👍/👎 on rated alerts.
- Monthly projection from the real judge call rate, with local tokens priced at the same Anthropic list prices as the JAX write-up, and Jev at its actual price.
- It requires `--send`, because it sends page text to TypeSafe. It writes nothing to memory.

### Files
New: `pam/jev.py`, `scripts/jev_bench.py`, `tests/test_jev.py`, this write-up, plus the token log from the JAX work: `pam/usage.py` and `db/005_llm_usage.sql`.
Changed: `pam/judge.py`, `pam/config.py`, `pam/llm.py`, `pam/chat.py` and `pam/memory.py` (token log calls), `pam/cli.py` (`pam usage`), `.gitignore`, `.env.example`, `README.md` (section 9).
No new dependencies: `httpx` is already installed with `ollama`.

### Commands
```bash
git switch -c jev-judge main
uv run pytest -q tests/test_jev.py                      # 7 tests, no network
# key from https://console.typesafe.ai/keys, saved outside the repo; in .env:
#   PAM_TYPESAFE_API_KEY_FILE=~/…/typesafe-api-key
uv run python scripts/jev_bench.py --send --judge 30
```

## 5. Results

_Pending: benchmark run._

## 6. Cost math

_Pending._

## 7. What didn't work / honest assessment

_Pending._
