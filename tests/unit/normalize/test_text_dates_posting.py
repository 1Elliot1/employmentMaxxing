"""HTML sanitizing (AT-NORM-06), dates (AT-DATE-01/03/04), company keys and derived fields."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from employmentmaxxing.domain import (
    EmploymentType,
    NormalizedPosting,
    PostedConfidence,
    RemoteType,
    SalaryOrigin,
    Seniority,
)
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.normalize.dates import (
    FIRST_SEEN,
    PostedClaim,
    best_posted,
    from_epoch,
    parse_closing,
    parse_iso,
    parse_rfc2822,
    parse_workday_posted,
)
from employmentmaxxing.normalize.posting import MAX_LINE, MAX_LINK, MAX_PLACES, derive_fields, storable
from employmentmaxxing.normalize.text import (
    SanitizedHtml,
    html_to_text,
    looks_like_html,
    repair_text,
    sanitize_html,
    text_to_html,
)

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
EXACT, APPROX, LOWER = PostedConfidence.EXACT, PostedConfidence.APPROX, PostedConfidence.LOWER_BOUND

XSS_CORPUS = [
    "<script>alert(1)</script>",
    "<SCRIPT SRC=//evil.example/x.js></SCRIPT>",
    '<img src=x onerror="alert(1)">',
    "<svg onload=alert(1)>",
    "<svg><script>alert(1)</script></svg>",
    '<a href="javascript:alert(1)">click</a>',
    '<a href=" javascript:alert(1)">click</a>',
    '<a href="JaVaScRiPt:alert(1)">click</a>',
    '<a href="&#106;avascript:alert(1)">click</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
    "<style>body{display:none}</style>",
    '<p style="background:url(javascript:alert(1))">styled</p>',
    '<iframe src="https://evil.example"></iframe>',
    '<form action="https://evil.example"><input name=q></form>',
    "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>",
    '<object data="x.swf"></object><embed src="x.swf">',
    '<div onclick="alert(1)">div</div>',
    '<p onmouseover="alert(1)">hover</p>',
    "&lt;script&gt;alert(1)&lt;/script&gt;",
    '<base href="https://evil.example/">',
    '<meta http-equiv="refresh" content="0;url=https://evil.example">',
]


@pytest.mark.parametrize("payload", XSS_CORPUS)
def test_AT_NORM_06_xss_payloads_are_neutralized(payload: str) -> None:
    """AT-NORM-06: no script, event handler, javascript:/data: URL, style, iframe or form survives."""
    for entity_escaped in (False, True):
        clean = sanitize_html(payload, entity_escaped=entity_escaped).lower()
        assert "<script" not in clean
        assert not re.search(r"\son[a-z]+\s*=", clean)
        assert "javascript:" not in clean
        assert "data:" not in clean
        for tag in (
            "<style",
            "<iframe",
            "<form",
            "<input",
            "<object",
            "<embed",
            "<svg",
            "<math",
            "<base",
            "<meta",
        ):
            assert tag not in clean
        assert "style=" not in clean


def test_AT_NORM_06_allowed_tags_survive() -> None:
    """AT-NORM-06: the FR-406 allowlist is kept, links get safe rel attributes."""
    html = (
        "<h2>About</h2><p>We <strong>write</strong> <em>copy</em> and <b>more</b> <i>stuff</i>."
        "<br>New line</p><ul><li>one</li></ul><ol><li>two</li></ol><blockquote>quote</blockquote>"
        '<a href="https://example.com/apply" target="_blank" class="x">apply</a>'
        "<h1>a</h1><h3>b</h3><h4>c</h4>"
        "<div><span>kept text</span></div><table><tr><td>cell</td></tr></table>"
    )
    clean = sanitize_html(html)
    assert isinstance(clean, SanitizedHtml)
    for tag in (
        "h1",
        "h2",
        "h3",
        "h4",
        "p",
        "strong",
        "em",
        "b",
        "i",
        "br",
        "ul",
        "ol",
        "li",
        "blockquote",
        "a",
    ):
        assert f"<{tag}" in clean
    assert 'href="https://example.com/apply"' in clean
    assert 'rel="noopener noreferrer nofollow"' in clean
    assert "target=" not in clean
    assert "class=" not in clean
    assert "<div" not in clean and "<span" not in clean and "<table" not in clean
    assert "kept text" in clean and "cell" in clean
    assert "mailto:" in sanitize_html('<a href="mailto:jobs@example.com">mail</a>')


def test_AT_NORM_06_greenhouse_entity_escaped_content() -> None:
    escaped = "&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
    clean = sanitize_html(escaped, entity_escaped=True)
    assert clean == "<p>Hello &amp; welcome</p>"


def test_html_to_text_and_back() -> None:
    html = "<h2>Role</h2><p>Write &amp; edit.</p><ul><li>SEO</li><li>Email</li></ul><p>Line<br>break</p>"
    assert html_to_text(html) == "Role\nWrite & edit.\n- SEO\n- Email\nLine\nbreak"
    assert html_to_text("<script>bad()</script><p>ok</p>") == "ok"
    assert text_to_html("First <para>\n\nSecond\nline") == "<p>First &lt;para&gt;</p><p>Second<br>line</p>"
    assert looks_like_html("<p>x</p>")
    assert looks_like_html("&lt;p&gt;x")
    assert not looks_like_html("5 < 6 and 7 > 3")


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("The Acme Co., Inc.", "acme"),
        ("Globex Corporation", "globex"),
        ("Initech LLC", "initech"),
        ("Umbrella Ltd.", "umbrella"),
        ("Café Société GmbH", "cafe societe"),
        ("Procter & Gamble Co", "procter and gamble"),
        ("The Company", "the company"),
        ("ACME, INC", "acme"),
    ],
)
def test_company_key(name: str, key: str) -> None:
    assert company_key(name) == key


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-01T10:00:00Z", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ("2026-12-01T05:00:00-05:00", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ("2026-12-01T10:00:00", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ("2026-12-01", datetime(2026, 12, 1, tzinfo=UTC)),
        ("2026-12-01 junk", datetime(2026, 12, 1, tzinfo=UTC)),
        ("not a date", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_iso(value: str | None, expected: datetime | None) -> None:
    assert parse_iso(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-31", datetime(2027, 1, 1, 9, 59, 59, tzinfo=UTC)),  # the end of the day in Hawaii
        ("2026-12-31T00:00:00", datetime(2027, 1, 1, 9, 59, 59, tzinfo=UTC)),  # a date kept as a time
        ("2026-12-31T00:00:00.000Z", datetime(2027, 1, 1, 9, 59, 59, tzinfo=UTC)),
        ("2026-12-31T17:00", datetime(2027, 1, 1, 3, 0, tzinfo=UTC)),  # no zone: the last one in the US
        ("2026-12-31T17:00:00-05:00", datetime(2026, 12, 31, 22, 0, tzinfo=UTC)),  # what it says
        ("2026-12-31T00:00:00-05:00", datetime(2026, 12, 31, 5, 0, tzinfo=UTC)),
        ("9999-12-31", None),  # "never", and past the end of the calendar in UTC
        ("soon", None),
        (None, None),
    ],
)
def test_parse_closing_is_never_early(value: str | None, expected: datetime | None) -> None:
    """P-071: a closing date counts to the end of that day; a time is read in the source's zone."""
    assert parse_closing(value) == expected


