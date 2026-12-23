"""Which links on a company's page lead to its jobs (ROADMAP item 1, D-117)."""

from __future__ import annotations

import pytest

from employmentmaxxing.ingest.careers_links import careers_links, job_pages, link_key
from employmentmaxxing.ingest.html_scan import hiring_company, scan_page

HOME = "https://www.globex.com/"


def _links(html: str, page: str = HOME, start: str = "https://globex.com", limit: int = 3) -> list[str]:
    return careers_links(scan_page(html, page), page, start, limit)


@pytest.mark.parametrize(
    "link",
    [
        '<a href="/x">Careers</a>',
        '<a href="/x">CAREERS (12)</a>',
        '<a href="/x"><span>See</span><span>all 45 open roles</span></a>',
        '<a href="/x">Careers at Globex</a>',
        '<a href="/x">Join Globex</a>',
        '<a href="/x">Work at Globex</a>',
        '<a href="/x">We&rsquo;re hiring!</a>',
        '<a href="/x">Join our team</a>',
        '<a href="/x">Job opportunities</a>',
        '<a href="/x" aria-label="Job openings"><img src="i.png"></a>',
        '<a href="/x" title="Vacancies"></a>',
        '<a href="/x">Life at Globex',  # never closed: the end of the page closes it
        '<a href="/x">Careers<a href="/other">Pricing</a>',  # closed by the next link
    ],
)
def test_the_words_on_a_careers_link(link: str) -> None:
    assert _links(link) == ["https://www.globex.com/x"]


@pytest.mark.parametrize(
    "text",
    [
        "Careers in security: a guide",
        "Senior Copywriter",
        "Our work",
        "Life insurance",
        "Life",
        "Join",
        "Join now",
        "People",
        "Investment opportunities",
        "Careers at Initech",
        "",
    ],
)
def test_other_links_are_not_careers_links(text: str) -> None:
    assert _links(f'<a href="/x">{text}</a>') == []


@pytest.mark.parametrize(
    ("path", "counts"),
    [
        ("/careers", True),
        ("/about/careers/", True),
        ("/join-us", True),
        ("/company/open_positions.html", True),
        ("/Careers%20", True),
        ("/careers/senior-copywriter", False),
        ("/career-guides", False),
        ("/blog/careers", False),
        ("/docs/jobs", False),
        ("/work", False),
        ("/", False),
    ],
)
def test_the_address_of_a_careers_link(path: str, counts: bool) -> None:
    assert len(_links(f'<a href="{path}">Read on</a>')) == counts


def test_lists_of_jobs_come_first_then_careers_then_invitations() -> None:
    html = """
      <a href="/join-us">Join us</a> <a href="/careers">Careers</a> <a href="/careers#top">Careers</a>
      <a href="/teams">Life at Globex</a> <a href="/careers/all?team=1#list">View all jobs</a>
      <a href="https://jobs.globex.com/">More</a>
    """
    expected = [
        "https://www.globex.com/careers/all?team=1",
        "https://www.globex.com/careers",
        "https://jobs.globex.com/",
        "https://www.globex.com/join-us",
        "https://www.globex.com/teams",
    ]
    assert _links(html, limit=9) == expected
    assert _links(html) == expected[:3]
    # The better of a link's two mentions decides its place.
    for two in (
        '<a href="/b">Join us</a><a href="/b">Open roles</a>',
        '<a href="/b">Jobs</a><a href="/b">Join us</a>',
    ):
        assert _links(f'<a href="/a">Careers</a>{two}') == [
            "https://www.globex.com/b",
            "https://www.globex.com/a",
        ]


def test_only_the_companys_own_sites_are_followed() -> None:
    def goes(address: str, start: str = "https://globex.com", page: str = HOME) -> bool:
        return bool(_links(f'<a href="{address}">Careers</a>', page, start))

    assert goes("https://careers.globex.com/x") and goes("https://globexcareers.com/")
    assert goes("https://www.lifeatglobex.com/jobs") and goes("https://globex.careers/")
    assert not goes("https://initech.com/careers") and not goes("https://globex.com.evil.example/careers")
    assert not goes("mailto:jobs@globex.com") and not goes("ftp://globex.com/careers")
    # A short name turns up inside unrelated ones ("ro" in "enron"): then only the same site counts.
    assert not goes("https://enron.com/careers", "https://ro.co", "https://ro.co/")
    assert goes("https://careers.ro.co/", "https://ro.co", "https://ro.co/")
    # On a careers site with another domain, both that site and the company's own count.
    away = "https://globexcareers.com/"
    assert goes("/open-roles", page=away) and goes("https://globex.com/jobs", page=away)
    # A hosted careers page: its own pages, not the jobs at the company that hosts it.
    hosted = "https://globex.vendor.example/"
    assert goes("/open-roles", page=hosted) and not goes("https://vendor.example/careers", page=hosted)


def test_the_page_itself_is_not_a_link_to_follow() -> None:
    page = "https://www.globex.com/careers/"
    html = '<a href="https://globex.com/careers?team=2">Careers</a><a href="#jobs">Open roles</a>'
    assert _links(html, page) == []
    assert link_key("http://WWW.Globex.com/Careers/?a=1#b") == link_key("https://globex.com/careers")


def test_job_pages_leaves_out_lists_and_articles() -> None:
    html = """
      <a href="/careers/open-roles">Open roles</a> <a href="/careers/senior-copywriter">Senior Copywriter</a>
      <a href="/blog/landing-a-job">Landing a job</a> <a href="/jobs/123">Editor</a>
      <a href="https://initech.com/jobs/9">Elsewhere</a> <a href="/pricing">Pricing</a>
    """
    page = "https://www.globex.com/careers"
    assert job_pages(scan_page(html, page), page) == [
        "https://www.globex.com/careers/senior-copywriter",
        "https://www.globex.com/jobs/123",
    ]


def test_a_malformed_link_does_not_hide_the_rest_of_the_page() -> None:
    """P-067: reading stopped at the first address that can't be one."""
    html = '<a href="http://[oops">Bad</a><img src="http://[oops"><a href="/careers">Careers</a>'
    scan = scan_page(html, HOME)
    assert scan.urls == scan.links == ["https://www.globex.com/careers"]
    assert scan.anchors == [("https://www.globex.com/careers", "Careers")]


def test_the_employer_a_job_names() -> None:
    assert hiring_company({"hiringOrganization": {"name": " Globex \n Corp "}}) == "Globex Corp"
    assert hiring_company({"hiringOrganization": "Globex"}) == "Globex"
    assert hiring_company({"hiringOrganization": {"name": None}}) == ""
    assert hiring_company({"hiringOrganization": ["Globex"]}) == hiring_company({}) == ""
    assert len(hiring_company({"hiringOrganization": "G" * 999})) == 200
