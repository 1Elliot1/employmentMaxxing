"""The page reader (P-127): follows browsers on broken pages, and never gets slow."""

from __future__ import annotations

import time

import pytest

from employmentmaxxing.agent.tools import digest_page
from employmentmaxxing.ingest.html_parser import Attributes, HtmlReader
from employmentmaxxing.ingest.html_scan import MAX_DEPTH, scan_page, visible_text

HOME = "https://acme.example/careers/"


class Recorder(HtmlReader):
    def __init__(self) -> None:
        self.seen: list[object] = []

    def handle_starttag(self, tag: str, attrs: Attributes) -> None:
        self.seen.append((tag, dict(attrs)) if attrs else tag)

    def handle_endtag(self, tag: str) -> None:
        self.seen.append("/" + tag)

    def handle_data(self, data: str) -> None:
        self.seen.append(f"'{data}'")


def events(page: str) -> list[object]:
    recorder = Recorder()
    recorder.read(page)
    return recorder.seen


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("a<P>b</P >c", ["'a'", "p", "'b'", "/p", "'c'"]),
        ("1 < 2 &amp; 3", ["'1 '", "'<'", "' 2 & 3'"]),
        (
            "<a HREF='/x?a=1&amp;b=2' data-x hidden=>t",
            [("a", {"href": "/x?a=1&b=2", "data-x": None, "hidden": ""}), "'t'"],
        ),
        ('<a href = "/x" title="a > b">', [("a", {"href": "/x", "title": "a > b"})]),
        ("<a href=/jobs/>Jobs</a>", [("a", {"href": "/jobs/"}), "'Jobs'", "/a"]),  # not "<a/>"
        ("<br/><br /><img src=/a.png />", ["br", "/br", "br", "/br", ("img", {"src": "/a.png"}), "/img"]),
        ("a<!-- <b> -->b<!-->c<!--->d", ["'a'", "'b'", "'c'", "'d'"]),
        ("<!DOCTYPE html><?xml x?>a</>b</ >", ["'a'", "'b'"]),
        ("<script>if (a<b) '</p>' &amp;</SCRIPT >x", ["script", "'if (a<b) '</p>' &amp;'", "/script", "'x'"]),
        ("<title>A &amp; <b></title>", ["title", "'A & <b>'", "/title"]),
        ("<title>Open <a href=/x>y", ["title", "'Open '", ("a", {"href": "/x"}), "'y'"]),
        ("&#" + "9" * 5000 + ";<p>", ["'&#" + "9" * 5000 + ";'", "p"]),
        # What never ends takes the rest of the page with it, as in a browser.
        ("a<b class='x>y</b>", ["'a'"]),
        ("a<b", ["'a'"]),
        ("a</b", ["'a'"]),
        ("a<!-- b", ["'a'"]),
        ("a<!b", ["'a'"]),
        ("<style>a", ["style", "'a'"]),
        ("a<", ["'a'", "'<'"]),
    ],
)
def test_reading(page: str, expected: list[object]) -> None:
    assert events(page) == expected


HOSTILE = [
    "<a ", "<!--", "<a b='", '<a b="<a ', "</", "</a", "<title>", "<script>", "<textarea>", "<a =", "<a/",
    "&#", "&#9", "<", "<!", "<a b=", "<br/>", "<style><", "<a href=x>",
    '<script type="application/ld+json">[',
]  # fmt: skip


def test_P127_no_page_is_slow() -> None:
    """40 kB of unfinished tags took more than 40 seconds, and the whole app stood still meanwhile."""
    started = time.perf_counter()
    for unit in HOSTILE:
        page = unit * (40_000 // len(unit))
        scan_page(page, HOME)
        visible_text(page)
        digest_page(page, HOME, 200)
    assert time.perf_counter() - started < 20  # under 1 in practice; the old reader needed minutes


@pytest.mark.parametrize("depth", [MAX_DEPTH + 1, 3000, 200_000])
def test_P168_absurdly_deep_data_is_left_out(depth: int) -> None:
    """It ended "Add a company" with an error page."""
    deep = f'<script type="application/ld+json">{"[" * depth}{"]" * depth}</script>'
    fine = '<script type="application/ld+json">{"@type": "JobPosting", "title": "Writer"}</script>'
    scan = scan_page(deep + fine + '<a href="7">Writer</a>', HOME)
    assert scan.json_ld == [{"@type": "JobPosting", "title": "Writer"}]
    assert scan.anchors == [("https://acme.example/careers/7", "Writer")]


def test_P133_base_href_moves_every_link() -> None:
    page = (
        '<head><base target="_blank"><base href="/en/jobs/"><base href="https://globex.example/"></head>'
        '<a href="7">Writer</a><a href="http://[oops">x</a><a href="/about">About</a>'
    )
    wanted = ["https://acme.example/en/jobs/7", "https://acme.example/about"]
    assert scan_page(page, HOME).links == wanted
    assert {link["url"] for link in digest_page(page, HOME, 200).links} == set(wanted)  # and P-131
    assert scan_page('<base href="http://[oops"><a href="7">x</a>', HOME).links == [HOME + "7"]


def test_P132_a_page_without_end_of_head_has_its_text() -> None:
    digest = digest_page(
        "<head><title>Acme</title><style>b{}</style><body><p>Hi <a href=/x>Jobs</a>", HOME, 200
    )
    assert (digest.title, digest.text) == ("Acme", "Hi Jobs")
    assert digest.links == [{"url": "https://acme.example/x", "text": "Jobs"}]
