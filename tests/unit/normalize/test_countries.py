"""Countries by name and code, and joining a source's separate place fields (P-147)."""

from __future__ import annotations

import pytest

from employmentmaxxing.normalize.countries import country_code, country_name, is_iso_code, join_place


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("DE", "Germany"),
        ("de", "Germany"),
        ("DEU", "Germany"),
        ("GB", "United Kingdom"),
        ("CA", "Canada"),
        ("US", "US"),
        ("USA", "USA"),
        ("Germany", "Germany"),
        ("Atlantis", "Atlantis"),
        ("XX", "XX"),
        (None, ""),
        ({"name": None}, "{'name': None}"),
    ],
)
def test_a_country_field_is_written_out(value: object, expected: str) -> None:
    assert country_name(value) == expected


def test_every_written_out_name_is_read_back() -> None:
    """Whatever `country_name` writes, `country_code` reads as the same country."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    codes = [a + b for a in letters for b in letters if is_iso_code(a + b)]
    assert len(codes) > 200
    assert {code: country_code(country_name(code)) for code in codes} == {code: code for code in codes}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (("Berlin", "BE", "DE"), "Berlin, Germany"),
        (("Toronto", "ON", "CA"), "Toronto, Canada"),
        (("Portland", "OR", "US"), "Portland, OR, US"),
        (("Portland", "Oregon", "United States"), "Portland, Oregon, United States"),
        ((None, "Bavaria", "Germany"), "Bavaria, Germany"),
        (("Boston", "MA", None), "Boston, MA"),
        ((None, None, "FRA"), "France"),
        ((None, " ", ""), ""),
    ],
)
def test_places_are_joined_without_a_region_abroad(
    fields: tuple[object, object, object], expected: str
) -> None:
    assert join_place(*fields) == expected
