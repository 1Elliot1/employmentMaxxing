"""Performance budgets (NFR-PRF-1/2): AT-PERF-01 and AT-PERF-02. Run with `uv run pytest -m perf`."""

from __future__ import annotations

import asyncio
import importlib.util
import random
import statistics
import time
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.orchestrator import Orchestrator
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app
from emx_testing import fixture_body, watch

pytestmark = pytest.mark.perf

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]
WORDS = (
    "copywriter",
    "security",
    "engineer",
    "content",
    "brand",
    "detection",
    "data",
    "writer",
    "marketing",
    "cloud",
)
FILTERS = (
    "posted_within=7d",
    "posted_within=14d",
    "posted_within=30d",
    "remote=remote",
    "remote=hybrid",
    "min_score=55",
    "min_score=35",
    "salary_min=60000",
    "verified_only=true",
    "sources=greenhouse,lever",
    "seniority=senior",
    "employment_type=full_time",
    "hide_staffing=true",
    "include_estimated_dates=false",
    "sort=score",
    "sort=relevance",
    "sort=salary",
    "remote_scope=us",
    "title_exclude=senior",
)


def p95(samples: list[float]) -> float:
    """95th percentile."""
    return statistics.quantiles(samples, n=20)[18]


@pytest.fixture(scope="module")
def big_ctx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[AppContext]:
    """50,000 synthetic jobs, built once (scripts/gen_synthetic.py)."""
    spec = importlib.util.spec_from_file_location("gen_synthetic", ROOT / "scripts" / "gen_synthetic.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = tmp_path_factory.mktemp("perf-50k")
    ctx = open_context(data, clock=FrozenClock(NOW), log_to_file=False)
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    module.generate(ctx, 50_000, 7)
    ctx.close()  # like the app restarting on a settled database: the write-ahead log is folded in
    ctx = open_context(data, clock=FrozenClock(NOW), log_to_file=False)
    with ctx.engine.connect() as connection:  # what nightly maintenance runs
        connection.exec_driver_sql("PRAGMA optimize")
    yield ctx
    ctx.close()


def test_AT_PERF_01_search_on_50k_jobs(big_ctx: AppContext) -> None:
    """AT-PERF-01: `GET /api/jobs` with a text query plus 4 filters: p95 <= 300 ms over 200 random
    queries; a full Search page render: p95 <= 600 ms."""
    rng = random.Random(20261210)
    api: list[float] = []
    pages: list[float] = []
    with TestClient(create_app(big_ctx), base_url="http://127.0.0.1:8765") as client:
        client.get("/api/jobs?q=writer")  # warm up
        for _ in range(200):
            query = f"/api/jobs?q={rng.choice(WORDS)}&" + "&".join(rng.sample(FILTERS, 4))
            started = time.perf_counter()
            response = client.get(query)
            api.append((time.perf_counter() - started) * 1000)
            assert response.status_code == 200, query
        for _ in range(60):
            query = f"/search?q={rng.choice(WORDS)}&" + "&".join(rng.sample(FILTERS, 4))
            started = time.perf_counter()
            response = client.get(query)
            pages.append((time.perf_counter() - started) * 1000)
            assert response.status_code == 200, query
    summary = f"API p95 {p95(api):.0f} ms, Search page p95 {p95(pages):.0f} ms"
    assert p95(api) <= 300, summary
    assert p95(pages) <= 600, summary


BOARDS = {
    "greenhouse": ("boards-api.greenhouse.io", "board_basic"),
    "lever": ("api.lever.co", "board_basic"),
    "ashby": ("api.ashbyhq.com", "board_basic"),
}


def test_AT_PERF_02_200_boards_with_300ms_latency(ctx: AppContext) -> None:
    """AT-PERF-02: 200 watched single-request boards, each answering after 300 ms: the refresh
    finishes in <= 60 s and never has more than 2 requests in flight to one host."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    ats = list(BOARDS)
    for n in range(200):
        kind = ats[n % len(ats)]
        watch(ctx, kind, f"perfco{n}", f"Perf Co {n}")
    bodies = {host: fixture_body(kind, case) for kind, (host, case) in BOARDS.items()}
    inflight: dict[str, int] = defaultdict(int)
    peak: dict[str, int] = defaultdict(int)
    calls: dict[str, int] = defaultdict(int)

    async def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        inflight[host] += 1
        peak[host] = max(peak[host], inflight[host])
        calls[host] += 1
        try:
            await asyncio.sleep(0.3)
        finally:
            inflight[host] -= 1
        return httpx.Response(200, json=bodies[host])

    async def go() -> Any:
        http = HttpClient(
            user_agent="EmploymentMaxxing/perf (personal job search)",
            transport=httpx.MockTransport(handler),
            clock=ctx.clock,
            jitter=lambda: 0.0,
        )
        try:
            connectors = {kind: REGISTRY[kind] for kind in BOARDS}
            return await Orchestrator(ctx, http, connectors=connectors).refresh()
        finally:
            await http.aclose()

    started = time.perf_counter()
    report = asyncio.run(go())
    elapsed = time.perf_counter() - started
    summary = f"200 boards in {elapsed:.1f} s; peak per host {dict(peak)}; calls {dict(calls)}"
    assert sum(1 for run in report.runs if run.status == "ok") == 200, summary
    assert elapsed <= 60, summary
    assert peak and max(peak.values()) <= 2, summary
