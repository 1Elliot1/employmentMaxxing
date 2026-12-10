"""Regenerate tests/fixtures/seed/search_seed.json (AT-SEARCH-01..11).

Run: uv run python tests/fixtures/seed/generate_search_seed.py
Jobs 1-40 are hand-made edge cases with fixed ids that tests name directly; the rest are
generated from a fixed random seed. Times are hours before the frozen test clock
(2026-12-09 15:00 UTC). Companies are fictional.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from employmentmaxxing.normalize.locations import location_text, parse_locations

OUT = Path(__file__).with_name("search_seed.json")


def loc(*raw: str) -> list[dict[str, Any]]:
    return [location.as_dict() for location in parse_locations(list(raw))]


def salary(
    low: float, high: float, origin: str = "structured", period: str = "year", currency: str = "USD"
) -> dict[str, Any]:
    factor = {"year": 1, "hour": 2080, "month": 12}[period]
    return {
        "min": low,
        "max": high,
        "period": period,
        "currency": currency,
        "origin": origin,
        "annual_min": low * factor,
        "annual_max": high * factor,
    }


def job(job_id: int, title: str, company: str = "Acme Inc", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": job_id,
        "title": title,
        "company": company,
        "description": f"{title} role at {company}.",
        "hours_ago": 24.0,
        "confidence": "exact",
        "locations": loc("Remote - US"),
        "employment_type": "full_time",
        "min_years": None,
        "salary": None,
        "sources": ["greenhouse"],
        "verified": True,
        "score": None,
        "status": "open",
        "state": None,
        "applied": False,
        "is_staffing": False,
    }
    base.update(fields)
    base["location_text"] = location_text_from(base["locations"])
    return base


def location_text_from(locations: list[dict[str, Any]]) -> str:
    from employmentmaxxing.domain import Location

    return location_text([Location.from_dict(item) for item in locations])


SPECIAL = [
    job(1, "Senior Copywriter", description="Own our brand voice across campaigns.", hours_ago=30, score=80),
    job(2, "Lead Writer", "Globex Corporation", hours_ago=50, score=70),
    job(3, "Seniority Analyst", "Initech LLC", hours_ago=60, employment_type="contract"),
    job(4, "Misleading Title Writer", "Umbrella Labs", hours_ago=70),
    job(
        5,
        "Copywriter",
        description="Write landing page copy with a clear brand voice.",
        hours_ago=10,
        score=65,
    ),
    job(6, "Content Writer", "Globex Corporation", description="Blog and email content.", hours_ago=20),
    job(7, "Copywriter", "Globex Corporation", description="Copy for ads.", hours_ago=80),
    job(
        8,
        "Copywriting Specialist",
        "Initech LLC",
        hours_ago=90,
        confidence="approx",
        verified=False,
        sources=["remotive"],
    ),
    job(9, "Zephyrword Editor", "Bluefin Creative", description="General editing.", hours_ago=40),
    job(
        10,
        "Associate Editor",
        "Bluefin Creative",
        description="You will love zephyrword tooling.",
        hours_ago=12,
    ),
    job(11, "Copywriter", "Pinecrest Media", locations=loc("New York, NY or Remote (US)"), hours_ago=100),
    job(12, "Copywriter", "Pinecrest Media", locations=loc("Hybrid - Boston, MA"), hours_ago=110),
    job(13, "Copywriter", "Pinecrest Media", locations=loc("Remote (Canada)"), hours_ago=120),
    job(14, "Copywriter", "Saltmarsh Studios", locations=loc("Anywhere"), hours_ago=130),
    job(15, "Copywriter", "Saltmarsh Studios", locations=loc("Chicago, IL"), hours_ago=140),
    job(16, "Marketing Coordinator", "Harbor Lane Brands", salary=None, hours_ago=15),
    job(
        17,
        "Marketing Coordinator",
        "Harbor Lane Brands",
        salary=salary(45000, 55000, "predicted"),
        hours_ago=16,
    ),
    job(
        18,
        "Marketing Coordinator",
        "Harbor Lane Brands",
        salary=salary(65000, 70000, "predicted"),
        hours_ago=17,
    ),
    job(19, "Marketing Manager", "Harbor Lane Brands", salary=salary(70000, 90000, "parsed"), hours_ago=18),
    job(
        20,
        "Marketing Manager",
        "Harbor Lane Brands",
        salary=salary(28, 32, "structured", "hour"),
        hours_ago=19,
    ),
    job(21, "Brand Copywriter", "Lumen Copy Co", salary=salary(40000, 50000), hours_ago=21),
    job(22, "Copywriter", "Lumen Copy Co", state="dismissed", hours_ago=5),
    job(23, "Copywriter", "Lumen Copy Co", state="saved", hours_ago=6),
    job(24, "Copywriter", "Lumen Copy Co", state="seen", hours_ago=7),
    job(25, "Copywriter", "Lumen Copy Co", applied=True, hours_ago=8),
    job(
        26,
        "Copywriter",
        "Brightpath Staffing",
        is_staffing=True,
        verified=False,
        sources=["linkedin"],
        confidence="approx",
        hours_ago=9,
    ),
    job(27, "Copywriter", "Juniper Ledger", status="closed", hours_ago=200),
    job(
        28,
        "Copywriter",
        "Juniper Ledger",
        status="stale",
        confidence="approx",
        verified=False,
        sources=["wwr"],
        hours_ago=300,
    ),
    job(29, "Content Strategist", "Tidewater Health", employment_type="part_time", min_years=2, hours_ago=25),
    job(30, "Senior Content Strategist", "Tidewater Health", min_years=7, hours_ago=26),
    job(31, "Head of Content", "Tidewater Health", min_years=10, hours_ago=27, score=40),
    job(32, "Copy Editor", "Northfield Analytics", employment_type="freelance", hours_ago=28, score=90),
    job(33, "UX Writer", "Northfield Analytics", locations=loc("Brooklyn, NY"), hours_ago=29),
    job(
        34,
        "Copywriter",
        "Quartzline Security",
        description="Commission only. Write sales copy.",
        hours_ago=31,
    ),
    job(
        35,
        "Copywriter",
        "Quartzline Security",
        hours_ago=4 * 24 - 1,
        confidence="lower_bound",
        sources=["workday"],
    ),
    job(
        36,
        "Security Engineer",
        "Quartzline Security",
        locations=loc("Washington, DC"),
        hours_ago=33,
        score=75,
        description="Python detection automation and SIEM.",
    ),
    job(37, "Security Analyst", "Quartzline Security", locations=loc("Philadelphia, PA"), hours_ago=34),
    job(
        38, "Copywriter", "Redwood & Pike Agency", sources=["greenhouse", "linkedin", "indeed"], hours_ago=35
    ),
    job(
        39,
        "Copywriter",
        "Redwood & Pike Agency",
        hours_ago=24 * 9.5,
        confidence="approx",
        verified=False,
        sources=["adzuna"],
        salary=salary(55000, 60000, "predicted"),
    ),
    # Day-boundary pair for posted_from/posted_to in America/New_York (UTC-5):
    # 2026-12-01 04:30 UTC is Nov 30 local; 2026-12-01 05:30 UTC is Dec 1 local.
    job(40, "Copywriter", "Redwood & Pike Agency", hours_ago=24 * 8 + 10.5),
]

COMPANIES = [
    "Acme Inc",
    "Globex Corporation",
    "Initech LLC",
    "Umbrella Labs",
    "Bluefin Creative",
    "Pinecrest Media",
    "Saltmarsh Studios",
    "Harbor Lane Brands",
    "Lumen Copy Co",
    "Tidewater Health",
    "Northfield Analytics",
]
TITLES = [
    "Copywriter",
    "Senior Copywriter",
    "Content Writer",
    "Content Marketing Manager",
    "Social Media Coordinator",
    "Marketing Specialist",
    "Junior Copywriter",
    "Technical Writer",
    "Security Engineer",
    "Detection Engineer",
    "Data Scientist",
    "Editor",
    "Communications Manager",
    "Principal Engineer",
    "Marketing Intern",
]
PLACES = [
    ("Remote - US",),
    ("Remote",),
    ("Anywhere",),
    ("New York, NY",),
    ("Hybrid - Boston, MA",),
    ("Austin, TX",),
    ("Remote (Canada)",),
    ("Seattle, WA", "Remote - US"),
    ("Jersey City, NJ",),
]
SOURCES = [
    ["greenhouse"],
    ["lever"],
    ["ashby"],
    ["remotive"],
    ["wwr"],
    ["problogger"],
    ["linkedin"],
    ["greenhouse", "linkedin"],
    ["adzuna"],
]
TYPES = ["full_time", "full_time", "full_time", "part_time", "contract", "freelance", "unknown"]


def generated(rng: random.Random) -> list[dict[str, Any]]:
    jobs = []
    for job_id in range(41, 141):
        sources = rng.choice(SOURCES)
        tier1 = any(s in ("greenhouse", "lever", "ashby") for s in sources)
        salary_value = None
        roll = rng.random()
        if roll < 0.3:
            low = rng.choice([40, 50, 60, 70, 80, 95, 110, 130]) * 1000
            salary_value = salary(low, low + 15000, rng.choice(["structured", "parsed", "predicted"]))
        elif roll < 0.38:
            salary_value = salary(rng.choice([22, 28, 35]), rng.choice([38, 45]), "parsed", "hour")
        jobs.append(
            job(
                job_id,
                rng.choice(TITLES),
                rng.choice(COMPANIES),
                hours_ago=round(rng.uniform(1, 24 * 45), 1),
                confidence=rng.choice(["exact", "exact", "approx", "lower_bound"]) if tier1 else "approx",
                locations=loc(*rng.choice(PLACES)),
                employment_type=rng.choice(TYPES),
                min_years=rng.choice([None, None, 1, 2, 3, 5, 8]),
                salary=salary_value,
                sources=sources,
                verified=tier1,
                score=rng.choice([None, 20, 35, 50, 55, 62, 70, 85, 95]),
                status=rng.choice(["open"] * 8 + ["stale", "closed"]),
                state=rng.choice([None] * 7 + ["seen", "saved", "dismissed"]),
                applied=rng.random() < 0.05,
                is_staffing=rng.random() < 0.05,
                description=rng.choice(
                    [
                        "Write campaigns and email.",
                        "Brand voice and social.",
                        "Python and SIEM detection.",
                        "Editorial calendar ownership.",
                        "Generic duties.",
                    ]
                ),
            )
        )
    return jobs


def main() -> None:
    jobs = SPECIAL + generated(random.Random(20261209))
    OUT.write_text(
        json.dumps({"now": "2026-12-09T15:00:00+00:00", "jobs": jobs}, indent=1) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(jobs)} jobs to {OUT}")


if __name__ == "__main__":
    main()
