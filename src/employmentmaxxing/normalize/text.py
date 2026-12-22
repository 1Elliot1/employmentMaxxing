"""HTML sanitizing and HTML-to-text (FR-406, NFR-SEC-2).

Every third-party description goes through `sanitize_html` before it is stored. Templates may
only render a `SanitizedHtml` unescaped, so sanitizing is enforced by type, not by discipline.
"""

from __future__ import annotations

import html
import re

import nh3

ALLOWED_TAGS = frozenset(
    {"p", "br", "ul", "ol", "li", "strong", "em", "b", "i", "a", "h1", "h2", "h3", "h4", "blockquote"}
)
ALLOWED_ATTRIBUTES = {"a": {"href"}}
URL_SCHEMES = frozenset({"http", "https", "mailto"})

_BLOCK_END = re.compile(r"(?i)<\s*(br\s*/?|/p|/li|/h[1-6]|/blockquote|/div|/tr|/ul|/ol)\s*>")
_LIST_ITEM = re.compile(r"(?i)<\s*li\b[^>]*>")
_SPACES = re.compile(r"[ \t\f\v\u00a0]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


class SanitizedHtml(str):
    """HTML that went through `sanitize_html`. Only that function should construct it."""

    __slots__ = ()


def sanitize_html(raw: str, *, entity_escaped: bool = False) -> SanitizedHtml:
    """Keep only the FR-406 allowlist: no scripts, styles, event handlers or `javascript:` URLs.

    Set `entity_escaped` for sources (Greenhouse) whose HTML arrives entity-encoded.
    """
    text = html.unescape(raw) if entity_escaped else raw
    clean = nh3.clean(
        text,
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(attrs) for tag, attrs in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(URL_SCHEMES),
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    )
    return SanitizedHtml(clean.strip())


def repair_text(text: str) -> str:
    """`text`, with half an emoji (a site that cut a title short leaves one) replaced by "\ufffd":
    neither the database nor a page can hold half a character."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return text


def html_to_text(raw_html: str) -> str:
    """Readable plain text for full-text search: block tags become line breaks, tags are dropped."""
    marked = _LIST_ITEM.sub("\n- ", raw_html)
    marked = _BLOCK_END.sub("\n", marked)
    stripped = nh3.clean(marked, tags=set(), strip_comments=True)
    text = html.unescape(stripped)
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(lines)
    return _BLANK_LINES.sub("\n", joined).strip()


def text_to_html(text: str) -> str:
    """Wrap plain text in escaped <p> blocks (for sources that only give plain text)."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paragraphs)


def looks_like_html(text: str) -> bool:
    """True when `text` contains tags (or entity-escaped tags)."""
    return bool(re.search(r"</?[a-zA-Z][^>]*>|&lt;/?[a-zA-Z]", text))
