"""Recognize ATS boards and jobs from URLs (FR-301 detection step 1, FR-303 discovery, FR-407 rule 1).

Pure functions: no network. `AtsJobRef.key` matches `Posting.ats_ref` for postings fetched from
that ATS, so a link found anywhere ties back to the employer's own posting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

_GREENHOUSE_HOSTS = {
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io",
    "job-boards.eu.greenhouse.io",
}
_LEVER_HOSTS = {"jobs.lever.co": "global", "jobs.eu.lever.co": "eu"}
_LEVER_API = {"api.lever.co": "global", "api.eu.lever.co": "eu"}
_SR_HOSTS = {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"}
_WORKABLE_RESERVED = {"www", "apply", "help", "resources", "jobs", "api", "careers"}
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
_WORKDAY_HOST = re.compile(r"^(?P<tenant>[a-z0-9-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com$")
_WORKDAY_SITE_HOST = re.compile(r"^(?P<wd>wd\d+)\.myworkdaysite\.com$")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Oracle Recruiting Cloud: {pod}.fa.oraclecloud.com or {pod}.fa.{dc}.oraclecloud.com.
_ORACLE_HOST = re.compile(r"^(?P<pod>[a-z0-9-]+)\.fa(?:\.[a-z0-9-]+)?\.oraclecloud\.com$")
# BambooHR: each company has {slug}.bamboohr.com; its careers site is /careers (older links: /jobs,
# and the embed widget loads /js/embed.js from the same host).
_BAMBOOHR_HOST = re.compile(r"^(?P<slug>[a-z0-9][a-z0-9-]*)\.bamboohr\.com$")
_BAMBOOHR_RESERVED = {
    "www",
    "api",
    "app",
    "help",
    "partners",
    "marketplace",
    "status",
    "blog",
    "developers",
    # P-028: BambooHR's own file and image hosts, which careers pages load scripts and logos from.
    "cdn",
    "assets",
    "images",
    "img",
    "media",
    "resources",
    "fonts",
    "files",
}
# Teamtailor: each company's career site is {slug}.teamtailor.com, or {slug}.na.teamtailor.com for
# North American companies (slug "name.na"); job pages are /jobs/{id}-{title}.
_TEAMTAILOR_HOST = re.compile(r"^(?P<slug>[a-z0-9][a-z0-9-]*(?:\.[a-z]{2})?)\.teamtailor\.com$")
_TEAMTAILOR_RESERVED = {
    "www",
    "api",
    "app",
    "help",
    "support",
    "partner",
    "partners",
    "docs",
    "developer",
    "developers",
    "status",
    "blog",
    "academy",
    "marketplace",
    "community",
    "assets",
    "na",
    "eu",
}

# Jobvite: https://jobs.jobvite.com/{slug}/jobs (older links: /careers/{slug}/...); jobs are /{slug}/job/{id}.
_JOBVITE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_JOBVITE_RESERVED = {
    "api",
    "static",
    "assets",
    "css",
    "js",
    "images",
    "img",
    "fonts",
    "search",
    "jobs",
    "job",
}

# Seen on careers pages, but not supported yet (shown as "detected but unsupported").
UNSUPPORTED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("icims", re.compile(r"(^|\.)icims\.com$")),
    ("recruitee", re.compile(r"(^|\.)recruitee\.com$")),
    ("rippling", re.compile(r"^ats\.rippling\.com$")),
    ("paylocity", re.compile(r"(^|\.)paylocity\.com$")),
    ("ukg", re.compile(r"(^|\.)(ultipro\.com|ukg\.net)$")),
    ("taleo", re.compile(r"(^|\.)taleo\.net$")),
    ("successfactors", re.compile(r"(^|\.)(successfactors\.(com|eu)|sapsf\.(com|eu))$")),
    ("eightfold", re.compile(r"(^|\.)eightfold\.ai$")),
)

# How each unsupported platform is named in messages.
UNSUPPORTED_NAMES: dict[str, str] = {
    "icims": "iCIMS",
    "recruitee": "Recruitee",
    "rippling": "Rippling",
    "paylocity": "Paylocity",
    "ukg": "UKG",
    "taleo": "Oracle Taleo",
    "successfactors": "SAP SuccessFactors",
    "eightfold": "Eightfold",
}


@dataclass(frozen=True)
class AtsJobRef:
    """An ATS job identified by a URL. `slug` is None when only the job id is known (gh_jid)."""

    ats: str
    slug: str | None
    job_id: str

    @property
    def key(self) -> str:
        """The value stored in `Posting.ats_ref`."""
        return f"{self.ats}:{self.job_id}"


@dataclass(frozen=True)
class AtsBoard:
    """A company's board on a supported ATS."""

    ats: str
    slug: str
    board_url: str
    meta: dict[str, Any] = field(default_factory=dict)


