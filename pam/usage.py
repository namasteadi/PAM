"""Count the tokens every model call uses, and price them.

The model runs locally, so tokens cost time and battery, not money. To make
savings concrete we also price them at cloud list prices: what the same
traffic would cost if PAM used a hosted model instead of Ollama.
"""

import logging
from dataclasses import dataclass

from pam import config

log = logging.getLogger("pam.usage")

# Anthropic API list prices, USD per million tokens (input, output), checked Dec 2026.
# Used only as a yardstick; PAM itself calls no paid API.
REFERENCE_PRICES = {
    "Claude Haiku 5.5": (0.10, 0.50),
    "Claude Sonnet 5.5": (2.00, 10.00),
    "Claude Opus 5.5": (4.00, 20.00),
}


@dataclass
class Call:
    prompt_tokens: int
    output_tokens: int
    prompt_ms: int
    total_ms: int


def from_response(resp) -> Call:
    """Read Ollama's counters off a chat response (missing fields count as 0)."""
    def g(name):
        return getattr(resp, name, None) or 0
    return Call(g("prompt_eval_count"), g("eval_count"),
                g("prompt_eval_duration") // 1_000_000, g("total_duration") // 1_000_000)


def record(kind: str, resp, model: str | None = None) -> Call:
    """Log one Ollama call's token counts to llm_usage. Never raises: counting must not break PAM."""
    return record_call(kind, model, from_response(resp))


def record_call(kind: str, model: str | None, call: Call, compressed: bool | None = None) -> Call:
    """Log one call's token counts (any model, e.g. Jev) to llm_usage. Never raises.

    compressed defaults to whether PAM_COMPRESS trims prompts of this kind; Jev passes False
    because it always gets the untrimmed judge prompt.
    """
    if not config.USAGE_LOG:
        return call
    if compressed is None:
        compressed = config.COMPRESS and (kind != "chat" or config.COMPRESS_CHAT)
    try:
        from pam import db

        with db.connect() as conn:
            conn.execute(
                "INSERT INTO llm_usage (kind, model, compressed, prompt_tokens, output_tokens, prompt_ms, total_ms) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (kind, model or config.CHAT_MODEL, compressed, call.prompt_tokens, call.output_tokens,
                 call.prompt_ms, call.total_ms),
            )
    except Exception as e:  # e.g. the table isn't created yet
        log.debug("usage not recorded: %s", e)
    return call


def dollars(prompt_tokens: float, output_tokens: float, model: str) -> float:
    pin, pout = REFERENCE_PRICES[model]
    return (prompt_tokens * pin + output_tokens * pout) / 1_000_000


def report(conn, days: float = 7) -> str:
    rows = conn.execute(
        """SELECT kind, compressed, count(*), sum(prompt_tokens), sum(output_tokens), sum(prompt_ms)
           FROM llm_usage WHERE at > now() - make_interval(secs => %s)
           GROUP BY kind, compressed ORDER BY kind, compressed""",
        (days * 86400,),
    ).fetchall()
    if not rows:
        return f"No model calls logged in the last {days:g} days."
    lines = [f"Model calls in the last {days:g} days",
             f"{'kind':8} {'compress':8} {'calls':>6} {'avg in':>8} {'avg out':>8} {'prefill s':>10}"]
    tot_in = tot_out = 0
    avg = {}
    for kind, comp, n, pin, pout, pms in rows:
        pin, pout, pms = pin or 0, pout or 0, pms or 0
        tot_in += pin
        tot_out += pout
        avg[(kind, comp)] = pin / n
        lines.append(f"{kind:8} {'on' if comp else 'off':8} {n:6d} {pin / n:8.0f} {pout / n:8.0f} {pms / 1000:10.1f}")
    lines.append(f"\nTotal: {tot_in:,} tokens in, {tot_out:,} out.")
    lines.append("If a cloud model had done this work: " + ", ".join(
        f"{m} ${dollars(tot_in, tot_out, m):.2f}" for m in REFERENCE_PRICES))
    both = [k for k, c in avg if c and (k, False) in avg]
    for kind in both:
        off, on = avg[(kind, False)], avg[(kind, True)]
        lines.append(f"{kind}: compression cut the average prompt from {off:.0f} to {on:.0f} tokens "
                     f"({1 - on / off:.0%} fewer).")
    return "\n".join(lines)
