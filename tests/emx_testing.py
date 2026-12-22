"""Test helpers: recorded-fixture responses, a strict mock router, a fake sleep, and seed data.

Importable from any test as `emx_testing` (pyproject sets `pythonpath = ["tests"]`).
"""

from __future__ import annotations

import copy
import json
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.clock import Clock
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.ingest.http import HttpClient

FIXTURES = Path(__file__).resolve().parent / "fixtures"

Responder = Callable[[httpx.Request], httpx.Response]


def load_fixture(source: str, case: str) -> dict[str, Any]:
    """The whole fixture file (with `_meta`, `status`, `headers`, `body`)."""
    data: dict[str, Any] = json.loads((FIXTURES / source / f"{case}.json").read_text(encoding="utf-8"))
    return data


def fixture_body(source: str, case: str) -> Any:
    """Just the recorded body."""
    return load_fixture(source, case)["body"]


def fixture_response(
    source: str, case: str, *, status: int | None = None, headers: dict[str, str] | None = None
) -> Responder:
    """A responder that replays a recorded fixture."""
    fixture = load_fixture(source, case)

    def respond(request: httpx.Request) -> httpx.Response:
        body = fixture["body"]
        content = (
            json.dumps(body).encode() if fixture.get("body_format", "json") == "json" else str(body).encode()
        )
        merged = {**fixture.get("headers", {}), **(headers or {})}
        return httpx.Response(status or fixture["status"], headers=merged, content=content, request=request)

    return respond


def status_response(status: int, headers: dict[str, str] | None = None, body: Any = None) -> Responder:
    """A responder with a fixed status, for error paths."""

    def respond(request: httpx.Request) -> httpx.Response:
        content = json.dumps(body).encode() if body is not None else b""
        return httpx.Response(status, headers=headers or {}, content=content, request=request)

    return respond


def raising(exc: Exception) -> Responder:
    """A responder that raises a transport error (timeouts, refused connections)."""

    def respond(request: httpx.Request) -> httpx.Response:
        raise exc

    return respond


