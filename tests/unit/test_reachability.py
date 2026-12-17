"""The doctor's reachability check without the network (PROBLEMS P-018, SPEC section 6.12)."""

from __future__ import annotations

import socket
import ssl
from typing import Any

import pytest

from employmentmaxxing import reachability
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.reachability import (
    Outcome,
    Target,
    check_targets,
    company_host,
    describe_error,
    plan_targets,
    summarize,
    wildcard_domains,
)


def test_plan_uses_each_sources_first_fixed_host() -> None:
    targets = plan_targets([REGISTRY["lever"], REGISTRY["workable"], REGISTRY["remotive"]], {})
    assert [(t.source_id, t.host) for t in targets] == [
        ("lever", "api.lever.co"),
        ("workable", "www.workable.com"),
        ("remotive", "remotive.com"),
    ]


def test_plan_tests_per_company_systems_on_a_watched_board_of_their_own_domain() -> None:
    boards = {
        "bamboohr": ("Acme", "https://acme.bamboohr.com/careers"),
        "workday": ("Globex", "https://evil.example.com/globex"),  # not Workday's domain
    }
    targets = plan_targets([REGISTRY["bamboohr"], REGISTRY["workday"], REGISTRY["teamtailor"]], boards)
    assert targets == [Target("bamboohr", "acme.bamboohr.com", via="Acme")]


def test_plan_skips_company_sites_and_the_scraper_plugin() -> None:
    scrapers = [cls for cls in REGISTRY.values() if cls.kind == "scraper"]
    assert scrapers  # registered even when the plugin isn't installed
    boards = {"jsonld": ("Initech", "https://careers.example.com/")}
    assert plan_targets([REGISTRY["jsonld"], *scrapers], boards) == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://acme.bamboohr.com/careers", "acme.bamboohr.com"),
        ("https://ACME.BambooHR.com./careers", "acme.bamboohr.com"),
        ("https://bamboohr.com.evil.example/careers", None),
        ("https://evilbamboohr.com/careers", None),
        ("http://[::1", None),  # unparseable
        (None, None),
    ],
)
def test_company_host_only_accepts_the_systems_own_domain(url: str | None, expected: str | None) -> None:
    assert company_host(url, wildcard_domains(("*.bamboohr.com",))) == expected


def test_company_host_needs_a_wildcard_domain() -> None:
    assert company_host("https://acme.bamboohr.com/", wildcard_domains(("api.lever.co",))) is None


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (socket.gaierror(), "address not found"),
        (TimeoutError(), "timed out"),
        (ssl.SSLCertVerificationError(), "its security certificate wasn't accepted"),
        (ssl.SSLError(), "the secure connection failed"),
        (ConnectionRefusedError(), "refused the connection"),
        (OSError(), "couldn't connect"),
    ],
)
def test_describe_error_in_plain_words(exc: OSError, reason: str) -> None:
    assert describe_error(exc) == reason


def test_check_targets_keeps_order_and_reports_problems() -> None:
    def connect(host: str) -> None:
        if host == "b.example":
            raise ConnectionRefusedError

    targets = [Target("remotive", "a.example"), Target("jobicy", "b.example"), Target("wwr", "c.example")]
    outcomes = check_targets(targets, connect)
    assert [(o.target.host, o.problem) for o in outcomes] == [
        ("a.example", None),
        ("b.example", "refused the connection"),
        ("c.example", None),
    ]
    assert check_targets([], connect) == []


def test_summarize_all_some_and_none() -> None:
    ok = Outcome(Target("remotive", "remotive.com"), None)
    down = Outcome(Target("jobicy", "jobicy.com"), "timed out")
    assert summarize([ok]) == (True, "1 of 1 answered")
    assert summarize([ok, down]) == (False, "1 of 2 answered; no answer from Jobicy (jobicy.com: timed out)")
    answered, detail = summarize([down])
    assert not answered
    assert detail.startswith("none of 1 answered; check the internet connection.")


class FakeSocket:
    """Records being closed; stands in for both the TCP and the TLS socket."""

    def __init__(self) -> None:
        self.closed = False

    def __enter__(self) -> FakeSocket:
        return self

    def __exit__(self, *exc: object) -> None:
        self.closed = True


def test_tls_connect_opens_a_verified_tls_connection_and_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    raw, tls = FakeSocket(), FakeSocket()
    calls: dict[str, Any] = {}

    def create_connection(address: tuple[str, int], timeout: float) -> FakeSocket:
        calls["address"], calls["timeout"] = address, timeout
        return raw

    class FakeContext:
        def wrap_socket(self, sock: FakeSocket, server_hostname: str) -> FakeSocket:
            calls["wrapped"], calls["sni"] = sock, server_hostname
            return tls

    monkeypatch.setattr(reachability.socket, "create_connection", create_connection)
    monkeypatch.setattr(reachability.ssl, "create_default_context", FakeContext)
    reachability.tls_connect("remotive.com")
    assert calls == {"address": ("remotive.com", 443), "timeout": 5.0, "wrapped": raw, "sni": "remotive.com"}
    assert raw.closed and tls.closed


def test_tls_connect_raises_when_the_host_cant_be_found(monkeypatch: pytest.MonkeyPatch) -> None:
    def create_connection(address: tuple[str, int], timeout: float) -> FakeSocket:
        raise socket.gaierror("no such host")

    monkeypatch.setattr(reachability.socket, "create_connection", create_connection)
    with pytest.raises(socket.gaierror):
        reachability.tls_connect("nowhere.invalid")
