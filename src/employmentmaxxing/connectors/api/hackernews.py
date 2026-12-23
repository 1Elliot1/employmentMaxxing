"""Hacker News "Who is hiring?" connector (docs/SOURCES.md -> "Hacker News").

On the first weekday of each month the `whoishiring` account posts "Ask HN: Who is hiring? (<Month>
<Year>)". Each top-level comment is one company's post, usually written by a founder or hiring manager,
that starts with a header line such as "Acme | Security Engineer | New York, NY | ONSITE | $150k |
https://acme.example". The HN Search API (by Algolia, free, no key) finds the newest thread and returns
it whole in one request.

A thread holds about 230 posts of every kind of tech job, so only posts that name a role from a profile
are kept (D-108): a header part, or a short line in the body (posts often list their open roles), must
contain one of the profile's title terms, and that role becomes the posting's title. That keeps the
board links in unrelated posts out of discovery (P-045). One posting per post; the whole post is the
description. `created_at` is when the post went up: `approx`, since companies post the same jobs again
every month.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from employmentmaxxing.connectors.api.common import salary_from_text
from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
)
from employmentmaxxing.errors import SourceError
from employmentmaxxing.match.ats_urls import parse_ats_board_url, parse_ats_job_url
from employmentmaxxing.normalize.dates import parse_iso
from employmentmaxxing.normalize.geo import (
    HYBRID_WORDS,
    ONSITE_WORDS,
    REMOTE_WORDS,
    has_any,
    is_only_location,
    looks_like_location,
)
from employmentmaxxing.normalize.titles import has_term, normalize_title

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

SEARCH = "https://hn.algolia.com/api/v1/search_by_date"
ITEM = "https://hn.algolia.com/api/v1/items/"
HOST = "hn.algolia.com"
POST_URL = "https://news.ycombinator.com/item?id="
THREAD_TITLE = "ask hn: who is hiring?"
UNKNOWN_COMPANY = "Unknown (Hacker News)"
ROLE_KEY = "matched_role"  # added to each kept post by `fetch` (see `find_role`)
LINK_KEY = "matched_link"
MAX_LINE_CHARS = 90
MAX_LINE_WORDS = 12
MAX_COMPANY_WORDS = 6
MAX_PLACE_CHARS = 80
MAX_EMPLOYMENT_WORDS = 4
MIN_LINK_HOST = 4

_TAG = re.compile(r"<[^<>]+>")
_SPACES = re.compile(r"[ \t]{2,}")
MAX_POST = 20_000  # characters read of one post; real ones stay under 5,000
MAX_HEADER = 500
_PARAGRAPH = re.compile(r"(?i)<p>")
_HREF = re.compile(r'(?i)href="([^"]+)"')
_URL = re.compile(r"https?://\S+")
# Header separators, most common first: "|", then dashes and bullets with spaces round them.
_SEPARATORS = (
    re.compile(r"\s*\|\s*"),
    re.compile(r"\s+(?:--|[\u2014\u2013\u2022\u00b7])\s+"),
    re.compile(r"\s+-\s+"),
)
# Where a role line stops naming the role: a dash or colon followed by details, or a link.
_SEGMENTS = re.compile(r"\s+(?:--?|[\u2013\u2014])\s+|:\s+|\s*https?://\S*")
_ROLES = re.compile(r"\s*(?:[,;&+]|\band\b|\bor\b)\s*", re.IGNORECASE)
_BULLET = re.compile(r"^[^\w(]+")
_PROSE = re.compile(
    r"(?i)^(?:experience|familiarity|knowledge|you|we|we're|our|strong|must|ability|background|"
    r"proficiency|apply|email|contact|please|interested|looking)\b"
)
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_SALARY = re.compile(r"[$\u20ac\u00a3\u00a5]\s?\d|\b\d+(?:\.\d+)?\s?[kK]\b|\b\d{2,3},\d{3}\b")
_EMPLOYMENT = re.compile(
    r"(?i)\b(?:full[- ]?time|part[- ]?time|contract(?:or)?|freelance|internships?|interns?)\b"
)
_HIRING = re.compile(r"(?i)^(.+?)\s+(?:is\s+hiring|are\s+hiring)\b")
_MODE_ONLY = re.compile(r"(?i)^(?:remote|onsite|on-site|hybrid|in[- ]office|\s|/|,|&|or|and)+$")
# The plain work-mode words: the shared list's "distributed" and "virtual" also name roles
# ("Distributed Systems Engineer"), which HN headers are full of.
_REMOTE_WORDS = tuple(word for word in REMOTE_WORDS if word not in ("distributed", "virtual"))
_JOB_PATH = re.compile(r"(?i)job|career|position|opening|apply|join|hiring|work-with-us")


def wants_hackernews(profile: RoleProfile) -> bool:
    """On unless the profile turns it off: only posts naming one of its roles are kept (D-108)."""
    return profile.sources.get("hackernews") is not False


def profile_terms(profiles: Sequence[RoleProfile]) -> list[str]:
    """Normalized title terms of the profiles that read Hacker News, in profile order."""
    terms: dict[str, None] = {}
    for profile in profiles:
        if wants_hackernews(profile):
            for term in profile.title_any:
                normalized = normalize_title(term)
                if normalized:
                    terms[normalized] = None
    return list(terms)


def latest_thread(body: Any) -> str | None:
    """The newest "Ask HN: Who is hiring?" story id among the search hits."""
    hits = body.get("hits") if isinstance(body, Mapping) else None
    threads = [
        hit
        for hit in hits or []
        if isinstance(hit, Mapping)
        and str(hit.get("title") or "").casefold().startswith(THREAD_TITLE)
        and hit.get("objectID")
    ]
    if not threads:
        return None
    newest = max(threads, key=lambda hit: str(hit.get("created_at") or ""))  # ISO sorts by time
    return str(newest["objectID"])


def paragraphs(text: str) -> list[str]:
    """A post's paragraphs as plain text (HN separates them with `<p>`; entities are escaped)."""
    parts = _PARAGRAPH.split(text[:MAX_POST])
    return [_SPACES.sub(" ", html.unescape(_TAG.sub("", part))).strip() for part in parts]