def test_parse_closing_in_the_source_s_own_zone() -> None:
    """P-071: USAJOBS gives Washington times without saying so, summer time included."""
    eastern = ZoneInfo("America/New_York")
    assert parse_closing("2026-12-16T23:59:59", eastern) == datetime(2026, 12, 17, 4, 59, 59, tzinfo=UTC)
    assert parse_closing("2026-07-16T23:59:59", eastern) == datetime(2026, 7, 17, 3, 59, 59, tzinfo=UTC)
    assert parse_closing("2026-12-16", eastern) == datetime(2026, 12, 17, 4, 59, 59, tzinfo=UTC)


def test_parse_iso_off_the_calendar() -> None:
    assert parse_iso("9999-12-31T23:59:59-05:00") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Copywriter \U0001f600", "Copywriter \U0001f600"),
        ("Copywriter \ud83d", "Copywriter \ufffd"),
        ("\ude00 Writer \U0001f600", "\ufffd Writer \U0001f600"),
        ("\ud83dWriter", "\ufffdWriter"),
    ],
)
def test_repair_text_replaces_only_half_characters(text: str, expected: str) -> None:
    """P-057"""
    assert repair_text(text) == expected


def test_epoch_and_rfc2822() -> None:
    assert from_epoch(1_765_000_000_000, milliseconds=True) == datetime.fromtimestamp(1_765_000_000, UTC)
    assert from_epoch("1765000000") == datetime.fromtimestamp(1_765_000_000, UTC)
    assert from_epoch(None) is None
    assert from_epoch(True) is None
    assert from_epoch("soon") is None
    assert from_epoch(1e30) is None
    assert parse_rfc2822("Tue, 08 Dec 2026 14:30:00 +0000") == datetime(2026, 12, 8, 14, 30, tzinfo=UTC)
    assert parse_rfc2822("Tue, 08 Dec 2026 14:30:00") == datetime(2026, 12, 8, 14, 30, tzinfo=UTC)
    assert parse_rfc2822("garbage") is None
    assert parse_rfc2822(None) is None


