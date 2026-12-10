"""The search box language (FR-601), compiled to safe SQLite FTS5 expressions.

Supported: bare terms (ANDed), `OR` (upper case), "phrases", `-exclusion` / `-"phrase"`,
field prefixes `title:`, `company:`, `desc:` (and `location:`), prefix match `copywrit*`, and
parentheses for grouping. Anything that doesn't parse falls back to plain words with a hint:
invalid syntax never errors. Every term is emitted as a quoted FTS5 string, so FTS5 operators
and special characters in user input can't change the query's meaning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FIELDS = {
    "title": "title",
    "company": "company_name",
    "desc": "description_text",
    "description": "description_text",
    "location": "location_text",
    "loc": "location_text",
}
_WORD = re.compile(r"[\w][\w'+#.-]*", re.UNICODE)
_FALLBACK_HINT = "Some of that search syntax wasn't understood, so it searched for the words instead."


class QuerySyntaxError(ValueError):
    """Internal: the input doesn't follow the query language."""


@dataclass(frozen=True)
class Token:
    """One lexical token: kind is WORD, PHRASE, OR, NOT, LPAREN or RPAREN."""

    kind: str
    value: str = ""
    field: str | None = None
    prefix: bool = False


@dataclass(frozen=True)
class ParsedQuery:
    """`include`/`exclude` are FTS5 MATCH expressions (or None); `hint` explains a fallback."""

    include: str | None
    exclude: str | None = None
    hint: str | None = None
    terms: tuple[str, ...] = field(default_factory=tuple)

    @property
    def empty(self) -> bool:
        """No search terms at all."""
        return self.include is None and self.exclude is None


def quote(text: str) -> str:
    """An FTS5 string literal: double quotes inside are doubled."""
    return '"' + text.replace('"', '""') + '"'


def _read_quoted(text: str, start: int) -> tuple[str, int]:
    end = text.find('"', start + 1)
    if end == -1:
        raise QuerySyntaxError("unclosed quote")
    return text[start + 1 : end], end + 1


def tokenize(text: str) -> list[Token]:
    """Split the query into tokens; raises QuerySyntaxError on malformed input."""
    tokens: list[Token] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch in "()":
            tokens.append(Token("LPAREN" if ch == "(" else "RPAREN"))
            i += 1
        elif ch == "-" and (i == 0 or text[i - 1].isspace() or text[i - 1] == "("):
            tokens.append(Token("NOT"))
            i += 1
            if i >= len(text) or text[i].isspace():
                raise QuerySyntaxError("dangling minus")
        elif ch == '"':
            value, i = _read_quoted(text, i)
            if not value.strip():
                raise QuerySyntaxError("empty phrase")
            tokens.append(Token("PHRASE", value))
        else:
            match = re.compile(r"[^\s()\"]+").match(text, i)
            if match is None:  # pragma: no cover - the character isn't whitespace, a quote or a paren
                raise QuerySyntaxError("unexpected character")
            word = match.group(0)
            i = match.end()
            name, sep, rest = word.partition(":")
            if sep and name.lower() in FIELDS:
                column = FIELDS[name.lower()]
                if rest:
                    tokens.append(_word_token(rest, column))
                elif i < len(text) and text[i] == '"':
                    value, i = _read_quoted(text, i)
                    if not value.strip():
                        raise QuerySyntaxError("empty phrase")
                    tokens.append(Token("PHRASE", value, field=column))
                else:
                    raise QuerySyntaxError(f"{name}: needs a word after it")
            elif word == "OR":
                tokens.append(Token("OR"))
            elif word == "AND":
                continue
            elif word == "NOT":
                tokens.append(Token("NOT"))
            else:
                tokens.append(_word_token(word, None))
    return tokens


def _word_token(word: str, column: str | None) -> Token:
    prefix = word.endswith("*")
    core = word.rstrip("*")
    if not _WORD.search(core):
        raise QuerySyntaxError(f"nothing searchable in {word!r}")
    return Token("WORD", core, field=column, prefix=prefix)


class _Parser:
    """Recursive descent over tokens, producing FTS5 text for the positive part."""

    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.terms: list[str] = []

    def peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> Token:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def parse_and(self, *, top: bool) -> tuple[list[str], list[str]]:
        """Returns (positive clauses, negative clauses). Negatives are only allowed at the top level."""
        positives: list[str] = []
        negatives: list[str] = []
        while (token := self.peek()) is not None and token.kind != "RPAREN":
            if token.kind == "NOT":
                if not top:
                    raise QuerySyntaxError("exclusions inside parentheses aren't supported")
                self.take()
                negatives.append(self.parse_atom())
            else:
                positives.append(self.parse_or())
        return positives, negatives

    def parse_or(self) -> str:
        parts = [self.parse_atom()]
        while (token := self.peek()) is not None and token.kind == "OR":
            self.take()
            following = self.peek()
            if following is None or following.kind in ("OR", "NOT", "RPAREN"):
                raise QuerySyntaxError("OR needs a term on both sides")
            parts.append(self.parse_atom())
        return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"

    def parse_atom(self) -> str:
        token = self.peek()
        if token is None:
            raise QuerySyntaxError("unexpected end of query")
        self.take()
        if token.kind == "LPAREN":
            positives, _ = self.parse_and(top=False)
            closing = self.peek()
            if closing is None or closing.kind != "RPAREN" or not positives:
                raise QuerySyntaxError("unbalanced parentheses")
            self.take()
            if len(positives) == 1 and positives[0].startswith("("):
                return positives[0]  # "(a OR b)" is already grouped
            return "(" + " AND ".join(positives) + ")"
        if token.kind in ("WORD", "PHRASE"):
            self.terms.append(token.value)
            text = quote(token.value) + ("*" if token.prefix else "")
            return f"{token.field} : {text}" if token.field else text
        raise QuerySyntaxError(f"unexpected {token.kind}")


def _fallback(text: str) -> ParsedQuery:
    words = [w for w in _WORD.findall(text) if w not in ("OR", "AND", "NOT")]
    if not words:
        return ParsedQuery(include=None, hint=_FALLBACK_HINT if text.strip() else None)
    return ParsedQuery(include=" AND ".join(quote(w) for w in words), hint=_FALLBACK_HINT, terms=tuple(words))


def parse_query(text: str | None) -> ParsedQuery:
    """Compile the search box text. Never raises."""
    if not text or not text.strip():
        return ParsedQuery(include=None)
    try:
        tokens = tokenize(text)
        parser = _Parser(tokens)
        positives, negatives = parser.parse_and(top=True)
        if parser.peek() is not None:
            raise QuerySyntaxError("unbalanced parentheses")
    except QuerySyntaxError:
        return _fallback(text)
    if not positives and not negatives:
        return ParsedQuery(include=None)
    include = " AND ".join(positives) if positives else None
    exclude = " OR ".join(negatives) if negatives else None
    return ParsedQuery(include=include, exclude=exclude, terms=tuple(parser.terms))