def links(text: str) -> list[str]:
    """Every link in a post (`&#x2F;` unescaped), leaving out email addresses and HN itself."""
    found: list[str] = []
    for href in _HREF.findall(text):
        url = html.unescape(href).strip()
        host = (urlsplit(url).hostname or "").lower()
        if url.lower().startswith(("http://", "https://")) and not host.endswith("ycombinator.com"):
            found.append(url)
    return list(dict.fromkeys(found))


def header_line(text: str) -> str:
    """The first line of the post: the "Company | Role | Location | ..." line HN asks for."""
    first = paragraphs(text)[0] if text else ""
    return first.split("\n", 1)[0].strip()[:MAX_HEADER]


def header_parts(line: str) -> list[str]:
    """Split the header on the first separator that splits it ("|", then dashes and bullets)."""
    for separator in _SEPARATORS:
        parts = [part.strip(" *") for part in separator.split(line)]
        parts = [part for part in parts if part]
        if len(parts) > 1:
            return parts
    whole = line.strip(" *")
    return [whole] if whole else []


def is_role_line(line: str) -> bool:
    """A short line that isn't a sentence: "Detection Engineer (remote)", not "We need a ...".

    Links don't count towards its length, and a shortened link's "..." isn't a full stop."""
    bare = _URL.sub("", line).strip()
    return (
        0 < len(bare) <= MAX_LINE_CHARS
        and len(bare.split()) <= MAX_LINE_WORDS
        and not bare.endswith((".", "?", "!"))
        and not _PROSE.match(bare)
    )


def role_lines(text: str) -> Iterator[str]:
    """Where a post names its roles: the header's parts after the company, then short body lines.

    A header that doesn't split into parts is read like a body line."""
    paras = paragraphs(text)
    first_lines = paras[0].split("\n") if paras else []
    parts = header_parts(first_lines[0]) if first_lines else []
    body = [*first_lines[1:], *paras[1:]]
    if len(parts) > 1:
        yield from parts[1:]
    else:
        body = [*parts, *body]
    for block in body:
        for raw_line in block.split("\n"):
            line = _BULLET.sub("", raw_line).strip()
            if is_role_line(line):
                yield line


def clean_role(text: str) -> str:
    """Trim a role: drop a bracket left open and stray punctuation at either end."""
    for opening, closing in (("(", ")"), ("[", "]")):
        if text.count(opening) > text.count(closing):
            text = text[: text.rfind(opening)]
    return text.strip(" -:,;|*/\u2013\u2014")


def find_role(text: str, terms: Sequence[str]) -> tuple[str, str] | None:
    """(role, the line it came from) for the first role naming one of `terms`, else None."""
    for line in role_lines(text):
        for segment in _SEGMENTS.split(line):
            segment = clean_role(segment)
            if not segment:
                continue
            pieces = [clean_role(piece) for piece in _ROLES.split(segment)]
            for piece in [*pieces, segment]:  # whole segment last: "detection and response" has "and"
                normalized = normalize_title(piece) if piece else ""
                if normalized and any(has_term(normalized, term) for term in terms):
                    return piece, line
    return None


def role_link(line: str, post_links: Sequence[str]) -> str | None:
    """The post's link shown on a role line (HN shortens long link text, so match its start)."""
    for shown in _URL.findall(line):
        stem = shown.rstrip(".,;)")
        if len(urlsplit(stem).netloc) < MIN_LINK_HOST:
            continue  # "https://..." alone could match any link
        for url in post_links:
            if url.startswith(stem):
                return url
    return None


def employer_link(post_links: Sequence[str]) -> str | None:
    """The best link to the employer's own posting: a job board first, then a jobs or careers page."""
    for url in post_links:
        if parse_ats_job_url(url) is not None or parse_ats_board_url(url) is not None:
            return url
    for url in post_links:
        if _JOB_PATH.search(urlsplit(url).path):
            return url
    return None


