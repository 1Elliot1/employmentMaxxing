"""Companies: add by URL (FR-301), the watchlist (FR-302), discovery (FR-303) and renaming."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.config import Settings
from employmentmaxxing.connectors.ats.jsonld import MAX_JOB_PAGES
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Application, Company, Job
from employmentmaxxing.errors import (
    BlockedURL,
    BotCheck,
    InvalidInput,
    NotFound,
    RateLimited,
    SourceError,
)
from employmentmaxxing.ingest.cooldown import cooldown_for, resting, start_rest
from employmentmaxxing.ingest.detect import (
    NO_BOARD,
    PAGE_ERROR,
    UNREACHABLE,
    Detection,
    confirm,
    detect,
    normalize_input,
)
from employmentmaxxing.ingest.html_scan import registrable_domain
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.match.ats_urls import AtsBoard
from employmentmaxxing.match.board_names import looks_like, site_names, slug_names
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext

TABS = ("watched", "discovered", "ignored")


# When the Claude board finder can still help after detection failed (P-021): the page showed no
# board, refused the check, couldn't be reached, or linked a board that doesn't exist. Claude can
# then build likely board links from the company's name. Not for blocked (private) addresses,
# unsupported systems, boards that are only busy, or a board link the user pasted themselves.
DEAD_BOARD = "dead_board"
FINDER_REASONS = frozenset({NO_BOARD, PAGE_ERROR, UNREACHABLE, DEAD_BOARD})


@dataclass
class AddResult:
    """Outcome of adding a company by URL."""

    ok: bool
    detection: Detection
    message: str
    company_id: int | None = None
    job_count: int | None = None
    company_name: str | None = None
    finder_reason: str | None = None  # one of FINDER_REASONS when the board finder could still help
    name_warning: str | None = None  # P-038: the board's name doesn't look like the careers page's
    refused: bool = False  # D-121: the job board turns programs away right now, so nobody counted its jobs


def _display_name(slug: str) -> str:
    if "://" in slug:  # a careers page read directly: its address stands in for a slug (P-164)
        slug = registrable_domain(urlsplit(slug).hostname or "")
    # "tenant/site" (Workday, Oracle) -> "tenant"; "acme.na" (a Teamtailor region) -> "acme".
    base = slug.split("/")[0].split(".")[0]
    return base.replace("-", " ").replace("_", " ").title() if base.islower() else base


async def check_company(
    ctx: AppContext, url: str, http: HttpClient, *, resolver: Resolver = default_resolver
) -> AddResult:
    """Detect the board and confirm it with one API call, without saving the company. A board whose
    site turns programs away can be watched unconfirmed: it's read when the site lets us (D-121)."""
    detection = await detect(url, http, resolver=resolver)
    if not detection.supported:
        reason = detection.reason if detection.reason in FINDER_REASONS else None
        message = detection.message or "No supported job board was found there."
        return AddResult(False, detection, message, finder_reason=reason)
    if _turned_away(ctx, detection.ats_type):
        return _unconfirmed(detection, url)
    try:
        count, name = await confirm(detection, http, ctx.clock, resolver=resolver)
    except NotFound:
        return AddResult(
            False,
            detection,
            f"{REGISTRY[detection.ats_type].policy.display_name} has no job board at that address. "
            "Check the link and try again.",
            # A dead board linked from the company's page (Grammarly): another may be one step away.
            finder_reason=DEAD_BOARD if detection.confidence == "page" else None,
        )
    except BotCheck as exc:
        with ctx.session_factory() as session, session.begin():
            until = ctx.clock.now() + cooldown_for(exc.retry_after_seconds)
            start_rest(session, detection.ats_type, until, refused=True)
        return _unconfirmed(detection, url)
    except (RateLimited, SourceError, BlockedURL) as exc:
        return AddResult(False, detection, f"Couldn't reach the job board right now: {exc}")
    company_name = name or detection.company or _display_name(str(detection.slug))
    own_page = detection.ats_type == "jsonld"
    where = "its own careers page" if own_page else REGISTRY[detection.ats_type].policy.display_name
    message = f"Found {company_name} on {where} with {count} open job(s)."
    if own_page and count > MAX_JOB_PAGES:
        message += f" Its jobs are read one page at a time, so only the first {MAX_JOB_PAGES} are followed."
    return AddResult(
        True,
        detection,
        message,
        job_count=count,
        company_name=company_name,
        name_warning=_name_warning(detection, url, name),
    )


def _turned_away(ctx: AppContext, ats_type: str) -> bool:
    """Whether this system turned the app away within the last day: then it isn't asked again."""
    with ctx.session_factory() as session:
        rest = resting(session, ats_type, ctx.clock.now())
    return rest is not None and rest.refused


