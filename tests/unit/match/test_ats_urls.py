"""ATS board/job URL recognition (AT-DET-01) and unsupported ATS detection."""

from __future__ import annotations

import pytest

from employmentmaxxing.ingest.detect import detect_url, normalize_input
from employmentmaxxing.match.ats_urls import (
    AtsJobRef,
    parse_ats_board_url,
    parse_ats_job_url,
    unsupported_ats,
)

BOARDS: list[tuple[str, str, str, dict[str, str]]] = [
    ("https://boards.greenhouse.io/acme", "greenhouse", "acme", {}),
    ("https://boards.greenhouse.io/acme/jobs/4012345", "greenhouse", "acme", {}),
    ("https://job-boards.greenhouse.io/acme", "greenhouse", "acme", {}),
    ("https://boards.greenhouse.io/embed/job_board?for=acme&b=x", "greenhouse", "acme", {}),
    ("https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true", "greenhouse", "acme", {}),
    ("https://jobs.lever.co/globex", "lever", "globex", {}),
    ("https://jobs.lever.co/globex/6ed76ce8-4156-4b60-b120-403538bd66cd", "lever", "globex", {}),
    ("https://jobs.eu.lever.co/globex", "lever", "globex", {"region": "eu"}),
    ("https://api.eu.lever.co/v0/postings/globex?mode=json", "lever", "globex", {"region": "eu"}),
    ("https://api.lever.co/v0/postings/globex", "lever", "globex", {}),
    ("https://jobs.ashbyhq.com/initech", "ashby", "initech", {}),
    ("https://jobs.ashbyhq.com/initech/34413f8d-26bf-4bbc-8ade-eb309a0e2245", "ashby", "initech", {}),
    ("https://jobs.ashbyhq.com/initech/embed", "ashby", "initech", {}),
    ("https://api.ashbyhq.com/posting-api/job-board/initech", "ashby", "initech", {}),
    ("https://jobs.smartrecruiters.com/Umbrella", "smartrecruiters", "Umbrella", {}),
    (
        "https://jobs.smartrecruiters.com/Umbrella/744000166315559-style-advisor",
        "smartrecruiters",
        "Umbrella",
        {},
    ),
    ("https://careers.smartrecruiters.com/Umbrella", "smartrecruiters", "Umbrella", {}),
    ("https://api.smartrecruiters.com/v1/companies/Umbrella/postings", "smartrecruiters", "Umbrella", {}),
    ("https://apply.workable.com/acme/", "workable", "acme", {}),
    ("https://apply.workable.com/acme/j/C5803F4090/", "workable", "acme", {}),
    ("https://acme.workable.com", "workable", "acme", {}),
    ("https://www.workable.com/api/accounts/acme?details=true", "workable", "acme", {}),
    (
        "https://globex.wd5.myworkdayjobs.com/GlobexCareers",
        "workday",
        "globex/GlobexCareers",
        {"tenant": "globex", "wd_host": "wd5", "site": "GlobexCareers"},
    ),
    (
        "https://globex.wd1.myworkdayjobs.com/en-US/GlobexCareers/job/US-NY-New-York/Copywriter_R123",
        "workday",
        "globex/GlobexCareers",
        {"tenant": "globex", "wd_host": "wd1", "site": "GlobexCareers"},
    ),
    (
        "https://wd3.myworkdaysite.com/recruiting/globex/GlobexCareers",
        "workday",
        "globex/GlobexCareers",
        {"tenant": "globex", "wd_host": "wd3", "site": "GlobexCareers"},
    ),
    (
        "https://wd3.myworkdaysite.com/en-US/recruiting/globex/GlobexCareers/job/Remote/Writer_R9",
        "workday",
        "globex/GlobexCareers",
        {"tenant": "globex", "wd_host": "wd3", "site": "GlobexCareers"},
    ),
    (
        "https://globex.wd12.myworkdayjobs.com/wday/cxs/globex/GlobexCareers/jobs",
        "workday",
        "globex/GlobexCareers",
        {"tenant": "globex", "wd_host": "wd12", "site": "GlobexCareers"},
    ),
    (
        "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs",
        "oracle",
        "acme/CX_1001",
        {"host": "acme.fa.oraclecloud.com", "site": "CX_1001", "lang": "en"},
    ),
    (
        "https://initech.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/fr-FR/sites/CX_2/requisitions",
        "oracle",
        "initech/CX_2",
        {"host": "initech.fa.us2.oraclecloud.com", "site": "CX_2", "lang": "fr-FR"},
    ),
    (
        "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210725190?utm=x",
        "oracle",
        "acme/CX_1001",
        {"host": "acme.fa.oraclecloud.com", "site": "CX_1001", "lang": "en"},
    ),
    ("https://acme.bamboohr.com/careers", "bamboohr", "acme", {}),
    ("https://globex.bamboohr.com/careers/42?source=aWQ9MTU%3D", "bamboohr", "globex", {}),
    ("https://initech.bamboohr.com/jobs/embed2.php?departmentId=0", "bamboohr", "initech", {}),
    ("https://umbrella-labs.bamboohr.com/js/embed.js", "bamboohr", "umbrella-labs", {}),
    ("https://acme.teamtailor.com/jobs", "teamtailor", "acme", {}),
    ("https://globex.na.teamtailor.com/jobs/732787-sr-content-strategist", "teamtailor", "globex.na", {}),
    ("https://initech-labs.teamtailor.com/", "teamtailor", "initech-labs", {}),
    ("https://umbrella.teamtailor.com/jobs.rss?offset=100", "teamtailor", "umbrella", {}),
    ("https://jobs.jobvite.com/acme/jobs", "jobvite", "acme", {}),
    ("https://jobs.jobvite.com/Globex", "jobvite", "globex", {}),
    ("https://jobs.jobvite.com/initech-labs/job/oQ9OAfw7/apply", "jobvite", "initech-labs", {}),
    ("https://jobs.jobvite.com/careers/umbrella/job/o9EWAfw3", "jobvite", "umbrella", {}),
]


