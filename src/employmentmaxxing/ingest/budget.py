"""Per-source call budgets (FR-204): an in-memory counter loaded from and saved to `source_budget`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from employmentmaxxing.db.models import SourceBudget
from employmentmaxxing.errors import BudgetExhausted

DAY, MONTH = "day", "month"


@dataclass
class Budget:
    """Calls allowed per UTC day and month. `None` limits mean unlimited."""

    source: str
    per_day: int | None = None
    per_month: int | None = None
    used_day: int = 0
    used_month: int = 0

    def spend(self, calls: int = 1) -> None:
        """Count `calls` against the budget, or raise BudgetExhausted without counting them."""
        if self.per_day is not None and self.used_day + calls > self.per_day:
            raise BudgetExhausted(f"{self.source}: daily budget of {self.per_day} calls is spent")
        if self.per_month is not None and self.used_month + calls > self.per_month:
            raise BudgetExhausted(f"{self.source}: monthly budget of {self.per_month} calls is spent")
        self.used_day += calls
        self.used_month += calls

    @property
    def remaining_day(self) -> int | None:
        """Calls left today, or None when there's no daily cap."""
        return None if self.per_day is None else max(self.per_day - self.used_day, 0)

    @property
    def remaining_month(self) -> int | None:
        """Calls left this month, or None when there's no monthly cap."""
        return None if self.per_month is None else max(self.per_month - self.used_month, 0)


def period_start(period: str, now: datetime) -> datetime:
    """Start of the UTC day or month containing `now`."""
    current = now.astimezone(UTC)
    if period == DAY:
        return current.replace(hour=0, minute=0, second=0, microsecond=0)
    return current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def load_budget(
    session: Session, source: str, *, per_day: int | None, per_month: int | None, now: datetime
) -> Budget:
    """Load today's and this month's usage; a stored row from an earlier period counts as zero."""
    budget = Budget(source=source, per_day=per_day, per_month=per_month)
    for period in (DAY, MONTH):
        row = session.get(SourceBudget, (source, period))
        if row is not None and row.period_start == period_start(period, now):
            if period == DAY:
                budget.used_day = row.calls_used
            else:
                budget.used_month = row.calls_used
    return budget


def save_budget(session: Session, budget: Budget, now: datetime) -> None:
    """Persist usage for the current day and month (caller commits)."""
    for period, used in ((DAY, budget.used_day), (MONTH, budget.used_month)):
        start = period_start(period, now)
        row = session.get(SourceBudget, (budget.source, period))
        if row is None:
            session.add(
                SourceBudget(source=budget.source, period=period, period_start=start, calls_used=used)
            )
        else:
            row.period_start = start
            row.calls_used = used
