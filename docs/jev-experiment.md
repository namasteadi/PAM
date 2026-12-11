# Can a "System One" decision model cut PAM's LLM tokens? (Jev / OpenJev)

A record of the experiment, written to be reused for a post. It follows the JAX experiment (branch `jax-token-saving`, `docs/jax-experiment.md`) and uses the same baseline and benchmark method, so the numbers compare directly.

Date: 11 Dec 2026. Branch: `jev-judge`, based on `main`. It's independent of the JAX branch and carries only the token log (`llm_usage`, `pam usage`) from that work.

**Result in one line:** the idea works mechanically. A local decision model answers in 0.2-0.8 s with no output tokens, compared with about 4 s for the 27B judge. But the small open models I could run (Qwen2.5 1.5B and 3B through OpenJev) weren't good enough judges to replace or gate PAM's alert decisions. The useful settings saved 0-7% of judge tokens, and the aggressive ones lost most of the real alerts. JAX trimming (−37% judge tokens, same decision in 17 of 18) remains the better saving. This is a negative result, with a clear next step.

## 1. The question

PAM (Personal Assistant Memory) is a local-first agent on my Mac. It captures what I read and change, summarises it in layers, alerts me when I return to work I've done before, and answers questions in Slack. Every step prompts a local LLM (Ollama, `qwen3.8:27b`).

The JAX experiment made prompts smaller. This one asks a different question: **can some LLM calls be skipped, by asking a model built for fast typed decisions first?**

## 2. What Jev is