@pytest.mark.parametrize(("url", "ats", "slug", "meta"), BOARDS)
def test_AT_DET_01_board_url_table(url: str, ats: str, slug: str, meta: dict[str, str]) -> None:
    """AT-DET-01: URL variants resolve to the right ats_type and slug/tenant/site."""
    board = parse_ats_board_url(url)
    assert board is not None
    assert (board.ats, board.slug, board.meta) == (ats, slug, meta)
    detection = detect_url(url)
    assert detection is not None and detection.supported and detection.confidence == "url"


def test_AT_DET_01_at_least_three_variants_each() -> None:
    from collections import Counter

    counts = Counter(ats for _, ats, _, _ in BOARDS)
    assert all(
        counts[ats] >= 3
        for ats in (
            "greenhouse",
            "lever",
            "ashby",
            "smartrecruiters",
            "workable",
            "workday",
            "oracle",
            "bamboohr",
            "teamtailor",
            "jobvite",
        )
    )
    assert any(meta.get("region") == "eu" for _, ats, _, meta in BOARDS if ats == "lever")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.example.com/careers",
        "https://apply.workable.com/j/C5803F4090",
        "https://www.workable.com/",
        "https://boards.greenhouse.io/",
        "https://example.wd5.myworkdayjobs.com/",
        "https://acme.fa.oraclecloud.com/",
        "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/",
        "https://acme.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs",
        "https://www.bamboohr.com/careers",
        "https://help.bamboohr.com/s/article/123",
        "https://bamboohr.com/jobs",
        "https://www.teamtailor.com/en/careers",
        "https://app.teamtailor.com/companies/1",
        "https://support.teamtailor.com/en/articles/1",
        "https://na.teamtailor.com/jobs",
        "https://teamtailor.com/jobs",
        "https://jobs.jobvite.com/",
        "https://jobs.jobvite.com/search?q=writer",
        "https://www.jobvite.com/acme/jobs",
        "https://jobs.jobvite.com/careers/",
        "ftp://boards.greenhouse.io/acme",
        "not a url",
        "",
    ],
)
def test_non_board_urls(url: str) -> None:
    assert parse_ats_board_url(url) is None


