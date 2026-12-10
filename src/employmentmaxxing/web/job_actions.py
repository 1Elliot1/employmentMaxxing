"""The action bar under a job (Save, Mark applied, Dismiss, Open listing), FR-605/FR-902."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Posting, UserJobState
from employmentmaxxing.jobs import DISMISS_REASONS
from employmentmaxxing.tracker.service import application_for_job
from employmentmaxxing.web.cards import source_links


def actions_context(session: Session, job_id: int, where: str = "card") -> dict[str, Any]:
    """What `partials/job_actions.html` needs for one job. Cards also get the listing link."""
    row = session.get(UserJobState, job_id)
    open_url = None
    if where == "card":
        links = source_links(list(session.scalars(select(Posting).where(Posting.job_id == job_id))))
        open_url = links[0].url if links else None
    return {
        "job_id": job_id,
        "state": row.state if row else "new",
        "reason": row.dismissed_reason if row else None,
        "dismiss_reasons": DISMISS_REASONS,
        "tracked": application_for_job(session, job_id),
        "open_url": open_url,
        "where": "card" if where == "card" else "page",
    }
