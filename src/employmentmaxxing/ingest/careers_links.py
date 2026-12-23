"""Which links on a company's page lead to its jobs? (FR-301, ROADMAP item 1, D-117)

People know a company's website, not its job board. When the page they gave shows no board, detection
follows the site's own "Careers" or "Open roles" link. A link counts when its text, or the last part
of its address, is made only of words such links use ("See all open roles", /join-our-team). A
headline ("Careers in security: a guide") or one job ("Senior Copywriter") has other words in it, so
it doesn't count. Pure functions: no network.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from employmentmaxxing.ingest.html_scan import PageScan, job_links, registrable_domain, same_site
from employmentmaxxing.match.board_names import squash

_LISTS_JOBS = re.compile(r"\b(jobs|openings?|positions|roles|vacanc(y|ies))\b")
_CAREERS = re.compile(r"\bcareers?\b")
_INVITES = re.compile(
    r"\bjoin (us|our|the|team)\b|\bhiring\b|\bwork(ing)? (with|at|for|here)\b|\blife (at|here)\b"
    r"|\b(job|open|current|available|our) opportunities\b"
)
# Every word such a link may have. Anything else (but the company's name) makes it another link.
_WORDS = frozenset(
    re.findall(
        r"\w+",
        """
        jobs opening openings positions roles vacancy vacancies career careers
        join hiring work working life opportunities
        a about all and apply are at available browse check come culture current explore find for
        here in index job learn list listing listings more now of open our out page people
        professional re search see team teams the to today us view we with your
        """,
    )
)
# Parts of a site that write about jobs, or sell something called "jobs", rather than list them.
_ELSEWHERE = frozenset(
    re.findall(
        r"\S+",
        """
        article articles blog blogs case-studies customers docs documentation events features help
        insights legal news press privacy product products resources solutions stories support
        """,
    )
)
_WORD = re.compile(r"[a-z]+")
_PAGE_ENDING = re.compile(r"\.(html?|php|aspx?)$")
MIN_NAME = 4  # a shorter name ("ro", "hp") turns up inside unrelated domains


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def link_key(url: str) -> str:
    """The form addresses are compared in: no scheme, "www.", query, fragment or trailing slash."""
    return _host(url) + urlsplit(url).path.rstrip("/").lower()


def _segments(url: str) -> list[str]:
    return [part.lower() for part in urlsplit(url).path.split("/") if part]


def _elsewhere(url: str) -> bool:
    return any(part in _ELSEWHERE for part in _segments(url))


def _rank(text: str, own_name: str = "") -> int | None:
    """0 for a list of jobs, 1 for a careers page, 2 for "join us"; None for anything else."""
    words = _WORD.findall(text.lower())
    others = "".join(word for word in words if word not in _WORDS)
    if others and others != own_name:
        return None
    plain = " ".join(word if word in _WORDS else "us" for word in words)  # "Join Globex" -> "join us"
    for rank, pattern in enumerate((_LISTS_JOBS, _CAREERS, _INVITES)):
        if pattern.search(plain):
            return rank
    return None


def _address_rank(url: str) -> int | None:
    segments = _segments(url)
    if segments:
        return _rank(_PAGE_ENDING.sub("", segments[-1]))
    first_label = (urlsplit(url).hostname or "").split(".")[0]
    return 1 if first_label in ("careers", "jobs") else None


def _own_name(url: str) -> str:
    """The name in a site's domain: "www.globex.co.uk" -> "globex"."""
    return squash(registrable_domain(urlsplit(url).hostname or "").split(".")[0])


def _company_site(link: str, page_url: str, start_url: str) -> bool:
    """The same site as the start, the same host as the page, or a domain with the company's name in
    it, such as globexcareers.com for globex.com. Only the page's host, because a careers page hosted
    at globex.some-vendor.com also links to that vendor's own jobs."""
    if same_site(link, start_url) or _host(link) == _host(page_url):
        return True
    name = _own_name(start_url)
    return len(name) >= MIN_NAME and name in _own_name(link)


def careers_links(scan: PageScan, page_url: str, start_url: str, limit: int = 3) -> list[str]:
    """The page's links to the company's own careers pages, the likeliest to list jobs first."""
    name = _own_name(start_url)
    found: dict[str, tuple[int, str]] = {}
    for link, text in scan.anchors:
        parts = urlsplit(link)
        if parts.scheme not in ("http", "https") or _elsewhere(link):
            continue
        if link_key(link) == link_key(page_url) or not _company_site(link, page_url, start_url):
            continue
        ranks = [rank for rank in (_address_rank(link), _rank(text, name)) if rank is not None]
        if ranks and min(ranks) < found.get(link_key(link), (9, ""))[0]:
            found[link_key(link)] = (min(ranks), urlunsplit(parts._replace(fragment="")))
    return [link for _, link in sorted(found.values(), key=lambda item: item[0])[:limit]]


def job_pages(scan: PageScan, page_url: str, limit: int = 1000) -> list[str]:
    """The page's links that look like single jobs: `job_links` without lists of jobs and articles."""
    links = job_links(scan, page_url, limit)
    return [link for link in links if _address_rank(link) is None and not _elsewhere(link)]
