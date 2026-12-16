"""What a Claude call costs, from the usage the API reports (D-094, AT-AGENT-07).

Prices are US dollars per million tokens (Anthropic's list, November 2026). Thinking is billed as
output. A cache write costs 1.25 times the input price (the 5-minute cache). A model missing from
the table is priced at the most expensive row, so a surprise can only raise the estimate. The
Anthropic Console's bill is the real figure; this is the app's guard against overspending.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens."""

    input: float
    output: float
    cache_write: float
    cache_read: float


PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(4.0, 20.0, 5.0, 0.20),
    "claude-sonnet-5-5": Price(2.0, 10.0, 2.5, 0.10),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.125, 0.01),
    # Where a declined request can be retried (server-side fallbacks).
    "claude-opus-5": Price(5.0, 25.0, 6.25, 0.50),
    "claude-opus-4-8": Price(5.0, 25.0, 6.25, 0.50),
    "claude-sonnet-5": Price(2.0, 10.0, 2.5, 0.20),
}
HIGHEST = Price(
    max(p.input for p in PRICES.values()),
    max(p.output for p in PRICES.values()),
    max(p.cache_write for p in PRICES.values()),
    max(p.cache_read for p in PRICES.values()),
)

# The models the user can choose in Settings, cheapest last.
MODELS: dict[str, str] = {
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-haiku-5-5": "Claude Haiku 5.5",
}
DEFAULT_MODEL = "claude-opus-5-5"


def price_for(model: str | None) -> Price:
    """The model's prices, or the highest prices for a model the table doesn't know."""
    return PRICES.get(model or "", HIGHEST)


@dataclass
class Usage:
    """Tokens and cost of one or more calls. Cost is in millionths of a dollar, rounded up."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_micro_usd: int = 0

    def add(self, other: Usage) -> None:
        """Add another call's usage to this one."""
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_write_tokens += other.cache_write_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cost_micro_usd += other.cost_micro_usd


def _tokens(source: Any, name: str) -> int:
    value = getattr(source, name, None)
    return value if isinstance(value, int) and value > 0 else 0


def _priced(source: Any, model: str | None) -> Usage:
    price = price_for(model)
    usage = Usage(
        _tokens(source, "input_tokens"),
        _tokens(source, "output_tokens"),
        _tokens(source, "cache_creation_input_tokens"),
        _tokens(source, "cache_read_input_tokens"),
    )
    dollars_per_million = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_write_tokens * price.cache_write
        + usage.cache_read_tokens * price.cache_read
    )
    usage.cost_micro_usd = math.ceil(dollars_per_million)  # tokens x $/M = micro-dollars
    return usage


def call_usage(response: Any) -> Usage:
    """Price one API response. With `usage.iterations` (a declined attempt and its fallback, for
    example), each attempt is priced at the model that ran it; otherwise the top-level usage is
    priced at `response.model`."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return Usage()
    iterations = getattr(usage, "iterations", None) or []
    if not iterations:
        return _priced(usage, getattr(response, "model", None))
    total = Usage()
    for attempt in iterations:
        total.add(_priced(attempt, getattr(attempt, "model", None) or getattr(response, "model", None)))
    return total


def worst_case_micro_usd(model: str, input_tokens: int, max_output_tokens: int) -> int:
    """The most one call could cost: every input token at the cache-write rate (the dearest input
    rate) plus the whole output allowance."""
    price = price_for(model)
    return math.ceil(input_tokens * max(price.input, price.cache_write) + max_output_tokens * price.output)


def dollars(micro_usd: int) -> str:
    """Micro-dollars as "$0.42" (always rounded up to the cent, never down)."""
    cents = math.ceil(micro_usd / 10_000)
    return f"${cents // 100}.{cents % 100:02d}"
