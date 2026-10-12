"""Model prices from `config/pricing.yaml` and per-call cost calculation."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import yaml

from app.config import get_settings


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens."""

    input: float
    output: float
    cache_write: float
    cache_read: float


@lru_cache
def _table() -> dict[str, Any]:
    with open(get_settings().config_path / "pricing.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def price_for(model: str) -> Price:
    """Price row for a model id (falls back to the expensive `default` row)."""
    t = _table()
    row = t["models"].get(model) or t["default"]
    return Price(**{k: float(row[k]) for k in ("input", "output", "cache_write", "cache_read")})


def cost_usd(
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_write_tokens: int = 0,
    cache_read_tokens: int = 0,
    web_searches: int = 0,
) -> float:
    """Dollar cost of one call."""
    p = price_for(model)
    tokens = (
        input_tokens * p.input
        + output_tokens * p.output
        + cache_write_tokens * p.cache_write
        + cache_read_tokens * p.cache_read
    ) / 1_000_000
    searches = web_searches * float(_table().get("server_tools", {}).get("web_search_per_1k", 10.0)) / 1000
    return round(tokens + searches, 6)


def known_models() -> set[str]:
    """Model ids with a price row (the only ones agents may be set to directly)."""
    return set(_table()["models"])
