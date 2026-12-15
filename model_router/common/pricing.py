"""Cost in USD from token usage and the price table in config (USD per 1M tokens)."""
from __future__ import annotations

from model_router.common.config import PriceEntry, RouterConfig
from model_router.common.schemas import Cost, Usage


def _match(name: str | None, prices: dict[str, PriceEntry]) -> tuple[str, PriceEntry] | None:
    """Exact match, then the longest price key that name starts with."""
    if not name:
        return None
    if name in prices:
        return name, prices[name]
    prefixes = [k for k in prices if name.startswith(k)]
    if prefixes:
        best = max(prefixes, key=len)
        return best, prices[best]
    return None


def find_price(cfg: RouterConfig, deployment: str, reported_model: str | None = None) -> tuple[str, PriceEntry] | None:
    """Lookup order: the model the response reports, the deployments map, the deployment name."""
    for name in (reported_model, cfg.deployments.get(deployment), deployment):
        found = _match(name, cfg.prices)
        if found:
            return found
    return None


def compute_cost(usage: Usage, cfg: RouterConfig, deployment: str, reported_model: str | None = None) -> Cost:
    found = find_price(cfg, deployment, reported_model)
    if not found:
        return Cost(usd=None, note=f"no price for {reported_model or deployment}")
    _, p = found
    cached_price = p.cached if p.cached is not None else p.input
    write_price = p.cache_write if p.cache_write is not None else p.input
    fresh = max(usage.input_tokens - usage.cached_tokens - usage.cache_write_tokens, 0)
    input_usd = (fresh * p.input + usage.cached_tokens * cached_price + usage.cache_write_tokens * write_price) / 1e6
    output_usd = usage.output_tokens * p.output / 1e6
    return Cost(usd=round(input_usd + output_usd, 6), input_usd=round(input_usd, 6),
                output_usd=round(output_usd, 6))
