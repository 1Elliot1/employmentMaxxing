"""A small HTML reader whose time grows in step with the page, whatever the page contains.

The standard library's `html.parser` starts again at every unfinished tag, so 40 kB of `<a <a <a`
kept the app busy for more than 40 seconds (P-127). This one never looks at a character more than a
fixed number of times. It follows browsers on broken pages: a tag, quote or comment that never ends
swallows the rest of the page. Nothing from the page is ever rendered or run.
"""

from __future__ import annotations

import html
import re

Attributes = list[tuple[str, str | None]]

# Elements whose content is text up to their own end tag. In the second group "&amp;" still means "&".
_RAW_TEXT = frozenset({"script", "style"})
_PLAIN_TEXT = frozenset({"title", "textarea"})
_TAG_NAME = re.compile(r"[a-zA-Z][^\s/>\x00]*")
_GAP = re.compile(r"[\s/]*")
_ATTRIBUTE_NAME = re.compile(r"=?[^\s/>=]*")
_EQUALS = re.compile(r"\s*=\s*")
_BARE_VALUE = re.compile(r"[^\s>]*")


def unescape(text: str) -> str:
    """`html.unescape`, leaving the text as it is when a character number is absurdly long."""
    try:
        return html.unescape(text)
    except ValueError:
        return text


class HtmlReader:
    """Calls `handle_starttag`, `handle_endtag` and `handle_data` in page order. Subclass and `read`."""

    def handle_starttag(self, tag: str, attrs: Attributes) -> None:
        """A start tag, its name and attribute names in lower case."""

    def handle_endtag(self, tag: str) -> None:
        """An end tag."""

    def handle_startendtag(self, tag: str, attrs: Attributes) -> None:
        """`<br/>`: a start and an end in one."""
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        """Text between tags, or the content of a script or style."""

    def read(self, page: str) -> None:
        """Read a whole page."""
        end, position = len(page), 0
        never_closed: set[str] = set()  # searched once to the end of the page, so never again
        while position < end:
            opening = page.find("<", position)
            if opening == -1:
                self.handle_data(unescape(page[position:]))
                return
            if opening > position:
                self.handle_data(unescape(page[position:opening]))
            following = page[opening + 1 : opening + 2]
            if following.isascii() and following.isalpha():
                position = self._start_tag(page, opening, never_closed)
            elif following == "/":
                position = self._end_tag(page, opening)
            elif following in ("!", "?"):
                position = self._skip(page, opening)
            else:
                self.handle_data("<")
                position = opening + 1

    @staticmethod
    def _skip(page: str, opening: int) -> int:
        """Past a comment, doctype or processing instruction."""
        if page.startswith("<!--", opening):
            if page.startswith((">", "->"), opening + 4):  # "<!-->" and "<!--->" are empty comments
                return page.index(">", opening) + 1
            closing = page.find("-->", opening + 4)
            return len(page) if closing == -1 else closing + 3
        closing = page.find(">", opening)
        return len(page) if closing == -1 else closing + 1

    def _end_tag(self, page: str, opening: int) -> int:
        closing = page.find(">", opening)
        if closing == -1:
            return len(page)
        name = _TAG_NAME.match(page, opening + 2, closing)
        if name is not None:
            self.handle_endtag(name.group().lower())
        return closing + 1

    def _start_tag(self, page: str, opening: int, never_closed: set[str]) -> int:
        name = _TAG_NAME.match(page, opening + 1)
        tag = name.group().lower() if name is not None else ""
        position = name.end() if name is not None else opening + 1
        attrs: Attributes = []
        end, closes_itself = len(page), False
        while True:
            gap = _GAP.match(page, position)
            if gap is not None:  # only here is "/" more than the end of an address: <a href=/jobs/>
                position, closes_itself = gap.end(), gap.group().endswith("/")
            if position >= end:
                return end  # the page ended inside this tag
            if page[position] == ">":
                break
            position = self._attribute(page, position, attrs)
            if position == -1:
                return end  # a quote that never closes
        position += 1
        if closes_itself and tag not in _RAW_TEXT | _PLAIN_TEXT:
            self.handle_startendtag(tag, attrs)
            return position
        self.handle_starttag(tag, attrs)
        if tag in _RAW_TEXT or tag in _PLAIN_TEXT:
            return self._text_element(page, position, tag, never_closed)
        return position

    @staticmethod
    def _attribute(page: str, position: int, attrs: Attributes) -> int:
        """Read one attribute. Returns where it ends, or -1 when its quote never closes."""
        found = _ATTRIBUTE_NAME.match(page, position)
        name = found.group().lower() if found is not None else ""
        position = found.end() if found is not None else position + 1
        equals = _EQUALS.match(page, position)
        if equals is None:
            attrs.append((name, None))
            return position
        position = equals.end()
        quote = page[position : position + 1]
        if quote in ('"', "'") and quote:
            closing = page.find(quote, position + 1)
            if closing == -1:
                return -1
            attrs.append((name, unescape(page[position + 1 : closing])))
            return closing + 1
        bare = _BARE_VALUE.match(page, position)
        value = bare.group() if bare is not None else ""
        attrs.append((name, unescape(value)))
        return position + len(value)

    def _text_element(self, page: str, position: int, tag: str, never_closed: set[str]) -> int:
        """The content of a script, style, title or textarea, up to its own end tag."""
        closing = None if tag in never_closed else _CLOSINGS[tag].search(page, position)
        if closing is None:
            never_closed.add(tag)
            if tag in _PLAIN_TEXT:
                return position  # an unclosed <title> must not hide the whole page from us
            self.handle_data(page[position:])
            return len(page)
        content = page[position : closing.start()]
        if content:
            self.handle_data(unescape(content) if tag in _PLAIN_TEXT else content)
        return closing.start()


_CLOSINGS = {tag: re.compile(rf"</{tag}(?=[\s/>])", re.IGNORECASE) for tag in _RAW_TEXT | _PLAIN_TEXT}
