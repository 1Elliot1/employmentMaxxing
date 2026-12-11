"""Live source check (ACCEPTANCE section 5, item 3): REAL network, run by hand only:

    uv run pytest -m live -v

Each no-key source must return at least one real posting for the starter profiles. Sources that
need a key run only when the key is in the environment (ADZUNA_APP_ID/ADZUNA_APP_KEY,
USAJOBS_API_KEY with EMPLOYMENTMAXXING_CONTACT_EMAIL). Record results in docs/LIVE_CHECK.md.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
import yaml

from employmentmaxxing.ingest.orchestrator import Orchestrator
from employmentmaxxing.runtime import open_context

pytestmark = [pytest.mark.live, pytest.mark.enable_socket]

ROOT = Path(__file__).resolve().parents[2]
NO_KEY = ("remotive", "himalayas", "jobicy", "remoteok", "wwr", "problogger")
KEYED = {"adzuna": ("ADZUNA_APP_ID", "ADZUNA_APP_KEY"), "usajobs": ("USAJOBS_API_KEY",)}


def _profiles(data: Path) -> None:
    example = yaml.safe_load((ROOT / "config" / "role_profiles.example.yaml").read_text(encoding="utf-8"))
    keep = [
        p
        for p in example["profiles"]
        if p["id"] in ("copywriting-content", "security-engineering-automation")
    ]
    for profile in keep:
        profile["enabled"] = True
    (data / "role_profiles.yaml").write_text(
        yaml.safe_dump({"version": 1, "profiles": keep}), encoding="utf-8"
    )


@pytest.mark.parametrize("source", [*NO_KEY, *KEYED])
def test_live_source_returns_postings(source: str, tmp_path: Path) -> None:
    """One real refresh of one source: at least one posting comes back and is stored."""
    needed = KEYED.get(source, ())
    if any(not os.environ.get(name) for name in needed):
        pytest.skip(f"not checked: no key ({', '.join(needed)})")
    data = tmp_path / "live"
    data.mkdir()
    _profiles(data)
    if needed:
        (data / ".env").write_text("".join(f"{n}={os.environ[n]}\n" for n in needed), encoding="utf-8")
    ctx = open_context(data, log_to_file=False)

    async def go() -> object:
        orchestrator = Orchestrator(ctx)
        try:
            return await orchestrator.refresh(sources=[source], maintenance=False)
        finally:
            await orchestrator.aclose()

    try:
        report = asyncio.run(go())
    finally:
        ctx.close()
    runs = report.runs  # type: ignore[attr-defined]
    assert runs, f"{source}: nothing ran"
    assert any(run.status in ("ok", "partial") for run in runs), [(r.target, r.status, r.error) for r in runs]
    assert sum(run.fetched for run in runs) >= 1, f"{source}: no postings"
