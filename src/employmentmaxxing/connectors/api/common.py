"""Small helpers shared by the keyword API and feed connectors."""

from __future__ import annotations

from typing import Any

from employmentmaxxing.domain import SalaryOrigin
from employmentmaxxing.normalize.salary import parse_salary_text


def remote_place(region: str | None) -> str:
    """A remote board's region ("USA", "Worldwide", "") as a location string the parser reads."""
    text = (region or "").strip()
    return f"Remote - {text}" if text and text.lower() != "remote" else "Remote"


def number(value: Any) -> float | None:
    """A positive number, or None for missing, zero, booleans and junk."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def salary_from_text(text: str | None) -> dict[str, Any]:
    """NormalizedPosting salary fields from a free-text salary such as "$60k - $75k"."""
    info = parse_salary_text(text or "") if text else None
    if info is None:
        return {}
    return {
        "salary_min": info.min,
        "salary_max": info.max,
        "salary_currency": info.currency,
        "salary_period": info.period.value if info.period else None,
        "salary_origin": SalaryOrigin.PARSED,
    }


def structured_salary(low: Any, high: Any, currency: Any, period: Any) -> dict[str, Any]:
    """NormalizedPosting salary fields from a source's own salary fields (empty if none)."""
    low_n, high_n = number(low), number(high)
    if low_n is None and high_n is None:
        return {}
    return {
        "salary_min": low_n,
        "salary_max": high_n,
        "salary_currency": str(currency).upper() if currency else "USD",
        "salary_period": str(period) if period else None,
        "salary_origin": SalaryOrigin.STRUCTURED,
    }
