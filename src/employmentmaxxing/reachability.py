"""Can this computer reach each job source? The `doctor` check from SPEC §6.12 (PROBLEMS P-018).

Each test opens a TCP connection to the source's host on port 443, completes the TLS handshake
(so the certificate is checked too) and closes the connection. No HTTP request is sent, so no API
budget is spent (Adzuna allows 15 calls a day) and nothing is read or stored.

Which host is tested: a source's first fixed host from its policy (`api.lever.co`, `remotive.com`).
Company-board systems with a host per company (`*.myworkdayjobs.com`) are tested on the board of
one company you watch there, and only if that board's host matches the system's own domain. Company
career pages read with schema.org data (`jsonld`) can be any site, and the scraper plugin's sites
are opt-in; neither is tested here. The Sources page shows every source's last run.
"""

from __future__ import annotations

import socket
import ssl
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlsplit

from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.sources_meta import source_name

PORT = 443
TIMEOUT_S = 5.0
MAX_WORKERS = 8

Connect = Callable[[str], None]  # raises OSError when the host can't be reached


def tls_connect(host: str) -> None:
    """Open a TLS connection to `host` and close it again. Raises OSError on failure."""
    context = ssl.create_default_context()
    with (
        socket.create_connection((host, PORT), timeout=TIMEOUT_S) as raw,
        context.wrap_socket(raw, server_hostname=host),
    ):
        pass


@dataclass(frozen=True)
class Target:
    """One host to test for one source; `via` names the watched company for per-company systems."""

    source_id: str
    host: str
    via: str | None = None


@dataclass(frozen=True)
class Outcome:
    """The result of testing one target: `problem` is None when the host answered."""

    target: Target
    problem: str | None


def wildcard_domains(hosts: Iterable[str]) -> tuple[str, ...]:
    """`("*.bamboohr.com",)` -> `(".bamboohr.com",)`: the suffixes a per-company host must end with."""
    return tuple(host[1:].lower() for host in hosts if host.startswith("*."))


def company_host(board_url: str | None, domains: tuple[str, ...]) -> str | None:
    """The board's host when it belongs to the system's own domain, else None."""
    if not board_url or not domains:
        return None
    try:
        host = (urlsplit(board_url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return host if host.endswith(domains) else None


def plan_targets(
    ready: Iterable[type[BaseConnector]],
    watched_boards: Mapping[str, tuple[str, str | None]],
) -> list[Target]:
    """One target per testable source.

    `ready` are the sources that are on and have their keys; `watched_boards` maps a system's id
    to one watched company there, as (company name, board URL).
    """
    targets: list[Target] = []
    for connector in ready:
        if connector.kind == "scraper":
            continue
        hosts = connector.policy.hosts
        fixed = [host for host in hosts if not host.startswith("*.")]
        if fixed:
            targets.append(Target(connector.id, fixed[0]))
            continue
        name, url = watched_boards.get(connector.id, ("", None))
        host = company_host(url, wildcard_domains(hosts))
        if host:
            targets.append(Target(connector.id, host, via=name))
    return targets


def describe_error(exc: OSError) -> str:
    """A plain reason for a failed connection."""
    if isinstance(exc, socket.gaierror):
        return "address not found"
    if isinstance(exc, TimeoutError):
        return "timed out"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "its security certificate wasn't accepted"
    if isinstance(exc, ssl.SSLError):
        return "the secure connection failed"
    if isinstance(exc, ConnectionRefusedError):
        return "refused the connection"
    return "couldn't connect"


def _check(target: Target, connect: Connect) -> Outcome:
    try:
        connect(target.host)
    except OSError as exc:
        return Outcome(target, describe_error(exc))
    return Outcome(target, None)


def check_targets(targets: list[Target], connect: Connect = tls_connect) -> list[Outcome]:
    """Test every target in parallel, a few at a time; results keep the targets' order."""
    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(targets))) as pool:
        return list(pool.map(lambda target: _check(target, connect), targets))


def summarize(outcomes: list[Outcome]) -> tuple[bool, str]:
    """(all answered, one line for the report)."""
    total = len(outcomes)
    failed = [o for o in outcomes if o.problem]
    if not failed:
        return True, f"{total} of {total} answered"
    shown = "; ".join(f"{source_name(o.target.source_id)} ({o.target.host}: {o.problem})" for o in failed)
    if len(failed) == total:
        return False, f"none of {total} answered; check the internet connection. {shown}"
    return False, f"{total - len(failed)} of {total} answered; no answer from {shown}"