@pytest.mark.parametrize(
    ("text", "days", "confidence"),
    [
        ("Posted Today", 0, APPROX),
        ("Posted Yesterday", 1, APPROX),
        ("Posted 5 Days Ago", 5, APPROX),
        ("Posted 1 Day Ago", 1, APPROX),
        ("Posted 30+ Days Ago", 31, LOWER),
    ],
)
def test_AT_DATE_03_workday_relative_dates(text: str, days: int, confidence: PostedConfidence) -> None:
    """AT-DATE-03: Workday "Posted ..." text -> date and confidence (FR-408 rule 5)."""
    assert parse_workday_posted(text, NOW) == (NOW - timedelta(days=days), confidence)


def test_workday_unparseable_text() -> None:
    assert parse_workday_posted("Posted recently", NOW) is None
    assert parse_workday_posted(None, NOW) is None


def test_AT_DATE_01_ats_exact_beats_scraper_date() -> None:
    """AT-DATE-01: ATS first_published + scraper date_posted -> the ATS date, exact."""
    claims = [
        PostedClaim("linkedin", NOW - timedelta(days=7), APPROX),
        PostedClaim("greenhouse", NOW - timedelta(days=5), EXACT),
    ]
    best = best_posted(claims, first_seen_at=NOW)
    assert (best.at, best.confidence, best.source) == (NOW - timedelta(days=5), EXACT, "greenhouse")


def test_AT_DATE_02_board_refresh_is_detected() -> None:
    """AT-DATE-02 (unit part): LinkedIn says 1 day ago, but we first saw it 23 days ago."""
    claims = [PostedClaim("linkedin", NOW - timedelta(days=1), APPROX)]
    best = best_posted(claims, first_seen_at=NOW - timedelta(days=23))
    assert (best.at, best.confidence, best.source) == (NOW - timedelta(days=23), LOWER, FIRST_SEEN)
    assert best.date_refreshed


def test_AT_DATE_04_unknown_date_falls_back_to_first_seen() -> None:
    """AT-DATE-04: no claim at all -> first_seen_at with lower_bound confidence."""
    best = best_posted([], first_seen_at=NOW - timedelta(hours=2))
    assert (best.at, best.confidence, best.source, best.date_refreshed) == (
        NOW - timedelta(hours=2),
        LOWER,
        FIRST_SEEN,
        False,
    )


def test_best_posted_rules() -> None:
    # An approx date before first sight is taken as-is.
    best = best_posted([PostedClaim("remotive", NOW - timedelta(days=3), APPROX)], NOW)
    assert (best.at, best.confidence) == (NOW - timedelta(days=3), APPROX)
    # An "exact" claim newer than first sight isn't credible: first sight wins, flagged refreshed.
    best = best_posted([PostedClaim("greenhouse", NOW, EXACT)], NOW - timedelta(days=10))
    assert (best.at, best.confidence, best.date_refreshed) == (NOW - timedelta(days=10), LOWER, True)
    # The earliest exact claim wins across a repost chain, using each posting's earliest claim.
    claims = [
        PostedClaim("greenhouse", NOW - timedelta(days=2), EXACT),
        PostedClaim("lever", NOW - timedelta(days=1), EXACT, earliest_at=NOW - timedelta(days=40)),
    ]
    best = best_posted(claims, NOW - timedelta(days=40))
    assert (best.at, best.source) == (NOW - timedelta(days=40), "lever")
    assert best.date_refreshed  # the lever board now claims a much newer date
    # Workday "30+ days" is a lower bound and doesn't count as a refresh.
    best = best_posted([PostedClaim("workday", NOW - timedelta(days=31), LOWER)], NOW)
    assert (best.at, best.confidence, best.date_refreshed) == (NOW - timedelta(days=31), LOWER, False)
    # On a tie, the stronger confidence wins.
    best = best_posted([PostedClaim("wwr", NOW, APPROX)], NOW)
    assert best.confidence is APPROX


