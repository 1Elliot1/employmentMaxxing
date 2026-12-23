"""Read careers pages without executing them: links, embeds and schema.org JobPosting JSON-LD.

Uses `ingest/html_parser.py`. Nothing from the page is ever rendered or run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from employmentmaxxing.ingest.html_parser import Attributes, HtmlReader

_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>\\]+")
_JOB_PATH = re.compile(r"(?i)(job|career|position|opening|role|vacanc|posting)")
_MULTI_PART_SUFFIXES = {"co", "com", "org", "net", "ac", "gov", "edu"}
MAX_DEPTH = 60  # levels of JSON-LD; real pages use fewer than ten
_UNSEEN_TAGS = frozenset({"script", "style", "template", "noscript"})
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


@dataclass
class PageScan:
    """What a page contains: every URL (attributes and inline text) and its JSON-LD blocks."""

    urls: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    anchors: list[tuple[str, str]] = field(default_factory=list)  # each link with the words on it
    json_ld: list[Any] = field(default_factory=list)
    title: str = ""  # the page's <title>, whitespace collapsed (P-038 compares it with a board's name)


def join_link(base_url: str, link: str) -> str | None:
    """A link on a page as a full address, or None for one that isn't valid ("http://[oops")."""
    try:
        return urljoin(base_url, link)
    except ValueError:
        return None


class _Scanner(HtmlReader):
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self._based = False  # the page's first <base href> has been read
        self.scan = PageScan()
        self._in_json_ld = False
        self._in_script = False
        self._in_title = False
        self._title: list[str] = []
        self._buffer: list[str] = []
        self._link: tuple[str, str] | None = None  # the open <a>: its address, and a label if it has no text
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: Attributes) -> None:
        values = dict(attrs)
        if tag == "base" and not self._based and (values.get("href") or "").strip():
            self._based = True  # every other link on the page starts from here (P-133)
            self.base_url = join_link(self.base_url, str(values["href"]).strip()) or self.base_url
            return
        for name in ("href", "src", "data-src", "action"):
            value = (values.get(name) or "").strip()
            if not value or value.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                continue
            absolute = join_link(self.base_url, value)
            if absolute is None:  # skip this one, not the rest of the page (P-067)
                continue
            self.scan.urls.append(absolute)
            if tag == "a" and name == "href":
                self.scan.links.append(absolute)
                self._end_link()
                self._link = (absolute, values.get("aria-label") or values.get("title") or "")
        if tag == "title" and not self.scan.title:
            self._in_title = True
        if tag == "script":
            self._in_script = True
            self._in_json_ld = (values.get("type") or "").strip().lower() == "application/ld+json"
            self._buffer = []

    def _end_link(self) -> None:
        if self._link is not None:
            address, label = self._link
            text = " ".join("".join(self._link_text).split()) or label
            self.scan.anchors.append((address, text[:200]))
        self._link, self._link_text = None, []

    def read(self, page: str) -> None:
        """Read the page, counting a link that was never closed."""
        super().read(page)
        self._end_link()

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._end_link()
        if tag == "title" and self._in_title:
            self._in_title = False
            self.scan.title = " ".join("".join(self._title).split())[:300]
        if tag == "script":
            text = "".join(self._buffer)
            if self._in_json_ld:
                self._add_json_ld(text)
            else:
                self.scan.urls.extend(_URL_IN_TEXT.findall(text))
            self._in_script = self._in_json_ld = False
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._buffer.append(data)
        elif self._in_title:
            self._title.append(data)
        elif self._link is not None:
            self._link_text.append(data + " ")

    def _add_json_ld(self, text: str) -> None:
        cleaned = text.strip().removeprefix("<!--").removesuffix("-->").strip()
        cleaned = cleaned.removeprefix("//<![CDATA[").removesuffix("//]]>").strip()
        try:
            data = json.loads(cleaned)
        except (ValueError, RecursionError):  # not JSON, or nested absurdly deep (P-168)
            return
        if not _nested_deeper(data, MAX_DEPTH):
            self.scan.json_ld.append(data)