@pytest.mark.parametrize(
    ("url", "ref"),
    [
        ("https://apply.workable.com/j/C5803F4090", AtsJobRef("workable", None, "C5803F4090")),
        ("https://apply.workable.com/acme/j/C5803F4090/", AtsJobRef("workable", "acme", "C5803F4090")),
        ("https://acme.workable.com/j/ABC123", AtsJobRef("workable", "acme", "ABC123")),
        (
            "https://jobs.smartrecruiters.com/Umbrella/744000166315559-style-advisor",
            AtsJobRef("smartrecruiters", "Umbrella", "744000166315559"),
        ),
        (
            "https://globex.wd5.myworkdayjobs.com/en-US/GlobexCareers/job/US-NY/Copywriter_R1",
            AtsJobRef("workday", "globex/GlobexCareers", "globex:/job/US-NY/Copywriter_R1"),
        ),
        (
            "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210725190",
            AtsJobRef("oracle", "acme/CX_1001", "acme:210725190"),
        ),
        (
            "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/requisitions/preview/42",
            AtsJobRef("oracle", "acme/CX_1001", "acme:42"),
        ),
        ("https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs", None),
        ("https://acme.bamboohr.com/careers/160", AtsJobRef("bamboohr", "acme", "acme:160")),
        ("https://acme.bamboohr.com/careers/160/detail", AtsJobRef("bamboohr", "acme", "acme:160")),
        ("https://globex.bamboohr.com/jobs/view.php?id=7", AtsJobRef("bamboohr", "globex", "globex:7")),
        ("https://acme.bamboohr.com/careers", None),
        ("https://acme.bamboohr.com/careers/list", None),
        ("https://www.bamboohr.com/careers/160", None),
        (
            "https://acme.teamtailor.com/jobs/8873417-b2b-senior-media-specialist",
            AtsJobRef("teamtailor", "acme", "acme:8873417"),
        ),
        (
            "https://globex.na.teamtailor.com/jobs/732787-sr-content-strategist?promotion=1",
            AtsJobRef("teamtailor", "globex.na", "globex.na:732787"),
        ),
        ("https://acme.teamtailor.com/jobs", None),
        ("https://acme.teamtailor.com/jobs/new-roles", None),
        ("https://www.teamtailor.com/jobs/123-x", None),
        ("https://jobs.jobvite.com/acme/job/oQ9OAfw7", AtsJobRef("jobvite", "acme", "acme:oQ9OAfw7")),
        (
            "https://jobs.jobvite.com/careers/Globex/job/o9EWAfw3/apply?nl=0",
            AtsJobRef("jobvite", "globex", "globex:o9EWAfw3"),
        ),
        ("https://jobs.jobvite.com/acme/jobs", None),
        ("https://jobs.jobvite.com/acme/job/", None),
        ("https://globex.wd5.myworkdayjobs.com/GlobexCareers", None),
        ("https://jobs.smartrecruiters.com/Umbrella/about-us", None),
    ],
)
def test_job_refs_for_new_ats(url: str, ref: AtsJobRef | None) -> None:
    assert parse_ats_job_url(url) == ref
    if ref is not None:
        assert ref.key == f"{ref.ats}:{ref.job_id}"


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://careers-umbrella.icims.com/jobs", "icims"),
        ("https://jobs.jobvite.com/acme", None),  # supported since phase 2
        ("https://acme.bamboohr.com/careers", None),  # supported since phase 2
        ("https://acme.recruitee.com", "recruitee"),
        ("https://acme.teamtailor.com/jobs", None),  # supported since phase 2
        ("https://ats.rippling.com/acme/jobs", "rippling"),
        ("https://recruiting.paylocity.com/Recruiting/Jobs/All/1", "paylocity"),
        ("https://recruiting.ultipro.com/ACM1000/JobBoard/x", "ukg"),
        ("https://acme.taleo.net/careersection/2/jobsearch.ftl", "taleo"),
        ("https://career5.successfactors.eu/career?company=acme", "successfactors"),
        ("https://acme.eightfold.ai/careers", "eightfold"),
        ("https://www.example.com", None),
    ],
)
def test_unsupported_ats(url: str, name: str | None) -> None:
    assert unsupported_ats(url) == name
    if name:
        detection = detect_url(url)
        assert detection is not None and detection.ats_type == f"unsupported:{name}"
        assert not detection.supported
        assert "isn't supported yet" in detection.message


def test_normalize_input_adds_scheme() -> None:
    assert normalize_input("boards.greenhouse.io/acme") == "https://boards.greenhouse.io/acme"
    assert normalize_input(" https://x.example ") == "https://x.example"
    assert normalize_input("") == ""