[Jev](https://typesafe.ai/blog/introducing-system-one-models-and-jev) (TypeSafe, early access since Oct 2026) is what TypeSafe calls a **System One model**: fast, intuitive decisions instead of slow, written reasoning.
- **Input:** a `state` (text, JSON or a list) and typed questions: `noul` (yes/no → probability), `choice` (pick a label → probabilities and confidence), `score` (a level on a scale), `box` (image region).
- **Output:** typed answers only, never free text. It can't produce an invalid answer, but it can produce a valid wrong one.
- **Training:** "Reinforcement Learning for Calibrated Decisions" (RLCD), which optimises for calibrated probabilities. It answers all questions in parallel instead of token by token.
- **Vendor claims:** 70-500 ms end to end. $0.042 per million input tokens, and output is free. A 32k-token context. Independent reports put typical speed-ups nearer 7x than the 194x headline.
- **Access: hosted API only.** There are no published weights and no self-hosted version. Using it means sending prompts to TypeSafe.

### Why I didn't use the real Jev
PAM has been fully local, and the judge prompt is the text of the page I'm on plus one past page. I didn't want to send that to a third-party API. Instead I used **[OpenJev](https://github.com/GitHub30/OpenJev)**, a community project (MIT, unaffiliated with TypeSafe). It serves any Hugging Face instruct model behind the same `POST /v1/systemone` API. It answers by scoring the allowed labels (Yes/No, option numbers) from a single forward pass instead of generating text, so PAM's Jev client works with it unchanged, pointed at `localhost`. I read its code before installing: no telemetry and no install hooks. It listens on all network interfaces by default, so I bound it to `127.0.0.1`.

Other options I looked at:
- TypeSafe's [system-one-adapter](https://github.com/typesafe-ai/system-one-adapter-python) sends Jev-style questions to an ordinary chat LLM. Behind Ollama it's the same model with the same tokens, so it saves nothing.
- [open-alternative-jev](https://github.com/ikermoel/open-alternative-jev) is the same idea as a library. It reports beating Jev 1.13 on a community benchmark with a stock Qwen 27B, but it's tested on NVIDIA GPUs and has no Jev-compatible server.
- [Jeff](https://github.com/firelex/jeff) is an open 0.8B decision model that runs on Apple silicon, but only for ready-made narrow functions. PAM's question would need a trained adapter.

So this experiment tests **the System One idea with open models on a laptop**, not TypeSafe's model. Jev itself may do better (see section 7).

## 3. Where a decision model fits in PAM

| PAM step | What it outputs | Decision model? |
|---|---|---|
| Alert judge ("would this past item help now?") | useful yes/no, a 0-1 score, a one-line reason | **Yes** for the decision and the score. Not for the reason. |
| 10-minute session summary, daily note, weekly facts | written text | No |
| Chat agent | tool calls and written answers | No |

Only one job fits, but it's the largest background job: about 20 judge calls a day at about 990 prompt tokens each, roughly 590k tokens a month.

The one-line reason is what the pop-up says, so there are two ways to use a decision model:
- **Gate:** it answers first. A clear "no" (probability below a gate value) is dropped without calling the 27B. Anything else goes to the 27B judge, which also writes the reason.
- **Replace:** it decides every pair, and the pop-up uses a template: "You looked at "<title>" on <date>."

## 4. What I built

- **`pam/jev.py`:** one `noul` question, written from the 27B judge's system prompt, with `criteria` for true ("same specific task, problem, tool or topic") and false ("only generic overlap, or adds nothing"). The `state` is exactly the judge's prompt (`NOW: … --- PAST: …`), so both models read the same text. It's a plain `httpx` call with no SDK dependency. Token counts from `usage` go to `llm_usage`. Any error falls back to the 27B judge.
- **`pam/judge.py`:** `judge()` routes by `PAM_JEV=off|gate|replace` (default `off`). `local()` is the old judge, and `from_jev()` turns a probability into a verdict (useful = p ≥ 0.5, score = p, template reason). The rest of the agent loop, including thresholds and self-tuning from 👍/👎, is unchanged.
- **Settings:** `PAM_JEV`, `PAM_JEV_URL` (TypeSafe or a local OpenJev), `PAM_TYPESAFE_API_KEY[_FILE]`, `PAM_JEV_GATE` (0.15), `PAM_JEV_MODEL`, `PAM_JEV_TIMEOUT`, `PAM_JEV_PRICE_PER_M`.
- **Token log:** `db/005_llm_usage.sql`, `pam/usage.py` and `pam usage`, carried over from the JAX work so both experiments are measured the same way.
- **`scripts/jev_bench.py`:** replays the last 30 judge decisions from my real memory plus the 10 hand-labelled pairs from `eval_judge.py`. Each pair goes through the 27B judge (the baseline, untrimmed, as in the JAX benchmark) and the decision model. Gate mode is computed from both for gate values 0.05-0.30, with no extra calls. 27B prompts get a unique tag so Ollama's prefix cache can't hide tokens. The script reports agreement with the 27B's decision (drop / digest / pop-up), accuracy on the labelled pairs, and a monthly projection from the real call rate. It needs `--send`, because it sends prompts to whatever `PAM_JEV_URL` points at, and it writes nothing to memory.
- **`tests/test_jev.py`:** 7 tests with a fake HTTP transport. The full suite (42 tests) passes.

### Commands
```bash
# OpenJev, in its own folder and venv
git clone https://github.com/GitHub30/OpenJev && cd OpenJev
uv venv && uv pip install -e ".[hf,server]"
openjev serve -m Qwen/Qwen2.5-1.5B-Instruct --host 127.0.0.1 --port 8000 --device mps --dtype float16

# PAM, the jev-judge branch in a separate worktree (the running server stays on its own branch)
git worktree add ../PAM-jev jev-judge && cd ../PAM-jev && uv sync
uv run pytest -q tests/test_jev.py tests/test_agent.py
PAM_JEV_URL=http://127.0.0.1:8000/v1/systemone PAM_TYPESAFE_API_KEY=local PAM_JEV_PRICE_PER_M=0 \
  uv run python scripts/jev_bench.py --send --judge 30
```
Note: OpenJev defaults to the CPU. On Apple silicon, pass `--device mps --dtype float16`.

## 5. Results

Setup: MacBook Pro (Apple silicon, ~46 GB RAM). The 27B judge ran in Ollama, and OpenJev ran on MPS in float16. Each run used 30 replayed decisions from my memory, 6 of which the 27B turned into alerts (pop-up or digest), plus 10 hand-labelled pairs. Each benchmark took about 3 minutes.

### Speed and tokens per judge call
| Judge | Prompt tokens in / out | Time per call | Model load |
|---|---|---|---|
| 27B in Ollama (baseline) | 991 / 60 | 4.1-4.2 s | already loaded |
| OpenJev + Qwen2.5-1.5B | 941 / 0 | 0.18-0.42 s | 6-8 s |
| OpenJev + Qwen2.5-3B | 941 / 0 | 0.83 s | 15 s |

A decision model doesn't read fewer tokens: it reads the same prompt (941 vs 991, the difference being tokenizer and system prompt). It saves the 60 output tokens and, above all, time, because the model is roughly 10-20x smaller. **It only saves 27B tokens when it lets PAM skip a 27B call.**

### Decision quality
| Decision model | Labelled pairs correct (27B: 10/10) | Probabilities on the 30 real pairs | Same decision as the 27B, deciding alone |
|---|---|---|---|
| 1.5B, question with criteria | 6/10 | 0.89-0.99 ("yes" to everything) | 6/30 |
| 3B, question with criteria | 4/10 | median 0.00, max 0.53 ("no" to almost everything) | 23/30 (mostly by dropping) |
| 1.5B, no criteria | 8/10 | 0.34-0.91, median 0.62 | 13/30 at 0.5 |
| 3B, no criteria | worse | | lost all 6 alerts |

The small models were badly calibrated for this question, and the true/false criteria text pushed them in opposite directions. The 1.5B became sure of "yes" and the 3B sure of "no". Without criteria the 1.5B ranked pairs reasonably (AUC 0.78 on real pairs, 0.75 on labelled pairs; 0.5 is chance), but alerts (0.50-0.83) and drops (0.34-0.91) overlapped heavily.

### Gate mode (the realistic use)
| Setup | 27B calls skipped | 27B prompt tokens saved | Alerts lost (of 6) |
|---|---|---|---|
| 1.5B with criteria, any gate 0.05-0.30 | 0/30 | 0% | 0 |
| 3B with criteria, gate 0.05 | 22/30 | 67% | 4 |
| 3B with criteria, gate 0.15 (default) | 27/30 | 88% | 5 |
| 1.5B no criteria, gate 0.40* | 3/30 | 7% | 0 |
| 1.5B no criteria, gate 0.50* | 7/30 | 18% | 0 (but 1 of 6 useful labelled pairs lost) |

\* These gates were picked after seeing the scores, so they flatter the result.

## 6. Cost math

The baseline 27B judge at my pace (19.9 calls a day over the last 5.8 days) is **591,777 prompt tokens a month and 0.70 h of model time**. Priced as cloud traffic at the same list prices as the JAX write-up, that's $0.08 a month on Claude Haiku 5.5, $1.54 on Sonnet 5.5 and $3.08 on Opus 5.5.

| Option | 27B prompt tokens / month | Saved | Alerts kept |
|---|---|---|---|
| Baseline | 591,777 | — | all |
| **JAX trimming (from the JAX experiment)** | **~370,000** | **−37%** | 17 of 18 decisions identical |
| OpenJev 1.5B gate (with criteria) | 591,777 | 0% | all |
| OpenJev 1.5B gate 0.40 (no criteria, post hoc) | ~550,000 | −7% | all |
| OpenJev 3B gate 0.15 | 70,910 | −88% | 1 of 6 (unusable) |

For reference, hosted Jev would bill the decision model's ~562k input tokens a month at $0.042 per million: about **$0.02 a month**. Money was never the issue here. Quality and privacy were.

## 7. What didn't work, and the honest assessment

- **Small open models aren't calibrated judges out of the box.** The "System One" scoring trick (read once, read the Yes/No probability) is fast and can't return a malformed answer, but a 1.5B or 3B instruct model doesn't produce probabilities you can threshold for a subtle question like "is this the same specific work?". Jev's selling point is calibration training (RLCD), which these models don't have.
- **Prompt wording swings small models a lot.** Adding true/false criteria flipped the 1.5B to always-yes and the 3B to always-no. A 27B barely notices this kind of change.
- **"Fewer tokens" needs a definition.** A gate doesn't reduce tokens read. It moves them to a smaller, faster model. It counts as a saving only for the expensive model, and only when the gate skips its calls without losing alerts.
- **The sample is small:** 30 real decisions with 6 alerts, and 10 labelled pairs. That's enough to reject the 3B gate, but not enough to tune a gate precisely.
- **Not tested:** TypeSafe's actual Jev (privacy), a 7B+ model through OpenJev (I stopped at small models, which are the point of a gate), and OpenJev's calibration tools (`openjev calibrate` for temperature, plus LoRA training with a proper scoring rule).

## 8. Next ideas
1. **Calibrate on my own data:** use the 27B's past verdicts plus my 👍/👎 as labels, then fit OpenJev's temperature or train a small LoRA (`scripts/train_calibrated.py`) on a 1.5-3B model, and re-run the gate on held-out decisions. This is the closest open equivalent of what makes Jev work.
2. Try a 7B through OpenJev, which is still about 4x smaller than the judge, to see where calibration becomes usable.
3. If privacy allows, a one-off run against hosted Jev on the 10 synthetic labelled pairs only, to see how much the calibration training matters.
4. Keep JAX trimming as the default token saving. The two approaches combine: a trimmed prompt to a gate, then a trimmed prompt to the judge.
