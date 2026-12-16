"""The board finder's run log and monthly spend, in the `agent_run` table (D-094, AT-AGENT-07).

A run's row is written when it starts and updated after every model call, so money spent by a
run that crashes or is stopped still counts toward the month. Months are UTC calendar months,
like the source budgets.
"""

from __future__ import annotations

from sqlalchemy import func, select, update

from employmentmaxxing.agent.pricing import Usage
from employmentmaxxing.db.models import AgentRun
from employmentmaxxing.ingest.budget import MONTH, period_start
from employmentmaxxing.runtime import AppContext

URL_CHARS = 500


def month_spent_micro_usd(ctx: AppContext) -> int:
    """What the board finder has cost so far this UTC month, in millionths of a dollar."""
    since = period_start(MONTH, ctx.clock.now())
    with ctx.session_factory() as session:
        total = session.scalar(
            select(func.coalesce(func.sum(AgentRun.cost_micro_usd), 0)).where(AgentRun.started_at >= since)
        )
    return int(total or 0)


def start_run(ctx: AppContext, start_url: str, model: str) -> int:
    """Record a new run; returns its id."""
    with ctx.session_factory() as session, session.begin():
        run = AgentRun(
            started_at=ctx.clock.now(),
            start_url=start_url[:URL_CHARS],
            model=model,
            outcome="running",
            calls=0,
            input_tokens=0,
            output_tokens=0,
            cache_write_tokens=0,
            cache_read_tokens=0,
            cost_micro_usd=0,
        )
        session.add(run)
        session.flush()
        return run.id


def record_usage(ctx: AppContext, run_id: int, usage: Usage, calls: int) -> None:
    """Save a run's totals so far (called after every model call)."""
    with ctx.session_factory() as session, session.begin():
        session.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(
                calls=calls,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_write_tokens=usage.cache_write_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cost_micro_usd=usage.cost_micro_usd,
            )
        )


def finish_run(ctx: AppContext, run_id: int, outcome: str, board_url: str | None) -> None:
    """Record how a run ended."""
    with ctx.session_factory() as session, session.begin():
        session.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(
                outcome=outcome[:16],
                finished_at=ctx.clock.now(),
                board_url=board_url[:URL_CHARS] if board_url else None,
            )
        )
