"""Money: per-call cost and run-cost estimates, in US dollars (OpenRouter's currency).

Prices come live from the provider's model list (GET /models: `pricing.prompt` and
`pricing.completion`, dollars per token). OpenRouter usually also reports the real cost of
each call in `usage.cost`; when it does, that figure is used instead of an estimate.
"""

from __future__ import annotations

from typing import Any

from .council_config import CouncilConfig, ModelRole

# Average size of one council call, measured on the first paid 6-round run (2026-12-21, 126
# answered calls: 15.5k prompt, 5.3k completion). Prompts grow each round as points pile up.
TYPICAL_PROMPT_TOKENS = 15_500
TYPICAL_COMPLETION_TOKENS = 5_500

Prices = dict[str, dict[str, tuple[float, float]]]  # provider -> model -> ($/prompt token, $/completion token)


def is_free_model(model: str) -> bool:
    return model.endswith(":free") or model in ("openrouter/free",)


def price_of(prices: Prices, provider: str, model: str) -> tuple[float, float] | None:
    if is_free_model(model):
        return (0.0, 0.0)
    return prices.get(provider, {}).get(model)


def call_cost(price: tuple[float, float] | None, prompt_tokens: int | None, completion_tokens: int | None) -> float | None:
    if price is None or prompt_tokens is None or completion_tokens is None:
        return None
    return prompt_tokens * price[0] + completion_tokens * price[1]


def spent_text(cost_usd: float, estimated_usd: float) -> str:
    """Money spent, in words that say how sure the figure is."""
    if estimated_usd <= 0:
        return f"${cost_usd:.4f}"
    return f"${cost_usd:.4f} at most (${estimated_usd:.4f} of it is the highest price of calls that never answered)"


def uses_paid_models(cfg: CouncilConfig) -> bool:
    """Can a run with this config cost money? Backups count, because a run may end up on them. So does web search."""
    return cfg.web_search.enabled or any(
        not is_free_model(model) for role in cfg.roles().values() for model, _, _ in role.chain())


def _typical(price: tuple[float, float] | None) -> float | None:
    return call_cost(price, TYPICAL_PROMPT_TOKENS, TYPICAL_COMPLETION_TOKENS)


def estimate_run_cost(cfg: CouncilConfig, prices: Prices, est: dict[str, Any]) -> dict[str, Any]:
    """Expected dollars per round and per run, from the call estimate and live prices (primary models)."""
    unknown: list[str] = []

    def role_cost(role: ModelRole) -> float:
        c = _typical(price_of(prices, role.provider, role.model))
        if c is None:
            unknown.append(role.model)
            return 0.0
        return c

    seats = cfg.active_seats()
    seat_avg = sum(role_cost(s) for s in seats) / max(len(seats), 1)
    chair, res = role_cost(cfg.chairman), role_cost(cfg.researcher)

    def round_cost(r: dict[str, Any]) -> float:
        b = r["breakdown"]
        return (seat_avg * (b["critique"] + b["peer_review"] + b["challenges"])
                + chair * (b["framing"] + b["synthesis"] + b["second_look"])
                + res * (b["novelty_check"] + b["researcher"] + b["scope_check"]))

    r1, rn = round_cost(est["first_round"]), round_cost(est["later_round"])
    to_exhaust = r1 + rn * (est["min_rounds_to_exhaust"] - 1)
    max_rounds = r1 + rn * max(0, est["max_rounds"] - 1)
    return {
        "first_round_usd": round(r1, 4),
        "later_round_usd": round(rn, 4),
        "to_exhaustion_usd": round(to_exhaust, 4),
        "max_rounds_usd": round(max_rounds, 4),
        "cap_usd": cfg.budgets.max_cost_per_session_usd,
        "unknown_prices": sorted(set(unknown)),
        "assumption": f"~{TYPICAL_PROMPT_TOKENS:,} prompt + {TYPICAL_COMPLETION_TOKENS:,} completion tokens per call",
    }
