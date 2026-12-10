"""Demo mode (FR-102): load a realistic, fully offline sample of jobs.

The generator is deterministic (fixed seed) and feeds postings through the real ingest pipeline
day by day, so dedupe, "also on" sources, date refreshes and verification behave exactly as they
do with live data. All companies are fictional and all links point at example.com.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Company, Job, Posting, Setting, UserJobState
from employmentmaxxing.demo_tracker import add_demo_applications, add_demo_saved_search
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scoring.service import rescore_jobs
from employmentmaxxing.scoring.weights import load_weights
from employmentmaxxing.tracker.service import TrackerConfig

DEMO_FLAG = "demo_loaded_at"
DEMO_SOURCE_TAG = "demo"
DAYS = 45
JOBS_PER_DAY = (7, 10)

ATS_COMPANIES = [
    ("Acme Inc", "greenhouse"),
    ("Globex Corporation", "lever"),
    ("Initech LLC", "ashby"),
    ("Umbrella Labs", "workday"),
    ("Bluefin Creative", "greenhouse"),
    ("Pinecrest Media", "lever"),
    ("Saltmarsh Studios", "ashby"),
    ("Tidewater Health", "workday"),
    ("Northfield Analytics", "greenhouse"),
    ("Quartzline Security", "greenhouse"),
]
BOARD_COMPANIES = [
    "Lumen Copy Co",
    "Harbor Lane Brands",
    "Juniper Ledger",
    "Redwood & Pike Agency",
    "Cobalt Quill Studio",
    "Meadowlark Newsletters",
]
STAFFING_COMPANIES = ["Brightpath Staffing", "Keystone Talent Partners"]
BOARD_SOURCES = ["remotive", "wwr", "problogger", "adzuna"]
MIRROR_SOURCES = ["linkedin", "indeed"]
_ATS_SOURCES = frozenset({"greenhouse", "lever", "ashby", "workday"})

TITLES = {
    "copy": [
        "Copywriter",
        "Senior Copywriter",
        "Junior Copywriter",
        "Content Writer",
        "Content Marketing Manager",
        "Content Strategist",
        "UX Writer",
        "Copy Editor",
        "Email Copywriter",
        "SEO Content Writer",
        "Brand Copywriter",
        "Freelance Copywriter",
    ],
    "marketing": [
        "Marketing Coordinator",
        "Social Media Coordinator",
        "Digital Marketing Specialist",
        "Communications Manager",
        "Brand Marketing Manager",
        "Marketing Intern",
    ],
    "security": [
        "Security Engineer",
        "Detection Engineer",
        "Security Automation Engineer",
        "Cloud Security Engineer",
        "SOC Analyst",
        "Senior Security Engineer",
        "Principal Security Engineer",
    ],
    "data": ["Data Scientist", "Security Data Scientist", "Machine Learning Engineer", "Data Engineer"],
}
PLACES = [
    ("Remote - US",),
    ("Remote - US",),
    ("Remote (US)",),
    ("Anywhere",),
    ("New York, NY",),
    ("Brooklyn, NY",),
    ("Hybrid - New York, NY",),
    ("Hybrid - Boston, MA",),
    ("Philadelphia, PA",),
    ("Washington, DC",),
    ("Austin, TX",),
    ("Chicago, IL",),
    ("New York, NY", "Remote - US"),
    ("Remote (Canada)",),
]
PARAGRAPHS = {
    "copy": [
        "You'll write landing pages, email campaigns and social copy in our brand voice.",
        "Partner with designers and the editorial calendar to ship storytelling that converts.",
        "Edit and proofread long-form content for clarity and tone.",
    ],
    "marketing": [
        "Plan and run campaigns across social media, email and paid channels.",
        "Track analytics and report on what's working.",
        "Coordinate the content calendar and creative requests.",
    ],
    "security": [
        "Build detection and response automation in Python and PowerShell.",
        "Tune SIEM and SOAR pipelines; write detections for cloud (AWS, Entra) telemetry.",
        "Use Terraform to keep security tooling reproducible.",
    ],
    "data": [
        "Model anomaly and fraud signals from security logs with Python, SQL and Spark.",
        "Build reliable data pipelines for threat detection.",
        "Ship ML models that analysts trust.",
    ],
}
PAY_TEXT = [
    "Pay: $60,000 - $75,000 per year.",
    "The salary range is $95k-$125k.",
    "$35-$45/hr depending on experience.",
    "",
    "",
    "Competitive salary and benefits.",
]
YEARS_TEXT = [
    "",
    "2+ years of experience.",
    "3-5 years of experience required.",
    "Minimum of five years.",
    "",
]


@dataclass(frozen=True)
class DemoSummary:
    """What was loaded (or was already there)."""

    jobs: int
    postings: int
    companies: int
    sources: int
    already_loaded: bool = False


def _summary(session: Session, already_loaded: bool) -> DemoSummary:
    return DemoSummary(
        jobs=session.scalar(select(func.count()).select_from(Job)) or 0,
        postings=session.scalar(select(func.count()).select_from(Posting)) or 0,
        companies=session.scalar(select(func.count()).select_from(Company)) or 0,
        sources=session.scalar(select(func.count(func.distinct(Posting.source)))) or 0,
        already_loaded=already_loaded,
    )


def _description(rng: random.Random, family: str, company: str, staffing: bool) -> str:
    opener = "<p>Our client, a growing brand, is hiring.</p>" if staffing else f"<p>{company} is hiring.</p>"
    body = "".join(f"<p>{p}</p>" for p in rng.sample(PARAGRAPHS[family], 2))
    extras = " ".join(t for t in (rng.choice(YEARS_TEXT), rng.choice(PAY_TEXT)) if t)
    return opener + body + (f"<p>{extras}</p>" if extras else "")


def _family(rng: random.Random) -> str:
    return rng.choices(["copy", "marketing", "security", "data"], weights=[5, 3, 3, 1])[0]


def generate_postings(now: datetime, seed: int = 20261209) -> list[tuple[datetime, NormalizedPosting]]:
    """(first-seen time, posting) pairs, oldest first. Deterministic for a given seed and `now`."""
    rng = random.Random(seed)
    events: list[tuple[datetime, NormalizedPosting]] = []
    serial = 0
    for day in range(DAYS, -1, -1):
        seen_at = now - timedelta(days=day, hours=rng.uniform(0, 6))
        for _ in range(rng.randint(*JOBS_PER_DAY)):
            serial += 1
            family = _family(rng)
            title = rng.choice(TITLES[family])
            places = rng.choice(PLACES)
            roll = rng.random()
            staffing = False
            if roll < 0.55:
                company, source = rng.choice(ATS_COMPANIES)
            elif roll < 0.92:
                company, source = rng.choice(BOARD_COMPANIES), rng.choice(BOARD_SOURCES)
            else:
                company, source, staffing = rng.choice(STAFFING_COMPANIES), "linkedin", True
            tier1 = source in {"greenhouse", "lever", "ashby", "workday"}
            if tier1 and source != "workday":
                claim, confidence = seen_at - timedelta(hours=rng.uniform(1, 40)), PostedConfidence.EXACT
            elif source == "workday":
                claim, confidence = (
                    seen_at - timedelta(days=rng.choice([0, 1, 3, 5])),
                    PostedConfidence.APPROX,
                )
            elif rng.random() < 0.85:
                claim, confidence = seen_at - timedelta(hours=rng.uniform(2, 72)), PostedConfidence.APPROX
            else:
                claim, confidence = None, None
            structured = tier1 and rng.random() < 0.35
            low = rng.choice([55, 65, 75, 90, 110, 130, 150]) * 1000
            predicted = source == "adzuna" and rng.random() < 0.5
            posting = NormalizedPosting(
                source=source,
                source_job_id=f"demo-{serial}",
                title=title,
                company_name=company,
                url=f"https://example.com/demo/{source}/{serial}",
                direct_url=f"https://example.com/demo/{source}/{serial}",
                locations_raw=places,
                remote_hint=RemoteType.REMOTE if "Remote" in places[0] else None,
                employment_type_raw=rng.choice(
                    ["Full-time"] * 6 + ["Part-time", "Contract", "Freelance", None]
                ),
                posted_claim_at=claim,
                posted_confidence=confidence,
                posted_claim_text=claim.isoformat() if claim else None,
                salary_min=low if structured or predicted else None,
                salary_max=low + 20000 if structured or predicted else None,
                salary_currency="USD" if structured or predicted else None,
                salary_period="year" if structured or predicted else None,
                salary_origin=(SalaryOrigin.PREDICTED if predicted else SalaryOrigin.STRUCTURED)
                if structured or predicted
                else None,
                description_html=_description(rng, family, company, staffing),
                raw={"demo": True},
            )
            events.append((seen_at, posting))
            if tier1 and rng.random() < 0.3:  # the same job shows up on a big board a few days later
                mirror_seen = seen_at + timedelta(days=rng.uniform(1, 6))
                if mirror_seen < now:
                    refreshed = rng.random() < 0.5
                    mirror_claim = mirror_seen - timedelta(hours=6) if refreshed else claim
                    events.append(
                        (
                            mirror_seen,
                            NormalizedPosting(
                                source=rng.choice(MIRROR_SOURCES),
                                source_job_id=f"demo-mirror-{serial}",
                                title=title,
                                company_name=company,
                                url=f"https://example.com/demo/board/{serial}",
                                locations_raw=places,
                                posted_claim_at=mirror_claim,
                                posted_confidence=PostedConfidence.APPROX if mirror_claim else None,
                                description_html="<p>Short listing on a job board.</p>",
                                raw={"demo": True},
                            ),
                        )
                    )
    events.sort(key=lambda pair: pair[0])
    return events


def load_demo(ctx: AppContext, seed: int = 20261209) -> DemoSummary:
    """Load the sample data once; a second call changes nothing."""
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        if session.get(Setting, DEMO_FLAG) is not None:
            return _summary(session, already_loaded=True)
    events = generate_postings(now, seed)
    with ctx.session_factory() as session, session.begin():
        companies: dict[str, Company] = {}
        for name, ats in ATS_COMPANIES:
            company = Company(
                name=name,
                company_key=company_key(name),
                ats_type=ats,
                ats_slug=None,  # fictional: never link to a real board with a made-up slug
                board_url=f"https://example.com/demo/board/{company_key(name).replace(' ', '-')}",
                discovered_via=DEMO_SOURCE_TAG,
                watched=False,
                created_at=now - timedelta(days=DAYS + 1),
            )
            session.add(company)
            companies[name] = company
        session.flush()
        for seen_at, posting in events:
            board = companies.get(posting.company_name) if posting.source in _ATS_SOURCES else None
            Ingestor(session, seen_at).ingest(posting.source, board, [posting])
        rng = random.Random(seed + 1)
        for company in session.scalars(select(Company)):
            if company.name in STAFFING_COMPANIES:
                company.is_staffing = True
            if company.discovered_via is None:
                company.discovered_via = DEMO_SOURCE_TAG
        jobs = list(session.scalars(select(Job).order_by(Job.id)))
        for job in jobs:
            job.is_staffing = job.company_name in STAFFING_COMPANIES
            age = now - job.first_seen_at
            if age > timedelta(days=20) and rng.random() < 0.15:
                job.status, job.closed_at = "closed", now - timedelta(days=rng.uniform(1, 5))
            elif age > timedelta(days=12) and not job.verified and rng.random() < 0.3:
                job.status = "stale"
            state = rng.choices([None, "seen", "saved", "dismissed"], weights=[80, 10, 6, 4])[0]
            if state:
                session.add(UserJobState(job_id=job.id, state=state, updated_at=now))
        session.add(Setting(key=DEMO_FLAG, value=now.isoformat()))
        session.flush()
        rescore_jobs(session, now, load_weights(ctx.paths), tz=ctx.timezone())  # sample jobs get real scores
        add_demo_applications(session, now, TrackerConfig.from_context(ctx), seed)  # FR-102: tracker too
        add_demo_saved_search(session, now)
    with ctx.session_factory() as session:
        return _summary(session, already_loaded=False)
