"""Run a search: FR-601 query + FR-602 filters + SPEC §10 profile rules -> one page of jobs.

The WHERE clause is built as parameterized SQL (SQLite JSON1 + FTS5); every user value is a
bound parameter. Matching on multi-location jobs uses "any location matches" (AT-SEARCH-05).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Job, Posting, UserJobState
from employmentmaxxing.normalize.countries import country_code, is_iso_code
from employmentmaxxing.normalize.geo import foreign_code, metros, state_code
from employmentmaxxing.normalize.titles import normalize_title
from employmentmaxxing.profiles import ProfilesResult, RoleProfile
from employmentmaxxing.search.filters import POSTED_WITHIN_DAYS, SearchFilters
from employmentmaxxing.search.query_parser import parse_query, quote

# bm25 column weights: title, company_name, description_text, location_text (AT-SEARCH-09).
BM25 = "bm25(job_fts, 10.0, 4.0, 1.0, 2.0)"
_DB_TIME = "%Y-%m-%d %H:%M:%S.%f"


def db_time(value: datetime) -> str:
    """A UTC datetime in the text form SQLAlchemy stores, for raw-SQL comparisons."""
    return value.astimezone(UTC).replace(tzinfo=None).strftime(_DB_TIME)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass
class _Where:
    """Collects SQL conditions with uniquely named bound parameters."""

    clauses: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    match_param: str | None = None  # the search box's FTS5 expression, when there is one
    match_clause: str | None = None  # the condition that keeps only jobs matching it

    def param(self, value: Any) -> str:
        name = f"p{len(self.params)}"
        self.params[name] = value
        return f":{name}"

    def add(self, clause: str) -> None:
        self.clauses.append(clause)

    def sql(self, skip: str | None = None) -> str:
        clauses = [c for c in self.clauses if c != skip]
        return " AND ".join(clauses) if clauses else "1=1"

    def in_list(self, column: str, values: Sequence[Any]) -> str:
        return f"{column} IN ({', '.join(self.param(v) for v in values)})"

    def title_term(self, term: str) -> str | None:
        """Whole-word/phrase match on the normalized title."""
        needle = normalize_title(term)
        if not needle:
            return None
        pattern = self.param(f"% {_like_escape(needle)} %")
        return f"(' ' || job.normalized_title || ' ') LIKE {pattern} ESCAPE '\\'"

    def contains(self, column: str, term: str) -> str:
        pattern = self.param(f"%{_like_escape(term.lower())}%")
        return f"lower({column}) LIKE {pattern} ESCAPE '\\'"

    def company(self, term: str) -> str:
        """Whole words of the company's name: hiding "Meta" doesn't hide "Metalab" (P-113)."""
        name = "' ' || lower(job.company_name) || ' '"
        for old in (",", ".", "  ", "  "):
            name = f"replace({name}, '{old}', ' ')"
        words = " ".join(term.lower().replace(",", " ").replace(".", " ").split())
        return f"{name} LIKE {self.param(f'% {_like_escape(words)} %')} ESCAPE '\\'"

    def pays_at_least(self, amount: int, *, unknown_ok: bool) -> str:
        """Yearly pay in USD reaches `amount`. Pay in another currency can't be compared: unknown."""
        usd = "(job.salary_currency IS NULL OR job.salary_currency = 'USD')"
        known = f"(job.salary_annual_max IS NOT NULL AND {usd})"
        meets = f"({known} AND job.salary_annual_max >= {self.param(amount)})"
        return f"({meets} OR NOT {known})" if unknown_ok else meets


_LOC_FIELD = re.compile(r"LOC\.('\$\.[a-z_]+')")


def _any_location(where: _Where, condition: str) -> str:
    """EXISTS over the job's locations; `LOC.'$.field'` in `condition` reads one location's field."""
    body = _LOC_FIELD.sub(r"json_extract(loc.value, \1)", condition)
    return f"EXISTS (SELECT 1 FROM json_each(job.locations) AS loc WHERE {body})"