def company_of(parts: Sequence[str]) -> str:
    """The header's first part without "(YC S22)"-style notes; unknown if the header has no parts."""
    if len(parts) < 2:
        return UNKNOWN_COMPANY
    name = _URL.sub("", _BRACKETS.sub("", parts[0])).strip(" *:,")
    hiring = _HIRING.match(name)
    if hiring:
        name = hiring.group(1)
    if not name or len(name.split()) > MAX_COMPANY_WORDS or is_only_location(name):
        return UNKNOWN_COMPANY
    return name


def other_parts(parts: Sequence[str], role: str = "") -> list[str]:
    """The header's parts after the company, without the one the role came from: "Distributed
    Systems Engineer" names neither a place nor remote work."""
    wanted = role.casefold()
    return [part for part in parts[1:] if not (wanted and wanted in part.casefold())]


def header_places(parts: Sequence[str], role: str = "") -> list[str]:
    """Header parts that name a place or work mode ("New York, NY", "REMOTE (US)")."""
    return [
        part
        for part in other_parts(parts, role)
        if len(part) <= MAX_PLACE_CHARS and not _SALARY.search(part) and looks_like_location(part)
    ]


def work_mode(texts: Sequence[str]) -> RemoteType | None:
    """REMOTE, HYBRID or ONSITE when these header parts name exactly one of them."""
    text = " ".join(texts)
    modes = [
        mode
        for mode, words in (
            (RemoteType.REMOTE, _REMOTE_WORDS),
            (RemoteType.HYBRID, HYBRID_WORDS),
            (RemoteType.ONSITE, ONSITE_WORDS),
        )
        if has_any(text, words)
    ]
    return modes[0] if len(modes) == 1 else None


def places_of(places: Sequence[str], mode: RemoteType | None) -> list[str]:
    """The places to store: a bare "ONSITE" next to a real place is left out when `mode` already
    says so; with no single mode ("REMOTE or ONSITE") it stays for the location parser."""
    named = [place for place in places if not _MODE_ONLY.match(place)]
    return named if named and mode is not None else list(places)


def salary_part(parts: Sequence[str]) -> str | None:
    """The header part that gives pay ("$150k-$180k + equity")."""
    return next((part for part in parts[1:] if _SALARY.search(part)), None)


def employment_type(parts: Sequence[str]) -> str | None:
    """ "Full-time", "Contract" or "Intern" from a short header part."""
    for part in parts[1:]:
        found = _EMPLOYMENT.search(part)
        if found and len(part.split()) <= MAX_EMPLOYMENT_WORDS:
            return found.group(0)
    return None


class HackerNewsConnector(BaseConnector):
    """The newest "Who is hiring?" thread, keeping posts that name a role from a profile."""

    id = "hackernews"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Hacker News",
        attribution_url="https://news.ycombinator.com/submitted?id=whoishiring",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(days=1),
        good_for='The monthly "Who is hiring?" thread: tech jobs posted by founders and hiring '
        "managers, many remote. Only posts naming a role from your profiles are kept.",
        hosts=(HOST,),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """One target, the newest thread, with the title terms of the profiles that read it."""
        terms = profile_terms(profiles)
        return [FetchTarget.for_query("latest thread", meta={"terms": tuple(terms)})] if terms else []

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Two requests: find the newest thread, then read it whole; yield the posts that match."""
        found = await ctx.http.get_json(SEARCH, params={"tags": "story,author_whoishiring", "hitsPerPage": 6})
        story = latest_thread(found)
        if story is None:
            raise SourceError('hackernews: no "Who is hiring?" thread among the latest posts')
        thread = await ctx.http.get_json(ITEM + story)
        posts = thread.get("children") if isinstance(thread, Mapping) else None
        if not isinstance(posts, list):
            raise SourceError("hackernews: the thread has no list of posts")
        terms = tuple(str(term) for term in target.meta.get("terms") or ())
        for post in posts:
            if not isinstance(post, Mapping) or post.get("id") is None or not post.get("text"):
                continue  # deleted posts keep their place but lose their text
            text = str(post["text"])
            match = find_role(text, terms)
            if match is None:
                continue
            role, line = match
            data = {key: value for key, value in post.items() if key != "children"}  # replies
            data[ROLE_KEY] = role
            data[LINK_KEY] = role_link(line, links(text))
            yield RawPosting(data=data, url=POST_URL + str(post["id"]))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one kept post."""
        item = raw.data
        text = str(item.get("text") or "")
        parts = header_parts(header_line(text))
        role = str(item.get(ROLE_KEY) or "") or (parts[1] if len(parts) > 1 else header_line(text))
        url = POST_URL + str(item["id"])
        direct = str(item.get(LINK_KEY) or "") or employer_link(links(text))
        places = header_places(parts, role)
        mode = work_mode(other_parts(parts, role))
        published = parse_iso(item.get("created_at"))
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=role[:200],
            company_name=company_of(parts),
            url=url,
            apply_url=direct or url,
            direct_url=direct,
            locations_raw=tuple(places_of(places, mode)),
            remote_hint=mode,
            employment_type_raw=employment_type(parts),
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("created_at") if published else None,
            description_html=text,
            raw=item,
            **salary_from_text(salary_part(parts)),
        )
