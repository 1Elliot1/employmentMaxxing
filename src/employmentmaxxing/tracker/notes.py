"""Application notes are Markdown, rendered and then sanitized (FR-903, AT-SEC-06)."""

from __future__ import annotations

from markdown_it import MarkdownIt

from employmentmaxxing.normalize.text import SanitizedHtml, sanitize_html

# "html": False makes raw HTML in notes show as text; sanitize_html is the second wall.
_MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})


def render_notes(text: str | None) -> SanitizedHtml:
    """Notes as safe HTML: paragraphs, lists, emphasis and http(s)/mailto links only."""
    if not text or not text.strip():
        return SanitizedHtml("")
    return sanitize_html(_MARKDOWN.render(text))