def _place_condition(where: _Where, term: str) -> str:
    """SQL (over `loc`) for one location term: a metro name, "City, ST", a state, or a city."""
    spec = metros().get(term) or next((s for n, s in metros().items() if n.lower() == term.lower()), None)
    if spec is not None:
        if spec.get("remote_scope"):
            return "(LOC.'$.remote_type' = 'remote' AND LOC.'$.remote_scope' NOT LIKE 'country:%')"
        cities = [str(c).lower() for c in spec.get("cities", [])]
        states = [str(s).upper() for s in spec.get("state", [])]
        city_sql = where.in_list("lower(LOC.'$.city')", cities)
        state_sql = where.in_list("LOC.'$.state'", states)
        in_us = "(LOC.'$.country' IS NULL OR LOC.'$.country' = 'US')"  # not "Cambridge, UK" (P-153)
        return f"({city_sql} AND ((LOC.'$.state' IS NULL AND {in_us}) OR {state_sql}))"
    city, _, region = (part.strip() for part in term.partition(","))
    if region:
        state = state_code(region) or state_code(region.upper())
        city_sql = f"lower(LOC.'$.city') = {where.param(city.lower())}"
        country = country_code(region)
        if state and len(region) == 2 and is_iso_code(state):  # "Berlin, DE": the city tells which
            code = where.param(state)
            return f"({city_sql} AND (LOC.'$.state' = {code} OR LOC.'$.country' = {code}))"
        if state:
            return f"({city_sql} AND LOC.'$.state' = {where.param(state)})"
        country = country or foreign_code(region.upper())
        if country:
            return f"({city_sql} AND LOC.'$.country' = {where.param(country)})"
        return city_sql
    state = state_code(term) or (state_code(term.upper()) if len(term) == 2 else None)
    if state:
        return f"LOC.'$.state' = {where.param(state)}"
    country = country_code(term)
    if country:
        return f"LOC.'$.country' = {where.param(country)}"
    return f"lower(LOC.'$.city') = {where.param(term.lower())}"


def _scope_ok(scope: str) -> str:
    if scope == "worldwide":
        return "LOC.'$.remote_scope' = 'worldwide'"
    if scope == "us":
        return "LOC.'$.remote_scope' NOT LIKE 'country:%'"
    return "1=1"


def _profile_conditions(where: _Where, profile: RoleProfile) -> None:
    """SPEC §10 profile semantics."""
    title_any = [c for c in (where.title_term(t) for t in profile.title_any) if c]
    if title_any:
        where.add("(" + " OR ".join(title_any) + ")")
    for term in profile.title_exclude:
        if condition := where.title_term(term):
            where.add(f"NOT {condition}")
    if profile.seniority_exclude:
        where.add(
            f"(job.seniority IS NULL OR NOT {where.in_list('job.seniority', profile.seniority_exclude)})"
        )
    if profile.max_years_required is not None:
        years = where.param(profile.max_years_required)
        where.add(f"(job.min_years_required IS NULL OR job.min_years_required <= {years})")
    if profile.min_salary is not None:
        where.add(where.pays_at_least(profile.min_salary, unknown_ok=True))
    for term in profile.keywords_exclude:
        where.add(f"NOT {where.contains('job.description_text', term)}")
    if profile.employment_types:
        allowed = [*profile.employment_types, "unknown"]
        where.add(where.in_list("job.employment_type", allowed))
    if profile.remote == "any":
        return
    remote_ok = f"(LOC.'$.remote_type' = 'remote' AND {_scope_ok(profile.remote_scope)})"
    places = [_place_condition(where, t) for t in profile.locations if not _is_remote_metro(t)]
    place_sql = "(" + " OR ".join(places) + ")" if places else "0"
    if profile.remote == "remote_only":
        allowed_here = remote_ok
    elif profile.remote == "remote_or_hybrid":
        allowed_here = f"({remote_ok} OR (LOC.'$.remote_type' = 'hybrid' AND {place_sql}))"
    else:  # onsite_ok
        allowed_here = f"({remote_ok} OR (LOC.'$.remote_type' != 'remote' AND {place_sql}))"
    where.add(_any_location(where, allowed_here))


def _is_remote_metro(term: str) -> bool:
    spec = metros().get(term)
    return bool(spec and spec.get("remote_scope"))


