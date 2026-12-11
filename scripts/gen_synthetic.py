"""Build a synthetic EmploymentMaxxing database for performance tests (NFR-PRF-1, AT-PERF-01).

    uv run python scripts/gen_synthetic.py <data-dir> [--jobs 50000] [--seed 7]

Every company, title and link is made up (example.com). Rows go in with bulk inserts, and the
FTS5 triggers index them as they land, so the result behaves like a real database of that size.
Deterministic for a given seed.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import insert

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.runtime import AppContext, open_context

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
SOURCES = (
    "greenhouse",
    "lever",
    "ashby",
    "workday",
    "remotive",
    "himalayas",
    "adzuna",
    "wwr",
    "jobicy",
    "usajobs",
)
TITLES = (
    "Copywriter",
    "Senior Copywriter",
    "Content Writer",
    "Content Strategist",
    "Brand Writer",
    "Marketing Manager",
    "Product Marketing Manager",
    "Social Media Manager",
    "SEO Specialist",
    "Technical Writer",
    "Editor",
    "Security Engineer",
    "Senior Security Engineer",
    "Detection Engineer",
    "Security Automation Engineer",
    "Cloud Security Engineer",
    "Data Scientist",
    "Machine Learning Engineer",
    "Data Engineer",
    "Software Engineer",
)
WORDS = (
    "brand",
    "voice",
    "campaigns",
    "launch",
    "customers",
    "product",
    "story",
    "editorial",
    "calendar",
    "research",
    "analytics",
    "detection",
    "response",
    "automation",
    "python",
    "cloud",
    "identity",
    "threat",
    "modeling",
    "pipelines",
    "dashboards",
    "stakeholders",
    "collaborate",
    "deliver",
    "measure",
    "growth",
    "engagement",
    "audience",
    "strategy",
    "writing",
    "review",
)
PLACES = (
    (
        {
            "city": "New York",
            "state": "NY",
            "country": "US",
            "remote_type": "onsite",
            "remote_scope": "unknown",
        },
        "ny",
    ),
    (
        {
            "city": "Austin",
            "state": "TX",
            "country": "US",
            "remote_type": "hybrid",
            "remote_scope": "unknown",
        },
        "tx",
    ),
    (
        {
            "city": "Chicago",
            "state": "IL",
            "country": "US",
            "remote_type": "onsite",
            "remote_scope": "unknown",
        },
        "il",
    ),
    ({"city": None, "state": None, "country": "US", "remote_type": "remote", "remote_scope": "us"}, "remote"),
    (
        {"city": None, "state": None, "country": None, "remote_type": "remote", "remote_scope": "worldwide"},
        "world",
    ),
    (
        {
            "city": "Boston",
            "state": "MA",
            "country": "US",
            "remote_type": "hybrid",
            "remote_scope": "unknown",
        },
        "ma",
    ),
)
CONFIDENCE = ("exact", "approx", "lower_bound")
SENIORITY = ("junior", "mid", "senior", "lead", None)
TYPES = ("full_time", "contract", "part_time", "unknown")
BATCH = 2000


def _description(rng: random.Random) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(60, 140)))


def generate(ctx: AppContext, jobs: int, seed: int) -> None:
    """Insert `jobs` jobs (one posting each) and ~jobs/25 companies."""
    rng = random.Random(seed)
    company_count = max(10, jobs // 25)
    with ctx.session_factory() as session, session.begin():
        session.execute(
            insert(Company),
            [
                {
                    "name": f"Synthetic Co {i}",
                    "company_key": f"synthetic co {i}",
                    "created_at": NOW - timedelta(days=90),
                    "watched": False,
                    "ignored": False,
                    "is_staffing": i % 40 == 0,
                    "ats_meta": {},
                }
                for i in range(1, company_count + 1)
            ],
        )
    next_id = 1
    while next_id <= jobs:
        size = min(BATCH, jobs - next_id + 1)
        job_rows: list[dict[str, Any]] = []
        posting_rows: list[dict[str, Any]] = []
        for job_id in range(next_id, next_id + size):
            company = rng.randint(1, company_count)
            title = rng.choice(TITLES)
            place, key = rng.choice(PLACES)
            posted = NOW - timedelta(hours=rng.uniform(1, 24 * 60))
            source = rng.choice(SOURCES)
            confidence = rng.choice(CONFIDENCE)
            salary = rng.random() < 0.55
            low = float(rng.randrange(40_000, 160_000, 5_000))
            text = _description(rng)
            job_rows.append(
                {
                    "id": job_id,
                    "company_id": company,
                    "company_name": f"Synthetic Co {company}",
                    "title": title,
                    "normalized_title": title.lower(),
                    "seniority": rng.choice(SENIORITY),
                    "min_years_required": rng.choice([None, 1, 2, 3, 5, 7]),
                    "employment_type": rng.choice(TYPES),
                    "locations": [place],
                    "location_text": " ".join(str(v) for v in place.values() if v),
                    "primary_location_key": key,
                    "remote_type": place["remote_type"],
                    "remote_scope": place["remote_scope"],
                    "salary_min": low if salary else None,
                    "salary_max": low + 20_000 if salary else None,
                    "salary_currency": "USD" if salary else None,
                    "salary_period": "year" if salary else None,
                    "salary_annual_min": low if salary else None,
                    "salary_annual_max": low + 20_000 if salary else None,
                    "salary_origin": "structured" if salary else None,
                    "best_posted_at": posted,
                    "posted_confidence": confidence,
                    "posted_claims": [],
                    "status": "open" if rng.random() < 0.9 else rng.choice(["stale", "closed"]),
                    "verified": source in ("greenhouse", "lever", "ashby", "workday") or rng.random() < 0.2,
                    "is_staffing": False,
                    "score": rng.randint(5, 98),
                    "score_breakdown": [],
                    "description_html": f"<p>{text}</p>",
                    "description_text": text,
                    "canonical_posting_id": job_id,
                    "first_seen_at": posted,
                    "last_seen_at": NOW,
                    "updated_at": NOW,
                }
            )
            posting_rows.append(
                {
                    "id": job_id,
                    "job_id": job_id,
                    "source": source,
                    "source_job_id": f"syn-{job_id}",
                    "company_id": company,
                    "url": f"https://example.com/{source}/{job_id}",
                    "title": title,
                    "posted_claim_at": posted,
                    "raw": {},
                    "content_hash": "synthetic",
                    "first_seen_at": posted,
                    "last_seen_at": NOW,
                }
            )
        with ctx.session_factory() as session, session.begin():
            session.execute(insert(Job), job_rows)
            session.execute(insert(Posting), posting_rows)
        next_id += size


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--jobs", type=int, default=50_000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    started = time.perf_counter()
    ctx = open_context(args.data_dir, clock=FrozenClock(NOW), log_to_file=False)
    try:
        generate(ctx, args.jobs, args.seed)
    finally:
        ctx.close()
    summary = {
        "jobs": args.jobs,
        "seconds": round(time.perf_counter() - started, 1),
        "data_dir": str(args.data_dir),
    }
    sys.stdout.write(json.dumps(summary) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