def _split(url: str | None) -> tuple[str, list[str], dict[str, list[str]]] | None:
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https", ""):
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    return host, [s for s in parts.path.split("/") if s], parse_qs(parts.query)


def _ok(slug: str | None) -> bool:
    return bool(slug and _SLUG.match(slug))


def _workday(host: str, segments: list[str]) -> tuple[str, str, str, list[str]] | None:
    """(tenant, wd_host, site, rest-of-path) for either Workday URL form."""
    match = _WORKDAY_HOST.match(host)
    if match:
        tenant, wd = match.group("tenant"), match.group("wd")
        rest = list(segments)
        if rest[:2] == ["wday", "cxs"] and len(rest) >= 4:
            return tenant, wd, rest[3], rest[4:]
        if rest and _LOCALE.match(rest[0]):
            rest = rest[1:]
        if not rest:
            return None
        return tenant, wd, rest[0], rest[1:]
    match = _WORKDAY_SITE_HOST.match(host)
    if match:
        rest = list(segments)
        if rest and _LOCALE.match(rest[0]):
            rest = rest[1:]
        if len(rest) >= 3 and rest[0] == "recruiting":
            return rest[1], match.group("wd"), rest[2], rest[3:]
    return None


def _oracle(host: str, segments: list[str]) -> tuple[str, str, str, list[str]] | None:
    """(pod, lang, site, rest-of-path) for an Oracle Candidate Experience URL."""
    match = _ORACLE_HOST.match(host)
    if not match or segments[:2] != ["hcmUI", "CandidateExperience"]:
        return None
    rest = segments[2:]
    lang = "en"
    if rest and rest[0] != "sites":
        lang, rest = rest[0], rest[1:]
    if len(rest) < 2 or rest[0] != "sites" or not _ok(rest[1]):
        return None
    return match.group("pod"), lang, rest[1], rest[2:]


def _bamboohr(host: str) -> str | None:
    """The company slug of a BambooHR host, or None."""
    match = _BAMBOOHR_HOST.match(host)
    if match is None or match.group("slug") in _BAMBOOHR_RESERVED:
        return None
    if match.group("slug").startswith("static"):  # P-028: staticfe.bamboohr.com and the like
        return None
    return match.group("slug")


def _teamtailor(host: str) -> str | None:
    """The company slug of a Teamtailor career-site host ("acme" or "acme.na"), or None."""
    match = _TEAMTAILOR_HOST.match(host)
    if match is None or match.group("slug").split(".")[0] in _TEAMTAILOR_RESERVED:
        return None
    return match.group("slug")


def _jobvite(host: str, segments: list[str]) -> tuple[str, list[str]] | None:
    """(company slug, rest of the path) for a jobs.jobvite.com link, or None."""
    if host != "jobs.jobvite.com" or not segments:
        return None
    rest = segments[1:] if segments[0].lower() == "careers" else segments
    slug = rest[0].lower() if rest else ""
    if not _JOBVITE_SLUG.match(slug) or slug in _JOBVITE_RESERVED:
        return None
    return slug, rest[1:]