@dataclass
class SearchResult:
    """One page of results plus what the page needs to render them."""

    jobs: list[Job]
    total: int
    filters: SearchFilters
    hint: str | None = None
    postings: dict[int, list[Posting]] = field(default_factory=dict)
    states: dict[int, str] = field(default_factory=dict)
    profile: RoleProfile | None = None
    notices: list[str] = field(default_factory=list)

    @property
    def pages(self) -> int:
        """Number of pages."""
        return max(1, -(-self.total // self.filters.page_size))


def _build_where(
    filters: SearchFilters, now: datetime, tz: tzinfo, profile: RoleProfile | None, blocklist: Sequence[str]
) -> tuple[_Where, str | None, str | None]:
    where = _Where()
    if filters.status:
        where.add(where.in_list("job.status", filters.status))
    else:
        where.add("0")
    if filters.posted_from or filters.posted_to:
        if filters.posted_from:
            start = datetime.combine(filters.posted_from, time.min, tz)
            where.add(f"job.best_posted_at >= {where.param(db_time(start))}")
        if filters.posted_to:
            end = datetime.combine(filters.posted_to + timedelta(days=1), time.min, tz)
            where.add(f"job.best_posted_at < {where.param(db_time(end))}")
    elif (days := POSTED_WITHIN_DAYS[filters.posted_within]) is not None:
        where.add(f"job.best_posted_at >= {where.param(db_time(now - timedelta(days=days)))}")
    if not filters.include_estimated_dates:
        where.add("job.posted_confidence = 'exact'")
    title_any = [c for c in (where.title_term(t) for t in filters.title_include) if c]
    if title_any:
        where.add("(" + " OR ".join(title_any) + ")")
    for term in filters.title_exclude:
        if condition := where.title_term(term):
            where.add(f"NOT {condition}")
    if filters.company_include:
        where.add(
            "(" + " OR ".join(where.contains("job.company_name", t) for t in filters.company_include) + ")"
        )
    for term in (*filters.company_exclude, *blocklist):
        where.add(f"NOT {where.company(term)}")
    if filters.location:
        places = " OR ".join(_place_condition(where, term) for term in filters.location)
        where.add(_any_location(where, f"({places})"))
    if filters.remote:
        where.add(_any_location(where, where.in_list("LOC.'$.remote_type'", filters.remote)))
    if filters.remote_scope != "any":
        where.add(
            _any_location(where, f"(LOC.'$.remote_type' = 'remote' AND {_scope_ok(filters.remote_scope)})")
        )
    if filters.employment_type:
        where.add(where.in_list("job.employment_type", filters.employment_type))
    if filters.seniority:
        where.add(where.in_list("job.seniority", filters.seniority))
    if filters.max_years_required is not None:
        limit = where.param(filters.max_years_required)
        where.add(f"(job.min_years_required IS NULL OR job.min_years_required <= {limit})")
    if filters.salary_min is not None:
        where.add(where.pays_at_least(filters.salary_min, unknown_ok=filters.include_unknown_salary))
    if filters.sources:
        sources = where.in_list("p.source", filters.sources)
        where.add(f"EXISTS (SELECT 1 FROM posting AS p WHERE p.job_id = job.id AND {sources})")
    if filters.verified_only:
        where.add("job.verified = 1")
    if filters.min_score > 0:
        where.add(f"job.score >= {where.param(filters.min_score)}")
    for state in ("dismissed", "saved", "seen"):
        if state in filters.hide:
            where.add(
                "NOT EXISTS (SELECT 1 FROM user_job_state AS s WHERE s.job_id = job.id "
                f"AND s.state = {where.param(state)})"
            )
    if "applied" in filters.hide:
        # "applied" means sent; a job that is only saved in the tracker stays visible (FR-901)
        where.add(
            "NOT EXISTS (SELECT 1 FROM application AS a WHERE a.job_id = job.id AND a.status != 'saved')"
        )
    if filters.hide_staffing:
        where.add("job.is_staffing = 0")
    if profile is not None:
        _profile_conditions(where, profile)
    parsed = parse_query(filters.q)
    if parsed.include:
        where.match_param = where.param(parsed.include)
        where.match_clause = f"job.id IN (SELECT rowid FROM job_fts WHERE job_fts MATCH {where.match_param})"
        where.add(where.match_clause)
    if parsed.exclude:
        where.add(
            f"job.id NOT IN (SELECT rowid FROM job_fts WHERE job_fts MATCH {where.param(parsed.exclude)})"
        )
    keywords = (
        " OR ".join(quote(k) for k in profile.keywords_any) if profile and profile.keywords_any else None
    )
    return where, parsed.include, keywords if keywords else None


def _ordered(filters: SearchFilters, where: _Where, keywords: str | None) -> str:
    """`FROM … WHERE … ORDER BY …` for the chosen sort (AT-SEARCH-09).

    Relevance with a search-box query starts from the full-text index (C3): one pass over the
    matches, each joined to its job by id, with bm25 worked out only for jobs that pass every
    filter. CROSS JOIN keeps SQLite from looping over jobs and probing the index for each one.
    Profile keywords add half their own bm25 as a bonus, from a separate ranked list."""
    if filters.sort == "relevance" and (where.match_param or keywords):
        source, conditions, ranks = "job", where.sql(), []
        if where.match_param:
            source = "job_fts CROSS JOIN job ON job.id = job_fts.rowid"
            conditions = f"job_fts MATCH {where.match_param} AND {where.sql(skip=where.match_clause)}"
            ranks.append(BM25)
        if keywords:
            source += (
                f" LEFT JOIN (SELECT rowid AS rid, {BM25} AS rank FROM job_fts "
                f"WHERE job_fts MATCH {where.param(keywords)}) AS rk ON rk.rid = job.id"
            )
            ranks.append("COALESCE(rk.rank, 0) * 0.5")
        order = f"{' + '.join(ranks)} ASC, job.best_posted_at DESC, job.id DESC"
        return f"FROM {source} WHERE {conditions} ORDER BY {order}"
    orders = {
        "score": "job.score DESC, job.best_posted_at DESC, job.id DESC",
        "salary": "job.salary_annual_max DESC, job.best_posted_at DESC, job.id DESC",
    }
    order = orders.get(filters.sort, "job.best_posted_at DESC, job.score DESC, job.id DESC")
    return f"FROM job WHERE {where.sql()} ORDER BY {order}"


def run_search(
    session: Session,
    filters: SearchFilters,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None = None,
    blocklist: Sequence[str] = (),
) -> SearchResult:
    """Execute a search and load everything the result cards need."""
    notices: list[str] = list(filters.warnings)
    profile = None
    if filters.profile:
        profile = profiles.get(filters.profile) if profiles else None
        if profile is None:
            notices.append(
                f"The role profile {filters.profile!r} can't be found, so nothing matches. "
                "Pick another profile, or Any."
            )
    where, _, keywords = _build_where(filters, now, tz, profile, blocklist)
    if filters.profile and profile is None:  # without its profile, every job would match (P-103)
        where.add("0")
    total = session.execute(text(f"SELECT count(*) FROM job WHERE {where.sql()}"), where.params).scalar_one()
    ids_sql = f"SELECT job.id {_ordered(filters, where, keywords)} LIMIT :limit OFFSET :offset"
    params = {**where.params, "limit": filters.page_size, "offset": filters.offset}
    ids = [row[0] for row in session.execute(text(ids_sql), params)]
    jobs_by_id = {job.id: job for job in session.scalars(select(Job).where(Job.id.in_(ids)))}
    jobs = [jobs_by_id[i] for i in ids if i in jobs_by_id]
    postings: dict[int, list[Posting]] = {i: [] for i in ids}
    for posting in session.scalars(select(Posting).where(Posting.job_id.in_(ids)).order_by(Posting.id)):
        postings[posting.job_id].append(posting)
    states = {
        row.job_id: row.state
        for row in session.scalars(select(UserJobState).where(UserJobState.job_id.in_(ids)))
    }
    hint = parse_query(filters.q).hint
    return SearchResult(
        jobs=jobs,
        total=int(total),
        filters=filters,
        hint=hint,
        postings=postings,
        states=states,
        profile=profile,
        notices=notices,
    )


def matching_jobs_by_company(
    session: Session, profiles: Sequence[RoleProfile], *, now: datetime, tz: tzinfo
) -> dict[int, int]:
    """Open jobs per company that match at least one of `profiles` (FR-302 "matching job count")."""
    seen: dict[int, set[int]] = {}
    base = SearchFilters(posted_within="any", hide=(), status=("open",))
    for profile in profiles:
        where, _, _ = _build_where(base, now, tz, profile, ())
        sql = f"SELECT job.id, job.company_id FROM job WHERE {where.sql()}"
        for job_id, company_id in session.execute(text(sql), where.params):
            if company_id is not None:
                seen.setdefault(int(company_id), set()).add(int(job_id))
    return {company_id: len(ids) for company_id, ids in seen.items()}


def matching_ids(
    session: Session,
    filters: SearchFilters,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None = None,
    blocklist: Sequence[str] = (),
    first_seen_after: datetime | None = None,
    unseen_only: bool = False,
    limit: int | None = None,
) -> list[int]:
    """Job ids a search matches, in its sort order (saved-search counts, triage queues, digests).

    `first_seen_after` keeps jobs found after a moment (FR-606 "new since last viewed");
    `unseen_only` keeps jobs never opened, saved or dismissed (the triage queue, FR-605).
    A search whose profile is gone matches nothing (P-103)."""
    profile = profiles.get(filters.profile) if filters.profile and profiles else None
    if filters.profile and profile is None:
        return []
    where, _, keywords = _build_where(filters, now, tz, profile, blocklist)
    if first_seen_after is not None:
        where.add(f"job.first_seen_at > {where.param(db_time(first_seen_after))}")
    if unseen_only:
        where.add(
            "NOT EXISTS (SELECT 1 FROM user_job_state AS s WHERE s.job_id = job.id AND s.state != 'new')"
        )
    sql = f"SELECT job.id {_ordered(filters, where, keywords)}"
    params = dict(where.params)
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = limit
    return [int(row[0]) for row in session.execute(text(sql), params)]
