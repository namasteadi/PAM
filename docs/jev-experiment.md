# Can a "System One" decision model cut PAM's LLM tokens? (Jev / OpenJev)

A record of the experiment, written to be reused for a post. It follows the JAX experiment (branch `jax-token-saving`, `docs/jax-experiment.md`) and uses the same baseline and benchmark method, so the numbers compare directly.

Date: 11-12 Dec 2026. Branch: `jev-judge`, based on `main`. It's independent of the JAX branch and carries only the token log (`llm_usage`, `pam usage`) from that work.

**Result in short:** it depends entirely on the decision model.
- **TypeSafe's hosted Jev (jev-1.14.0) worked very well.** It ranked the 27B judge's 6 alerts above all 24 drops (AUC 1.00), got 10/10 hand-labelled pairs right, matched the 27B's decision on 29 of 30 pairs when deciding alone, and answered in ~0.15 s. As a gate at 0.30 it skipped half the 27B calls (**−48% judge tokens**) without losing an alert. Replacing the judge outright removes all 27B judge tokens for about $0.03 a month. The cost is privacy: page text goes to TypeSafe.
- **Open models through OpenJev on the laptop did not.** Qwen2.5 1.5B and 3B weren't calibrated for this question. Safe settings saved 0-7%, and aggressive ones lost most alerts.
- JAX trimming (−37%) stays the best *fully local* saving. Jev as a gate is the best saving overall, and the two can be combined.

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

### Two ways I ran it
PAM has been fully local, and the judge prompt is the text of the page I'm on plus one past page, so I tried a local option first. On 11 Dec I used **[OpenJev](https://github.com/GitHub30/OpenJev)**, a community project (MIT, unaffiliated with TypeSafe). It serves any Hugging Face instruct model behind the same `POST /v1/systemone` API. It answers by scoring the allowed labels (Yes/No, option numbers) from a single forward pass instead of generating text, so PAM's Jev client works with it unchanged, pointed at `localhost`. I read its code before installing: no telemetry and no install hooks. It listens on all network interfaces by default, so I bound it to `127.0.0.1`.

