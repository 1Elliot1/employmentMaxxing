"""The FR-601 query language compiler (AT-SEARCH-03 at the parser level)."""

from __future__ import annotations

import sqlite3

import pytest

from employmentmaxxing.search.query_parser import ParsedQuery, parse_query, quote, tokenize


@pytest.mark.parametrize(
    ("text", "include", "exclude"),
    [
        ("content writer", '"content" AND "writer"', None),
        ('copywriter OR "content writer" -senior', '("copywriter" OR "content writer")', '"senior"'),
        ("title:copywriter company:acme", 'title : "copywriter" AND company_name : "acme"', None),
        ("copywrit*", '"copywrit"*', None),
        ('desc:"brand voice"', 'description_text : "brand voice"', None),
        ('-"sales development" writer', '"writer"', '"sales development"'),
        ("(copywriter OR editor) remote", '("copywriter" OR "editor") AND "remote"', None),
        ("writer AND editor", '"writer" AND "editor"', None),
        ("writer NOT senior", '"writer"', '"senior"'),
        ("-senior -lead", None, '"senior" OR "lead"'),
        ("location:boston", 'location_text : "boston"', None),
        ("or and", '"or" AND "and"', None),
        ('title:"ux writer"', 'title : "ux writer"', None),
        ("b2b-saas", '"b2b-saas"', None),
    ],
)
def test_AT_SEARCH_03_query_language_compiles(text: str, include: str | None, exclude: str | None) -> None:
    """AT-SEARCH-03: each FR-601 construct compiles to the expected FTS5 expression."""
    parsed = parse_query(text)
    assert (parsed.include, parsed.exclude, parsed.hint) == (include, exclude, None)


@pytest.mark.parametrize(
    ("text", "include"),
    [
        ('"unclosed', '"unclosed"'),
        ("OR OR", None),
        ("-", None),
        ("title:", '"title"'),
        ("writer OR", '"writer"'),
        ("(writer", '"writer"'),
        ("writer)", '"writer"'),
        ('""', None),
        ("(writer -senior)", '"writer" AND "senior"'),
        ("title:***", '"title"'),
        ('title:""', '"title"'),
        ("a OR -b", '"a" AND "b"'),
        ("()", None),
    ],
)
def test_AT_SEARCH_03_malformed_input_falls_back_with_a_hint(text: str, include: str | None) -> None:
    """AT-SEARCH-03: malformed input never errors; plain words are searched and a hint is shown."""
    parsed = parse_query(text)
    assert parsed.include == include
    assert parsed.exclude is None
    assert parsed.hint is not None


def test_empty_and_blank_queries() -> None:
    assert parse_query(None).empty
    assert parse_query("   ").empty
    assert parse_query("AND").empty
    assert parse_query("AND").hint is None


def test_terms_are_collected_for_highlighting() -> None:
    assert parse_query('copywriter OR "content writer" -senior').terms == (
        "copywriter",
        "content writer",
        "senior",
    )


@pytest.mark.parametrize(
    "hostile",
    [
        'NEAR(a b) "x" OR',
        "title:x) OR (y",
        '"; DROP TABLE job; --',
        "a^b {c} [d] *e",
        "col:umn:thing",
        "été rédacteur",
        "x'y\"z",
    ],
)
def test_output_is_always_valid_fts5(hostile: str) -> None:
    """Whatever the input, the compiled expression is accepted by SQLite FTS5."""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE VIRTUAL TABLE job_fts USING fts5(title, company_name, description_text, location_text)"
    )
    conn.execute("INSERT INTO job_fts VALUES ('copywriter', 'acme', 'brand voice', 'remote')")
    parsed = parse_query(hostile)
    for expression in (parsed.include, parsed.exclude):
        if expression:
            conn.execute("SELECT rowid FROM job_fts WHERE job_fts MATCH ?", (expression,)).fetchall()


def test_quote_doubles_quotes_and_tokenizer_kinds() -> None:
    assert quote('say "hi"') == '"say ""hi"""'
    kinds = [t.kind for t in tokenize('(a OR "b") -c NOT d')]
    assert kinds == ["LPAREN", "WORD", "OR", "PHRASE", "RPAREN", "NOT", "WORD", "NOT", "WORD"]
    assert ParsedQuery(include=None, exclude='"x"').empty is False