def parse_ats_board_url(url: str | None) -> AtsBoard | None:
    """The board a careers/ATS URL points at, for any supported ATS."""
    split = _split(url)
    if split is None:
        return None
    host, seg, query = split
    if host in _GREENHOUSE_HOSTS:
        token = query.get("for", [None])[0] if seg[:1] == ["embed"] else (seg[0] if seg else None)
        if _ok(token):
            return AtsBoard("greenhouse", str(token), f"https://boards.greenhouse.io/{token}")
    if host == "boards-api.greenhouse.io" and len(seg) >= 3 and seg[:2] == ["v1", "boards"] and _ok(seg[2]):
        return AtsBoard("greenhouse", seg[2], f"https://boards.greenhouse.io/{seg[2]}")
    if host in _LEVER_HOSTS and seg and _ok(seg[0]):
        region = _LEVER_HOSTS[host]
        return AtsBoard(
            "lever", seg[0], f"https://{host}/{seg[0]}", {"region": region} if region == "eu" else {}
        )
    if host in _LEVER_API and len(seg) >= 3 and seg[:2] == ["v0", "postings"] and _ok(seg[2]):
        region = _LEVER_API[host]
        web = "jobs.eu.lever.co" if region == "eu" else "jobs.lever.co"
        return AtsBoard(
            "lever", seg[2], f"https://{web}/{seg[2]}", {"region": region} if region == "eu" else {}
        )
    if host == "jobs.ashbyhq.com" and seg and _ok(seg[0]):
        return AtsBoard("ashby", seg[0], f"https://jobs.ashbyhq.com/{seg[0]}")
    if (
        host == "api.ashbyhq.com"
        and len(seg) >= 3
        and seg[:2] == ["posting-api", "job-board"]
        and _ok(seg[2])
    ):
        return AtsBoard("ashby", seg[2], f"https://jobs.ashbyhq.com/{seg[2]}")
    if host in _SR_HOSTS and seg and _ok(seg[0]):
        return AtsBoard("smartrecruiters", seg[0], f"https://jobs.smartrecruiters.com/{seg[0]}")
    if host == "api.smartrecruiters.com" and len(seg) >= 3 and seg[:2] == ["v1", "companies"] and _ok(seg[2]):
        return AtsBoard("smartrecruiters", seg[2], f"https://jobs.smartrecruiters.com/{seg[2]}")
    if host == "apply.workable.com":
        slug = (
            seg[4]
            if seg[:4] == ["api", "v1", "widget", "accounts"] and len(seg) > 4
            else (seg[0] if seg else None)
        )
        if _ok(slug) and slug not in ("api", "j"):
            return AtsBoard("workable", str(slug), f"https://apply.workable.com/{slug}/")
    if host == "www.workable.com" and len(seg) >= 3 and seg[:2] == ["api", "accounts"] and _ok(seg[2]):
        return AtsBoard("workable", seg[2], f"https://apply.workable.com/{seg[2]}/")
    if host.endswith(".workable.com") and host.count(".") == 2:
        slug = host.split(".")[0]
        if slug not in _WORKABLE_RESERVED:
            return AtsBoard("workable", slug, f"https://apply.workable.com/{slug}/")
    workday = _workday(host, seg)
    if workday is not None:
        tenant, wd, site, _ = workday
        meta = {"tenant": tenant, "wd_host": wd, "site": site}
        return AtsBoard(
            "workday", f"{tenant}/{site}", f"https://{tenant}.{wd}.myworkdayjobs.com/{site}", meta
        )
    bamboo = _bamboohr(host)
    if bamboo is not None:  # any link to a company's subdomain (careers, jobs, the embed script)
        return AtsBoard("bamboohr", bamboo, f"https://{bamboo}.bamboohr.com/careers")
    jobvite = _jobvite(host, seg)
    if jobvite is not None:  # any page of a company's careers site
        return AtsBoard("jobvite", jobvite[0], f"https://jobs.jobvite.com/{jobvite[0]}/jobs")
    teamtailor = _teamtailor(host)
    if teamtailor is not None:  # any page of a company's career site
        return AtsBoard("teamtailor", teamtailor, f"https://{teamtailor}.teamtailor.com/jobs")
    oracle = _oracle(host, seg)
    if oracle is not None:
        pod, lang, site, _ = oracle
        return AtsBoard(
            "oracle",
            f"{pod}/{site}",
            f"https://{host}/hcmUI/CandidateExperience/{lang}/sites/{site}/jobs",
            {"host": host, "site": site, "lang": lang},
        )
    return None