Other options I looked at:
- TypeSafe's [system-one-adapter](https://github.com/typesafe-ai/system-one-adapter-python) sends Jev-style questions to an ordinary chat LLM. Behind Ollama it's the same model with the same tokens, so it saves nothing.
- [open-alternative-jev](https://github.com/ikermoel/open-alternative-jev) is the same idea as a library. It reports beating Jev 1.13 on a community benchmark with a stock Qwen 27B, but it's tested on NVIDIA GPUs and has no Jev-compatible server.
- [Jeff](https://github.com/firelex/jeff) is an open 0.8B decision model that runs on Apple silicon, but only for ready-made narrow functions. PAM's question would need a trained adapter.

After the local models fell short, on 12 Dec I ran the same benchmark once against **TypeSafe's hosted Jev** (key from the early-access console). It sent the 30 replayed judge prompts plus the 10 synthetic pairs, twice, about 78k input tokens in all. PAM itself keeps Jev off.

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

# Hosted Jev (key from console.typesafe.ai, kept outside the repo, chmod 600)
PAM_TYPESAFE_API_KEY_FILE=~/…/typesafe-api-key \
  uv run python scripts/jev_bench.py --send --judge 30 --out bench-results/typesafe
```
Note: OpenJev defaults to the CPU. On Apple silicon, pass `--device mps --dtype float16`.

## 5. Results

### 5a. Local OpenJev (11 Dec)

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

### 5b. Hosted Jev, jev-1.14.0 (12 Dec)

Same script, same 30 most recent judge decisions (6 alerts, 24 drops in the 27B arm) and 10 labelled pairs, with `PAM_JEV_URL` pointing at `api.typesafe.ai`. It ran twice, with and without the true/false criteria in the question. All 80 Jev calls and all 27B calls succeeded.

| | 27B judge | Jev, with criteria | Jev, no criteria |
|---|---|---|---|
| Time per call | 3.8-4.2 s | 0.15 s (median 144 ms, max 211 ms) | 0.15 s (max 248 ms) |
| Prompt tokens per call | 1,006 in / 59 out | ~1,200 in (424-1,626), output free | ~1,130 in |
| Labelled pairs correct | 10/10 | **10/10** | 9/10 |
| Same decision as the 27B, deciding alone | — | **29/30** | 22/30 |
| AUC vs the 27B's alert-or-drop (30 real pairs) | — | **1.00** | 0.94 |
| Probabilities on real pairs | — | 0.08-0.86, median 0.28 | 0.15-0.60, median 0.34 |

With criteria, the 6 alerts scored 0.53-0.86 and the 24 drops 0.08-0.47: a clean gap. On the labelled pairs, useful ones scored 0.66-0.94 and not-useful ones 0.01-0.11. Unlike the small open models, the true/false criteria *helped* Jev. Without them its probabilities bunched up and two drops scored above the lowest alerts.

Note that Jev counts more input tokens than Ollama for the same text (~1,200 vs ~1,000), because of a different tokenizer and the question text.

**Gate mode, with criteria** (gate values fixed in the script beforehand; 0.30 is the best of those):
| Gate | 27B calls skipped | 27B prompt tokens per call | Saved | Alerts lost (of 6) |
|---|---|---|---|---|
| 0.10 | 1/30 | 963 | −4% | 0 |
| 0.15 (default) | 7/30 | 813 | −19% | 0 |
| 0.20 | 9/30 | 745 | −26% | 0 |
| **0.30** | **15/30** | **528** | **−48%** | **0** |

Without criteria, gate 0.30 skipped only 9/30 (−31%), also with no alerts lost.

Against the decisions stored when they were first made (7 alerts, because the 27B changed its mind on one pair at replay time), Jev's AUC was 0.94 with criteria and 0.89 without. None of the 30 had a 👍/👎 from me, so there's no comparison with my own ratings yet.

## 6. Cost math

The baseline 27B judge at my pace is about **510-590k prompt tokens a month and 0.6-0.7 h of model time** (17.0 calls a day in the 12 Dec run, 19.9 in the 11 Dec run). Priced as cloud traffic at the same list prices as the JAX write-up, that's about $0.07 a month on Claude Haiku 5.5, $1.32 on Sonnet 5.5 and $2.64 on Opus 5.5 (12 Dec numbers).

| Option | 27B judge tokens saved | Alerts kept | Extra cost / month | Data leaves the Mac |
|---|---|---|---|---|
| JAX trimming (JAX experiment) | −37% | 17 of 18 decisions identical | none | no |
| OpenJev 1.5B gate (with criteria) | 0% | all | small model on the Mac | no |
| OpenJev 1.5B gate 0.40 (no criteria, post hoc) | −7% | all | small model on the Mac | no |
| OpenJev 3B gate 0.15 | −88% | 1 of 6 (unusable) | small model on the Mac | no |
| Hosted Jev gate 0.15 | −19% | all 6 | $0.026 | yes |
| **Hosted Jev gate 0.30** | **−48%** | **all 6** | **$0.026** | yes |
| Hosted Jev replaces the judge | −100% | 29/30 same decision | $0.026 | yes |

Hosted Jev reads ~610k input tokens a month at this pace: about **$0.026 a month** at $0.042 per million (output free). It's 25-30x faster per decision than the 27B, and the gate frees about 0.3 h a month of 27B time. In money terms, the 27B tokens it saves would be worth about $0.64 a month on Sonnet 5.5 or $1.27 on Opus 5.5. Small amounts, because one person's PAM is small. The percentage and the speed are what carry over.

The two savings stack: JAX trims what the 27B reads, and a Jev gate decides whether the 27B is asked at all. I didn't benchmark the combination, because the branches are separate.

## 7. What didn't work, and the honest assessment

- **Calibration is the whole game.** Hosted Jev and the small open models used the same API and the same question. Jev's probabilities separated alerts from drops cleanly. Qwen 1.5B and 3B collapsed to always-yes or always-no. That fits TypeSafe's claim that RLCD training is what makes a System One model useful.
- **Small open models aren't calibrated judges out of the box.** The "System One" scoring trick (read once, read the Yes/No probability) is fast and can't return a malformed answer, but a 1.5B or 3B instruct model doesn't produce probabilities you can threshold for a subtle question like "is this the same specific work?". Jev's selling point is calibration training (RLCD), which these models don't have.
- **Prompt wording swings small models a lot.** Adding true/false criteria flipped the 1.5B to always-yes and the 3B to always-no. A 27B barely notices this kind of change.
- **"Fewer tokens" needs a definition.** A gate doesn't reduce tokens read. It moves them to a smaller, faster model. It counts as a saving only for the expensive model, and only when the gate skips its calls without losing alerts.
- **The sample is small:** 30 real decisions with 6 alerts, and 10 labelled pairs. That's enough to reject the 3B gate and to show Jev is promising, but a perfect AUC on 6 alerts isn't proof. Jev was also measured against the 27B's choices, not against what I actually find useful.
- **Privacy is a real trade-off, not a footnote.** The best result needs page text sent to a third party on every alert decision. For a personal memory agent, that's a product decision, not a benchmark one.
- **Not tested:** Jev in live use over days, a 7B+ model through OpenJev (I stopped at small models, which are the point of a gate), and OpenJev's calibration tools (`openjev calibrate` for temperature, plus LoRA training with a proper scoring rule).

## 8. Next ideas
1. **Try hosted Jev as a live gate** (`PAM_JEV=gate`, `PAM_JEV_GATE=0.3`) for a week. Every 27B judge call still logs its verdict, so `pam usage` and the `suggestions` table will show how many calls were skipped, and my 👍/👎 will show whether any good alerts went missing. Only do this if I'm comfortable sending page text to TypeSafe.
2. **Combine with JAX:** trimmed prompts to both Jev and the 27B, for fewer Jev tokens too.
3. **Calibrate a local model to match Jev:** use Jev's probabilities plus the 27B's verdicts and my 👍/👎 as labels, fit OpenJev's temperature or train a small LoRA on a 1.5-3B model, and see how close a fully local gate gets.
4. Re-run with more alerts (and more rated ones) before trusting any gate above 0.3.