def _unconfirmed(detection: Detection, url: str) -> AddResult:
    """A board that can be watched although its site turned the app away before it was confirmed."""
    name = detection.company or _display_name(str(detection.slug))
    system = REGISTRY[detection.ats_type].policy.display_name
    return AddResult(
        True,
        detection,
        f"Found {name} on {system}, but {system} is turning the app away right now, so its jobs couldn't "
        "be counted. A watched company is tried again about once a day.",
        company_name=name,
        name_warning=_name_warning(detection, url, None),
        refused=True,
    )


def _name_warning(detection: Detection, url: str, name: str | None) -> str | None:
    """P-038: a board found in a careers page's code whose slug and name both look unlike the site's
    domain and page title may belong to someone else (Peloton's page linked a clinic's board)."""
    if detection.confidence != "page":
        return None  # a pasted board link, or a page's own job data: the user's choice either way
    if looks_like(
        [*slug_names(str(detection.slug)), name], site_names(normalize_input(url), detection.page_title)
    ):
        return None
    host = (urlsplit(normalize_input(url)).hostname or url).removeprefix("www.")
    shown = name or _display_name(str(detection.slug))
    return (
        f"This board is called “{shown}”, which doesn't look like {host}. The page may link "
        "another company's board: open it and check it's the right company."
    )


def save_company(
    session: Session, detection: Detection, name: str, job_count: int | None, now: datetime
) -> Company:
    """Insert or update the company for a board, and watch it (caller commits). `job_count` is None
    when the board's site turned us away, so it isn't confirmed."""
    key = company_key(name)
    company = session.scalar(
        select(Company).where(Company.ats_type == detection.ats_type, Company.ats_slug == detection.slug)
    )
    if company is None:
        company = session.scalar(
            select(Company).where(Company.company_key == key, Company.ats_type.is_(None)).order_by(Company.id)
        )
    if company is None:
        company = Company(name=name, company_key=key, created_at=now)
        session.add(company)
    company.ats_type = detection.ats_type
    company.ats_slug = detection.slug
    company.ats_meta = {**(company.ats_meta or {}), **detection.meta}
    if job_count is not None:
        company.ats_meta["confirmed_job_count"] = job_count
    company.board_url = detection.board_url
    company.watched = True
    company.ignored = False
    company.last_checked_at = now
    company.last_check_status = "ok" if job_count is not None else "refused"
    session.flush()
    return company


async def add_company(
    ctx: AppContext, url: str, http: HttpClient, *, resolver: Resolver = default_resolver
) -> AddResult:
    """FR-301 end to end: detect, confirm with one call, save and watch. A failure saves nothing."""
    result = await check_company(ctx, url, http, resolver=resolver)
    if not result.ok:
        return result
    with ctx.session_factory() as session, session.begin():
        company = save_company(
            session, result.detection, str(result.company_name), result.job_count, ctx.clock.now()
        )
        result.company_id = company.id
    return result


def watched_count(session: Session) -> int:
    """How many companies are watched now."""
    return session.scalar(select(func.count()).select_from(Company).where(Company.watched.is_(True))) or 0


def register_discovered(
    session: Session, board: AtsBoard, name: str, source: str, settings: Settings, now: datetime
) -> tuple[Company, bool]:
    """FR-303: record a board found in another source's link. Returns (company, fetch it now?).

    New boards are auto-watched (setting `auto_watch_discovered`, capped by
    `max_watched_companies`). Ignored companies are never auto-watched again.
    """
    company = session.scalar(
        select(Company).where(Company.ats_type == board.ats, Company.ats_slug == board.slug)
    )
    if company is not None:
        return company, False
    key = company_key(name) if name else company_key(_display_name(board.slug))
    company = session.scalar(
        select(Company).where(Company.company_key == key, Company.ats_type.is_(None)).order_by(Company.id)
    )
    if company is not None and company.ignored:
        return company, False
    if company is None:
        company = Company(name=name or _display_name(board.slug), company_key=key, created_at=now)
        session.add(company)
    company.ats_type = board.ats
    company.ats_slug = board.slug
    company.ats_meta = {**(company.ats_meta or {}), **board.meta}
    company.board_url = board.board_url
    company.discovered_via = source
    company.watched = (
        settings.auto_watch_discovered and watched_count(session) < settings.max_watched_companies
    )
    session.flush()
    return company, company.watched


@dataclass
class CompanyRow:
    """One line of the companies page."""

    company: Company
    open_jobs: int
    matching_jobs: int
    board_url: str | None