class Router:
    """Maps `METHOD url-without-query` to a queue of responders; unknown URLs fail the test.

    The last responder in a queue repeats, so `add(url, ok)` serves every call.
    """

    def __init__(self) -> None:
        self.routes: dict[str, list[Responder]] = defaultdict(list)
        self.requests: list[httpx.Request] = []

    def add(self, url: str, *responders: Responder, method: str = "GET") -> Router:
        self.routes[f"{method} {url}"].extend(responders)
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = f"{request.method} {request.url.copy_with(query=None)}"
        queue = self.routes.get(key)
        if not queue:
            raise AssertionError(f"unexpected request: {request.method} {request.url}")
        responder = queue.pop(0) if len(queue) > 1 else queue[0]
        return responder(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def hosts(self) -> set[str]:
        return {request.url.host for request in self.requests}

    def count(self, url: str, method: str = "GET") -> int:
        return sum(1 for r in self.requests if r.method == method and str(r.url.copy_with(query=None)) == url)


class FakeTime:
    """A sleep that only advances a fake monotonic clock (and the app clock, if given)."""

    def __init__(self, clock: Any = None) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.clock = clock

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def make_http(router: Router, clock: Clock, fake_time: FakeTime | None = None) -> HttpClient:
    """An HttpClient wired to the router, with instant sleeps and no jitter."""
    timer = fake_time or FakeTime()
    return HttpClient(
        user_agent="EmploymentMaxxing/test (personal job search)",
        transport=router.transport,
        sleep=timer.sleep,
        monotonic=timer.monotonic,
        clock=clock,
        jitter=lambda: 0.0,
    )


def add_company(
    session: Session,
    *,
    name: str,
    ats_type: str,
    slug: str,
    now: datetime,
    watched: bool = True,
    meta: dict[str, Any] | None = None,
) -> Company:
    """Insert a watched company with a fictional slug and return it (committed)."""
    from employmentmaxxing.normalize.company import company_key

    company = Company(
        name=name,
        company_key=company_key(name),
        ats_type=ats_type,
        ats_slug=slug,
        ats_meta=meta or {},
        watched=watched,
        created_at=now,
    )
    session.add(company)
    session.commit()
    return company


def run_refresh(
    ctx: Any,
    router: Router,
    fake_time: FakeTime | None = None,
    *,
    resolver: Any = None,
    connectors: Any = None,
    **kwargs: Any,
) -> Any:
    """Run one Orchestrator refresh against the router (synchronously).

    Without `connectors` or `sources`, only the ATS connectors run, so board tests don't also hit
    the keyword sources the bundled profiles would turn on.
    """
    import asyncio

    from employmentmaxxing.ingest.orchestrator import Orchestrator

    if connectors is None and "sources" not in kwargs:
        connectors = ats_connectors()

    async def go() -> Any:
        http = make_http(router, ctx.clock, fake_time)
        try:
            orchestrator = Orchestrator(ctx, http, resolver=resolver, connectors=connectors)
            return await orchestrator.refresh(**kwargs)
        finally:
            await http.aclose()

    return asyncio.run(go())


def ats_connectors() -> dict[str, Any]:
    """The registry limited to company-board connectors."""
    from employmentmaxxing.connectors.registry import REGISTRY

    return {cid: cls for cid, cls in REGISTRY.items() if cls.kind == "ats"}


def public_resolver(host: str, port: int) -> list[str]:
    """A DNS stand-in: every name is a public address (for SSRF-guarded fetches in tests)."""
    return ["93.184.216.34"]


def watch(ctx: Any, ats_type: str, slug: str = "acme", name: str = "Acme", **kwargs: Any) -> None:
    """Add a watched company with a fictional slug."""
    with ctx.session_factory() as session:
        add_company(session, name=name, ats_type=ats_type, slug=slug, now=ctx.clock.now(), **kwargs)


GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def gh_job(job_id: int, title: str, published: datetime, place: str = "New York, NY") -> dict[str, Any]:
    """A Greenhouse board item built from the recorded fixture's shape."""
    item = copy.deepcopy(fixture_body("greenhouse", "board_basic")["jobs"][0])
    item.update(
        id=job_id,
        title=title,
        first_published=published.isoformat(),
        updated_at=published.isoformat(),
        absolute_url=f"https://boards.greenhouse.io/acme/jobs/{job_id}",
        location={"name": place},
        metadata=[],
        offices=[],
    )
    return item


def board(*items: dict[str, Any]) -> Responder:
    """A Greenhouse board that lists exactly these items."""
    return status_response(200, body={"jobs": list(items), "meta": {"total": len(items)}})


def job_by_posting(ctx: Any, source_job_id: str) -> tuple[Job, Posting]:
    """The job a posting belongs to, and the posting (detached copies)."""
    with ctx.session_factory() as session:
        posting = session.scalars(select(Posting).where(Posting.source_job_id == source_job_id)).one()
        job = session.get(Job, posting.job_id)
        assert job is not None
        session.expunge_all()
        return job, posting


SEED_FILE = FIXTURES / "seed" / "search_seed.json"


def load_seed() -> dict[str, Any]:
    """The deterministic search seed (tests/fixtures/seed/search_seed.json)."""
    data: dict[str, Any] = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    return data


def insert_seed(session: Session, now: datetime) -> list[dict[str, Any]]:
    """Insert the seed jobs with their exact ids; returns the seed rows."""
    from datetime import timedelta

    from employmentmaxxing.db.models import Application, Job, Posting, UserJobState
    from employmentmaxxing.normalize.company import company_key
    from employmentmaxxing.normalize.seniority import infer_seniority
    from employmentmaxxing.normalize.titles import normalize_title

    rows = load_seed()["jobs"]
    companies: dict[str, Company] = {}
    for row in rows:
        if row["company"] not in companies:
            company = Company(name=row["company"], company_key=company_key(row["company"]), created_at=now)
            session.add(company)
            session.flush()
            companies[row["company"]] = company
        posted = now - timedelta(hours=row["hours_ago"])
        salary = row["salary"] or {}
        primary = row["locations"][0] if row["locations"] else None
        job = Job(
            id=row["id"],
            company_id=companies[row["company"]].id,
            company_name=row["company"],
            title=row["title"],
            normalized_title=normalize_title(row["title"]),
            seniority=infer_seniority(row["title"]).value,
            min_years_required=row["min_years"],
            employment_type=row["employment_type"],
            locations=row["locations"],
            location_text=row["location_text"],
            primary_location_key="unknown" if primary is None else _key(primary),
            remote_type=_job_remote_type(row["locations"]),
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency"),
            salary_period=salary.get("period"),
            salary_annual_min=salary.get("annual_min"),
            salary_annual_max=salary.get("annual_max"),
            salary_origin=salary.get("origin"),
            best_posted_at=posted,
            posted_confidence=row["confidence"],
            status=row["status"],
            verified=row["verified"],
            is_staffing=row["is_staffing"],
            score=row["score"],
            description_text=row["description"],
            description_html=f"<p>{row['description']}</p>",
            first_seen_at=posted,
            last_seen_at=now,
            updated_at=now,
        )
        session.add(job)
        session.flush()
        for index, source in enumerate(row["sources"]):
            session.add(
                Posting(
                    job_id=job.id,
                    source=source,
                    source_job_id=f"seed-{row['id']}-{index}",
                    company_id=job.company_id,
                    url=f"https://example.com/{source}/{row['id']}",
                    title=row["title"],
                    content_hash="seed",
                    first_seen_at=posted,
                    last_seen_at=now,
                )
            )
        if row["state"]:
            session.add(UserJobState(job_id=job.id, state=row["state"], updated_at=now))
        if row["applied"]:
            session.add(Application(job_id=job.id, status="applied", created_at=now, updated_at=now))
    session.commit()
    return list(rows)


def _key(location: dict[str, Any]) -> str:
    from employmentmaxxing.domain import Location

    return Location.from_dict(location).key()


def _job_remote_type(locations: list[dict[str, Any]]) -> str:
    kinds = {item["remote_type"] for item in locations}
    return next((kind for kind in ("remote", "hybrid", "onsite") if kind in kinds), "unknown")


def insert_job(
    session: Session,
    *,
    source: str,
    posted: datetime,
    now: datetime,
    confidence: str = "exact",
    title: str = "Copywriter",
    company: str = "Acme",
    description: str = "We are hiring a writer to shape our brand voice across campaigns. " * 10,
    salary_origin: str | None = None,
    repost_count: int = 0,
    state: str | None = None,
    url: str | None = None,
) -> Any:
    """One job with one posting and its posted claim (committed). Returns the Job."""
    from employmentmaxxing.db.models import Job, Posting, UserJobState
    from employmentmaxxing.normalize.company import company_key

    key = company_key(company)
    row = session.query(Company).filter(Company.company_key == key, Company.ats_type.is_(None)).first()
    if row is None:
        row = Company(name=company, company_key=key, created_at=now)
        session.add(row)
        session.flush()
    salary = {"salary_min": 70000.0, "salary_max": 90000.0, "salary_currency": "USD", "salary_period": "year"}
    job = Job(
        company_id=row.id,
        company_name=company,
        title=title,
        normalized_title=title.lower(),
        best_posted_at=posted,
        posted_confidence=confidence,
        description_text=description,
        description_html=f"<p>{description}</p>",
        repost_count=repost_count,
        salary_origin=salary_origin,
        first_seen_at=min(posted, now),
        last_seen_at=now,
        updated_at=now,
        status="open",
        **(salary if salary_origin else {}),
    )
    session.add(job)
    session.flush()
    posting = Posting(
        job_id=job.id,
        source=source,
        source_job_id=f"{source}-{job.id}",
        company_id=row.id,
        url=url or f"https://example.com/{source}/{job.id}",
        title=title,
        content_hash="x",
        first_seen_at=job.first_seen_at,
        last_seen_at=now,
    )
    session.add(posting)
    session.flush()
    job.canonical_posting_id = posting.id
    job.posted_claims = [
        {
            "posting_id": posting.id,
            "source": source,
            "at": posted.isoformat(),
            "earliest_at": posted.isoformat(),
            "confidence": confidence,
        }
    ]
    if state:
        session.add(UserJobState(job_id=job.id, state=state, updated_at=now))
    session.commit()
    return job
