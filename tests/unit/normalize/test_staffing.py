"""Staffing-agency detection (FR-305)."""

from __future__ import annotations

import pytest

from employmentmaxxing.normalize.staffing import agency_keys, is_staffing


@pytest.mark.parametrize(
    ("company", "description", "expected"),
    [
        ("Robert Half", "", True),
        ("Robert Half International Inc.", "", True),
        ("Hays Brothers Construction", "", False),
        ("TEKsystems, Inc.", "", True),
        ("Brightpath Staffing", "", True),
        ("Keystone Recruiting Group", "", True),
        ("Acme Inc", "Our client, a fast-growing brand, needs a copywriter.", True),
        ("Acme Inc", "We are hiring on behalf of our client in Austin.", True),
        ("Acme Inc", "We are a staffing agency placing writers.", True),
        ("Acme Inc", "Join our content team.", False),
        ("Clientside Analytics", "We help clients succeed.", False),
    ],
)
def test_staffing_detection(company: str, description: str, expected: bool) -> None:
    assert is_staffing(company, description) is expected


def test_bundled_list_loads() -> None:
    keys = agency_keys()
    assert "robert half" in keys and "teksystems" in keys and len(keys) >= 30