def _posting(**overrides: object) -> NormalizedPosting:
    values: dict[str, object] = {
        "source": "greenhouse",
        "source_job_id": "42",
        "title": "Sr. Copywriter - Remote (US)",
        "company_name": "Acme Inc",
        "url": "https://boards.greenhouse.io/acme/jobs/42",
        "locations_raw": ("Remote - US",),
        "description_html": "<p>3+ years of experience. Pay: $60,000 - $75,000.</p><script>x()</script>",
    }
    values.update(overrides)
    return NormalizedPosting(**values)  # type: ignore[arg-type]


def test_derive_fields_from_a_posting() -> None:
    derived = derive_fields(_posting())
    assert derived.normalized_title == "senior copywriter"
    assert derived.company_key == "acme"
    assert derived.seniority is Seniority.SENIOR
    assert derived.min_years_required == 3
    assert derived.remote_type is RemoteType.REMOTE
    assert derived.remote_scope == "us"
    assert derived.primary_location_key == "remote:us"
    assert derived.location_text == "Remote (US)"
    assert derived.salary is not None
    assert (derived.salary.min, derived.salary.max, derived.salary.origin) == (
        60000,
        75000,
        SalaryOrigin.PARSED,
    )
    assert "<script" not in derived.description_html
    assert derived.description_text.startswith("3+ years")
    assert derived.employment_type is EmploymentType.UNKNOWN


def test_derive_fields_structured_salary_plain_text_and_hints() -> None:
    derived = derive_fields(
        _posting(
            title="Content Writer",
            description_html="Write things.\n\nPart-time role, 20h/week.",
            salary_min=30,
            salary_max=35,
            salary_currency="USD",
            salary_period="hourly",
            employment_type_raw="Part-time",
            locations_raw=("New York, NY",),
            remote_hint=RemoteType.HYBRID,
        )
    )
    assert derived.description_html == "<p>Write things.</p><p>Part-time role, 20h/week.</p>"
    assert derived.salary is not None
    assert derived.salary.origin is SalaryOrigin.STRUCTURED
    assert derived.salary.annual_min == 62400
    assert derived.employment_type is EmploymentType.PART_TIME
    assert derived.remote_type is RemoteType.HYBRID
    predicted = derive_fields(_posting(salary_min=50000, salary_origin=SalaryOrigin.PREDICTED))
    assert predicted.salary is not None
    assert predicted.salary.origin is SalaryOrigin.PREDICTED


@pytest.mark.parametrize(
    ("link", "kept"),
    [
        ("https://acme.example/jobs/7", True),
        ("HTTP://acme.example/jobs/7", True),
        ("javascript:alert(1)", False),
        (" javascript:alert(1)", False),
        ("data:text/html,<script>alert(1)</script>", False),
        ("file:///etc/passwd", False),
        ("//acme.example/jobs/7", False),
        ("https://acme.example/" + "x" * MAX_LINK, False),
    ],
)
def test_P170_only_web_links_are_kept(link: str, kept: bool) -> None:
    stored = storable(_posting(url=link, apply_url=link, direct_url=link))
    assert (stored.url, stored.apply_url, stored.direct_url) == ((link,) * 3 if kept else ("", None, None))


def test_P169_an_ordinary_posting_is_left_alone() -> None:
    posting = _posting(source_job_id="x" * 400, title="Writer  and  Editor", locations_raw=("Remote  (US)",))
    assert storable(posting) is posting


def test_P169_absurdly_long_text_is_cut_and_quick_to_read() -> None:
    """20,000 spaces in one title kept the app busy for seconds, in every pattern that reads titles."""
    gap = " " * 20_000
    posting = _posting(
        title=f"Senior{gap}Writer",
        company_name="Acme " * 5000,
        locations_raw=tuple(f"Springfield{gap}{n}" for n in range(MAX_PLACES + 5)),
        employment_type_raw="(" * 50_000,
        description_html="<p>Write.</p>" * 20_000,
    )
    started = time.perf_counter()
    stored = storable(posting)
    fields = derive_fields(stored)
    assert time.perf_counter() - started < 20  # under 1 in practice
    assert stored.title == "Senior" and len(stored.locations_raw) == MAX_PLACES
    assert len(stored.company_name) <= MAX_LINE and stored.company_name.endswith("\u2026")
    assert len(stored.employment_type_raw or "") == MAX_LINE
    assert fields.description_text.startswith("Write.")