def _nested_deeper(data: Any, limit: int) -> bool:
    level = [data]
    for _ in range(limit):
        level = [inner for item in level for inner in _inside(item)]
    return bool(level)


def _inside(item: Any) -> list[Any]:
    if isinstance(item, dict):
        return list(item.values())
    return item if isinstance(item, list) else []


def scan_page(html: str, base_url: str) -> PageScan:
    """Parse a page into URLs, links and JSON-LD data."""
    scanner = _Scanner(base_url)
    scanner.read(html)
    return scanner.scan


class _VisibleText(HtmlReader):
    """Collects the text a visitor sees. Inside a hidden element only that element's own tag is
    counted, so a missing end tag hides more of the page, never less."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self._hidden_tag = ""
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: Attributes) -> None:
        if self._hidden_tag:
            self._depth += tag == self._hidden_tag
        elif tag in _VOID_TAGS:
            return
        elif tag in _UNSEEN_TAGS or _is_hidden(dict(attrs)):
            self._hidden_tag, self._depth = tag, 1

    def handle_startendtag(self, tag: str, attrs: Attributes) -> None:
        """`<br/>` opens nothing."""

    def handle_endtag(self, tag: str) -> None:
        if tag == self._hidden_tag:
            self._depth -= 1
            if self._depth == 0:
                self._hidden_tag = ""

    def handle_data(self, data: str) -> None:
        if not self._hidden_tag:
            self.parts.append(data)


def _is_hidden(attrs: dict[str, str | None]) -> bool:
    style = re.sub(r"\s", "", attrs.get("style") or "").lower()
    return "hidden" in attrs or "display:none" in style or "visibility:hidden" in style


def visible_text(html: str) -> str:
    """The words a visitor can read on a page, on one line: no scripts, styles or hidden parts."""
    reader = _VisibleText()
    reader.read(html)
    return " ".join(" ".join(reader.parts).split())


def _walk(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, list):
        for item in node:
            found.extend(_walk(item))
    elif isinstance(node, dict):
        kind = node.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "JobPosting" in kinds:
            found.append(node)
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            if key in node:
                found.extend(_walk(node[key]))
    return found


def job_postings(scan: PageScan) -> list[dict[str, Any]]:
    """Every schema.org JobPosting object on the page (including inside @graph arrays)."""
    postings: list[dict[str, Any]] = []
    for block in scan.json_ld:
        postings.extend(_walk(block))
    return postings


def hiring_company(posting: Mapping[str, Any]) -> str:
    """The employer a JobPosting names, or an empty string."""
    company = posting.get("hiringOrganization")
    if isinstance(company, dict):
        company = company.get("name")
    return " ".join(company.split())[:200] if isinstance(company, str) else ""


def registrable_domain(host: str) -> str:
    """A simple eTLD+1: "careers.acme.co.uk" -> "acme.co.uk", "jobs.acme.com" -> "acme.com"."""
    labels = host.lower().rstrip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _MULTI_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def same_site(url: str, base_url: str) -> bool:
    """True when `url` is on the same registrable domain as `base_url`."""
    host = (urlsplit(url).hostname or "").lower()
    base = registrable_domain(urlsplit(base_url).hostname or "")
    return bool(host) and (host == base or host.endswith("." + base))


def job_links(scan: PageScan, base_url: str, limit: int) -> list[str]:
    """Links from a careers page that look like job pages on the same site."""
    base = base_url.split("#", 1)[0].rstrip("/")
    seen: dict[str, None] = {}
    for link in scan.links:
        clean = link.split("#", 1)[0]
        if clean.rstrip("/") == base or not same_site(clean, base_url):
            continue
        if urlsplit(clean).scheme not in ("http", "https") or not _JOB_PATH.search(urlsplit(clean).path):
            continue
        seen[clean] = None
        if len(seen) >= limit:
            break
    return list(seen)