def parse_ats_job_url(url: str | None) -> AtsJobRef | None:
    """A specific ATS job behind a URL (Greenhouse also via any `?gh_jid=`)."""
    split = _split(url)
    if split is None:
        return None
    host, seg, query = split
    if host in _GREENHOUSE_HOSTS:
        if seg[:1] == ["embed"]:
            slug, token = query.get("for", [None])[0], query.get("token", [""])[0]
            if token.isdigit():
                return AtsJobRef("greenhouse", slug, token)
        elif len(seg) >= 3 and seg[1] == "jobs" and seg[2].isdigit():
            return AtsJobRef("greenhouse", seg[0], seg[2])
    gh_jid = query.get("gh_jid", [""])[0]
    if gh_jid.isdigit():
        return AtsJobRef("greenhouse", None, gh_jid)
    if host in _LEVER_HOSTS and len(seg) >= 2 and _UUID.match(seg[1]):
        return AtsJobRef("lever", seg[0], seg[1].lower())
    if host == "jobs.ashbyhq.com" and len(seg) >= 2 and _UUID.match(seg[1]):
        return AtsJobRef("ashby", seg[0], seg[1].lower())
    if host in _SR_HOSTS and len(seg) >= 2:
        job_id = seg[1].split("-", 1)[0]
        if job_id.isdigit():
            return AtsJobRef("smartrecruiters", seg[0], job_id)
    if host == "apply.workable.com" and len(seg) >= 2 and seg[0] == "j":
        return AtsJobRef("workable", None, seg[1])
    if host == "apply.workable.com" and len(seg) >= 3 and seg[1] == "j":
        return AtsJobRef("workable", seg[0], seg[2])
    if host.endswith(".workable.com") and len(seg) >= 2 and seg[0] == "j":
        slug = host.split(".")[0]
        if slug not in _WORKABLE_RESERVED:
            return AtsJobRef("workable", slug, seg[1])
    workday = _workday(host, seg)
    if workday is not None:
        tenant, _, site, rest = workday
        if rest and rest[0] == "job":
            return AtsJobRef("workday", f"{tenant}/{site}", f"{tenant}:/" + "/".join(rest))
    oracle = _oracle(host, seg)
    if oracle is not None:
        pod, _, site, rest = oracle
        if len(rest) >= 2 and rest[0] == "job" and rest[1].isdigit():
            return AtsJobRef("oracle", f"{pod}/{site}", f"{pod}:{rest[1]}")
        if len(rest) >= 3 and rest[:2] == ["requisitions", "preview"] and rest[2].isdigit():
            return AtsJobRef("oracle", f"{pod}/{site}", f"{pod}:{rest[2]}")
    bamboo = _bamboohr(host)
    if bamboo is not None:
        if seg[:2] == ["jobs", "view.php"]:
            job_id = query.get("id", [""])[0]
        else:
            job_id = seg[1] if len(seg) >= 2 and seg[0] == "careers" else ""
        if job_id.isdigit():
            return AtsJobRef("bamboohr", bamboo, f"{bamboo}:{job_id}")
    teamtailor = _teamtailor(host)
    if teamtailor is not None and len(seg) >= 2 and seg[0] == "jobs":
        job_id = seg[1].split("-", 1)[0]
        if job_id.isdigit():
            return AtsJobRef("teamtailor", teamtailor, f"{teamtailor}:{job_id}")
    jobvite = _jobvite(host, seg)
    if jobvite is not None:
        slug, rest = jobvite
        if len(rest) >= 2 and rest[0] == "job" and rest[1].isalnum():
            return AtsJobRef("jobvite", slug, f"{slug}:{rest[1]}")
    return None


def unsupported_ats(url: str | None) -> str | None:
    """The name of a known-but-unsupported ATS hosting this URL, if any."""
    split = _split(url)
    if split is None:
        return None
    host = split[0]
    for name, pattern in UNSUPPORTED:
        if pattern.search(host):
            return name
    return None