def board_url_for(company: Company) -> str | None:
    """The public board link from the company's connector, else the stored URL."""
    cls = REGISTRY.get(company.ats_type or "")
    if cls is not None and company.ats_slug:
        return cls().board_url(company.ats_slug, company.ats_meta) or company.board_url
    return company.board_url


def list_companies(session: Session, tab: str, matching: dict[int, int] | None = None) -> list[CompanyRow]:
    """Companies for a tab: watched, discovered (found by discovery, not watched), ignored.

    Those with the most jobs matching the profiles (`matching`) come first, then the rest by name,
    so a long list of auto-watched boards doesn't bury the ones worth a look (P-054)."""
    query = select(Company)
    if tab == "ignored":
        query = query.where(Company.ignored.is_(True))
    elif tab == "discovered":
        query = query.where(
            Company.discovered_via.is_not(None),
            Company.watched.is_(False),
            Company.ignored.is_(False),
            Company.ats_type.is_not(None),
        )
    else:
        query = query.where(Company.watched.is_(True))
    companies = list(session.scalars(query.order_by(func.lower(Company.name))))
    ids = [c.id for c in companies]
    open_counts: dict[int, int] = {
        int(row[0]): int(row[1])
        for row in session.execute(
            select(Job.company_id, func.count())
            .where(Job.company_id.in_(ids), Job.status == "open")
            .group_by(Job.company_id)
        )
        if row[0] is not None
    }
    matching = matching or {}
    rows = [
        CompanyRow(c, open_counts.get(c.id, 0), matching.get(c.id, 0), board_url_for(c)) for c in companies
    ]
    return sorted(rows, key=lambda row: -row.matching_jobs)  # stable: equal counts stay A to Z


def update_company(session: Session, company_id: int, action: str) -> Company:
    """Watch, unwatch, ignore, approve (watch a discovered company) or un-ignore (caller commits)."""
    company = session.get(Company, company_id)
    if company is None:
        raise NotFound(f"no company {company_id}")
    changes: dict[str, dict[str, Any]] = {
        "watch": {"watched": True, "ignored": False},
        "approve": {"watched": True, "ignored": False},
        "unwatch": {"watched": False},
        "ignore": {"watched": False, "ignored": True},
        "unignore": {"ignored": False},
    }
    if action not in changes:
        raise ValueError(f"unknown action {action!r}")
    for name, value in changes[action].items():
        setattr(company, name, value)
    return company


NAME_LIMIT = 200  # the tracker's limit for a company name, so a renamed snapshot still fits


@dataclass
class RenameResult:
    """What a rename changed."""

    company: Company
    old_name: str
    jobs_updated: int = 0
    applications_updated: int = 0


def clean_company_name(value: str | None) -> str:
    """The name as typed, with runs of spaces, tabs and line breaks made one space. Raises InvalidInput."""
    name = " ".join((value or "").split())
    if not name:
        raise InvalidInput("Type a name for the company.", "name")
    if len(name) > NAME_LIMIT:
        raise InvalidInput(f"That name is too long (at most {NAME_LIMIT} characters).", "name")
    return name


def rename_company(session: Session, company_id: int, name: str | None, *, update_jobs: bool) -> RenameResult:
    """Change a company's display name and matching key (caller commits).

    Jobs keep the name their source gave them unless `update_jobs`. Then every job linked to the
    company takes the new name (the FTS triggers re-index it), and so does each tracker snapshot
    of those jobs that still shows the job's or the company's old name; a name typed in the
    tracker stays.
    """
    company = session.get(Company, company_id)
    if company is None:
        raise NotFound(f"no company {company_id}")
    new_name = clean_company_name(name)
    result = RenameResult(company, company.name)
    company.name = new_name
    company.company_key = company_key(new_name)
    if not update_jobs:
        return result
    old_names: dict[int, set[str | None]] = {}
    for job in session.scalars(select(Job).where(Job.company_id == company.id)):
        old_names[job.id] = {job.company_name.strip() or None, result.old_name.strip() or None}
        if job.company_name != new_name:
            job.company_name = new_name
            result.jobs_updated += 1
    if old_names:
        apps = session.scalars(select(Application).where(Application.job_id.in_(old_names)))
        for app in apps:
            shown = app.snapshot.get("company")
            if app.job_id is not None and shown in old_names[app.job_id] and shown != new_name:
                app.snapshot = {**app.snapshot, "company": new_name}  # a new dict, so the JSON is saved
                result.applications_updated += 1
    return result


def remove_company(session: Session, company_id: int) -> None:
    """Stop tracking a company: unwatch it and mark it ignored so discovery won't re-add it.

    Its jobs stay (caller commits)."""
    company = session.get(Company, company_id)
    if company is None:
        raise NotFound(f"no company {company_id}")
    company.watched = False
    company.ignored = True
