"""Small tracker pieces: notes rendering, filters, due/ghost rules, tags, form parsing."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.sources_meta import source_id_for
from employmentmaxxing.tracker.notes import render_notes
from employmentmaxxing.tracker.service import (
    TrackerConfig,
    blank,
    check_text,
    clean_tags,
    input_from_form,
    parse_day,
)
from employmentmaxxing.tracker.statuses import KANBAN_COLUMNS, STATUSES, method_label, status_label
from employmentmaxxing.tracker.views import (
    TrackerFilters,
    due_state,
    ghost_suggested,
    parse_tracker_filters,
)

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def test_notes_markdown_is_rendered_and_sanitized() -> None:
    """AT-SEC-06 for notes: Markdown works, raw HTML and script links never survive."""
    html = render_notes(
        "**Bold** and *soft*\n\n- one\n- [site](https://acme.example)\n\n<img src=x onerror=alert(1)>"
    )
    assert "<strong>Bold</strong>" in html and "<em>soft</em>" in html
    assert "<li>one</li>" in html
    assert 'href="https://acme.example"' in html and 'rel="noopener noreferrer nofollow"' in html
    assert "<img" not in html  # raw HTML is shown as text, never as markup
    scripted = render_notes("[x](javascript:alert(1)) <a href='javascript:alert(2)'>y</a>")
    assert "<a " not in scripted
    assert render_notes("") == "" and render_notes("   ") == ""


def test_kanban_columns_cover_every_status_once() -> None:
    covered = [s for column in KANBAN_COLUMNS for s in column.statuses]
    assert sorted(covered) == sorted(STATUSES)
    assert [c.label for c in KANBAN_COLUMNS] == [
        "Saved",
        "Applied",
        "Screening",
        "Interviewing",
        "Offer",
        "Closed",
    ]
    assert status_label("interviewing") == "Interviewing" and status_label("odd") == "Odd"
    assert method_label("company_site") == "Company site" and method_label(None) == ""


def test_filters_parse_and_round_trip() -> None:
    params = {
        "view": ["table"],
        "status": ["applied", "bogus", "offer"],
        "method": ["email"],
        "tag": [" remote "],
        "applied_from": ["2026-11-01"],
        "applied_to": ["not-a-date"],
        "q": ["brand"],
        "sort": ["company"],
        "order": ["asc"],
    }
    filters = parse_tracker_filters(params)
    assert filters == TrackerFilters(
        view="table",
        status=("applied", "offer"),
        method=("email",),
        tag="remote",
        applied_from=date(2026, 11, 1),
        q="brand",
        sort="company",
        order="asc",
    )
    assert filters.active
    url = filters.url()
    assert url.startswith("/tracker?view=table&status=applied&status=offer&method=email&tag=remote")
    assert "sort=company&order=asc" in url
    assert filters.sort_url("company").endswith("sort=company&order=desc")
    assert "sort=applied&order=desc" in filters.sort_url("applied")
    assert "sort=due&order=asc" in filters.sort_url("due")
    assert TrackerFilters().url() == "/tracker" and not TrackerFilters().active
    assert parse_tracker_filters({"view": ["grid"], "order": ["sideways"]}) == TrackerFilters()


def test_due_and_ghost_rules() -> None:
    config = TrackerConfig(followup_days=7, ghost_after_days=21, tz=UTC)
    today = date(2026, 12, 9)
    assert due_state("applied", date(2026, 12, 8), today) == "overdue"
    assert due_state("saved", today, today) == "today"
    assert due_state("applied", date(2026, 12, 10), today) == ""
    assert due_state("rejected", date(2026, 12, 1), today) == ""
    assert due_state("applied", None, today) == ""
    quiet = NOW - timedelta(days=21)
    assert ghost_suggested("applied", quiet, None, NOW, config)
    assert ghost_suggested("applied", quiet, today, NOW, config)
    assert not ghost_suggested("applied", quiet, date(2026, 12, 10), NOW, config)  # a follow-up is ahead
    assert not ghost_suggested("applied", quiet + timedelta(seconds=1), None, NOW, config)
    assert not ghost_suggested("screening", quiet, None, NOW, config)


def test_config_dates_use_the_users_zone() -> None:
    config = TrackerConfig(tz=ZoneInfo("America/New_York"))
    late = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)  # still Dec 9 in New York
    assert config.today(late) == date(2026, 12, 9)
    assert config.local_noon(date(2026, 12, 9)) == datetime(2026, 12, 9, 17, 0, tzinfo=UTC)


def test_text_helpers() -> None:
    assert blank("  ") is None and blank(None) is None and blank(" x ") == "x"
    assert clean_tags(" a, b ,, a ,c") == ["a", "b", "c"]
    assert clean_tags(["x, y", "z"]) == ["x", "y", "z"]
    assert clean_tags(None) == []
    assert check_text("title", "  ") is None
    with pytest.raises(InvalidInput, match="too long"):
        check_text("salary", "x" * 101)
    with pytest.raises(InvalidInput):
        check_text("contact_email", "a b@c")
    assert parse_day("2026-12-31", "f") == date(2026, 12, 31)
    with pytest.raises(InvalidInput) as raised:
        parse_day("12/31", "next_action_due")
    assert raised.value.field == "next_action_due"


def test_form_input_reading() -> None:
    data = input_from_form(
        {
            "status": "",
            "title": " Writer ",
            "cover_letter": "on",
            "tags": "a, b",
            "notes": " keep ",
            "applied_on": "",
        }
    )
    assert data.status == "applied" and data.title == "Writer" and data.cover_letter is True
    assert data.tags == ["a", "b"] and data.notes == " keep " and data.applied_on is None


def test_source_names_typed_by_hand() -> None:
    assert source_id_for("We Work Remotely") == "wwr"
    assert source_id_for("linkedin") == "linkedin"
    assert source_id_for("Greenhouse") == "greenhouse"
    assert source_id_for("My cousin") == "My cousin"
