#!/usr/bin/env python3
"""EmploymentMaxxing milestone quality gate.

Runs the checks defined in docs/ACCEPTANCE.md §1 and the acceptance-test ID
coverage check from §4, then writes .gate/report-M<N>.md and .gate/result-M<N>.json.

Stdlib only, so it runs before the project's own dependencies exist.
Usage:
    uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone 3
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

PASS, FAIL, SKIP, WARN = "PASS", "FAIL", "SKIP", "WARN"
CRITICAL_COVERAGE = {
    "src/employmentmaxxing/normalize/": 95.0,
    "src/employmentmaxxing/match/": 95.0,
    "src/employmentmaxxing/scoring/": 95.0,
    "src/employmentmaxxing/search/query_parser.py": 95.0,
    "src/employmentmaxxing/ingest/liveness.py": 95.0,
}
OVERALL_COVERAGE = 85.0
SKILLS_DIR = Path(__file__).resolve().parents[2]
SCRUB_CHECK = SKILLS_DIR / "record-test-fixture" / "scripts" / "scrub_check.py"


@dataclass
class CheckResult:
    id: str
    name: str
    status: str
    detail: str = ""
    required: bool = True
    output_tail: str = ""


@dataclass
class GateResult:
    milestone: int
    started_at: str
    finished_at: str = ""
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.status != FAIL for c in self.checks if c.required)


def find_root() -> Path:
    here = Path.cwd().resolve()
    for p in [here, *here.parents]:
        if (p / "SPEC.md").exists() and (p / "docs" / "ACCEPTANCE.md").exists():
            return p
    sys.exit(
        "run_gate: could not find the EmploymentMaxxing repo root (SPEC.md + docs/ACCEPTANCE.md). Run from inside the repo."
    )


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 3600) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            cwd=cwd,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        return 127, f"command not found: {exc}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s: {' '.join(cmd)}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def tail(text: str, n: int = 40) -> str:
    lines = text.strip().splitlines()
    return "\n".join(lines[-n:])


def uv(*args: str) -> list[str]:
    return ["uv", "run", *args]


# ---------------------------------------------------------------- checks


def check_cmd(
    cid: str, name: str, cmd: list[str], root: Path, required: bool = True, env: dict[str, str] | None = None
) -> CheckResult:
    code, out = run(cmd, root, env)
    if code == 0:
        return CheckResult(cid, name, PASS, required=required)
    return CheckResult(cid, name, FAIL, f"exit {code}", required, tail(out))


def check_types(root: Path) -> CheckResult:
    pyproject = (
        (root / "pyproject.toml").read_text(encoding="utf-8") if (root / "pyproject.toml").exists() else ""
    )
    if "[tool.pyright]" in pyproject and "[tool.mypy]" not in pyproject:
        return check_cmd("Q3", "pyright (strict)", uv("pyright", "src"), root)
    return check_cmd("Q3", "mypy --strict src/", uv("mypy", "--strict", "src"), root)


def check_tests(root: Path, gate_dir: Path, milestone: int) -> list[CheckResult]:
    junit = gate_dir / "junit.xml"
    cov_json = gate_dir / "coverage.json"
    cmd = uv(
        "pytest",
        "-m",
        "not e2e and not live and not perf",
        "--cov=employmentmaxxing",
        f"--cov-report=json:{cov_json}",
        f"--junitxml={junit}",
        "-q",
    )
    code, out = run(cmd, root)
    results: list[CheckResult] = []
    if code == 5:  # no tests collected
        status = WARN if milestone == 0 else FAIL
        results.append(
            CheckResult("Q4", "pytest (unit+integration)", status, "no tests collected", True, tail(out))
        )
    elif code != 0:
        results.append(CheckResult("Q4", "pytest (unit+integration)", FAIL, f"exit {code}", True, tail(out)))
    else:
        bad_skips = unjustified_skips(junit, milestone)
        if bad_skips:
            results.append(
                CheckResult(
                    "Q4",
                    "pytest (unit+integration)",
                    FAIL,
                    f"{len(bad_skips)} skip(s) not deferred to a later milestone",
                    True,
                    "\n".join(bad_skips[:20]),
                )
            )
        else:
            results.append(CheckResult("Q4", "pytest (unit+integration)", PASS, summarize_junit(junit)))
    results.append(check_coverage(cov_json, milestone))
    return results


def summarize_junit(junit: Path) -> str:
    if not junit.exists():
        return ""
    root = ET.parse(junit).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    t = sum(int(s.get("tests", 0)) for s in suites)
    f = sum(int(s.get("failures", 0)) for s in suites)
    e = sum(int(s.get("errors", 0)) for s in suites)
    sk = sum(int(s.get("skipped", 0)) for s in suites)
    return f"{t} tests, {f} failures, {e} errors, {sk} skipped"


def unjustified_skips(junit: Path, milestone: int) -> list[str]:
    """A skip is allowed only if its reason names a LATER milestone (e.g. 'M5: scoring').

    This stops a skipped stub from counting as coverage at the milestone that owns it.
    """
    if not junit.exists():
        return []
    bad = []
    for case in ET.parse(junit).getroot().iter("testcase"):
        sk = case.find("skipped")
        if sk is None:
            continue
        msg = (sk.get("message") or "") + " " + (sk.text or "")
        named = [int(n) for n in re.findall(r"\bM([0-8])\b", msg)]
        if not named or max(named) <= milestone:
            bad.append(f"{case.get('classname')}::{case.get('name')}: {msg.strip()[:120]}")
    return bad


def check_coverage(cov_json: Path, milestone: int) -> CheckResult:
    if milestone < 1:
        return CheckResult("Q5", "coverage thresholds", SKIP, "required from M1", required=False)
    if not cov_json.exists():
        return CheckResult("Q5", "coverage thresholds", FAIL, "no coverage.json (did pytest-cov run?)")
    data = json.loads(cov_json.read_text(encoding="utf-8"))
    overall = float(data.get("totals", {}).get("percent_covered", 0.0))
    problems = []
    if overall < OVERALL_COVERAGE:
        problems.append(f"overall {overall:.1f}% < {OVERALL_COVERAGE}%")
    files = data.get("files", {})
    for prefix, threshold in CRITICAL_COVERAGE.items():
        matched = {k: v for k, v in files.items() if k.replace("\\", "/").startswith(prefix)}
        if not matched:
            continue
        # Lines and branches together, as coverage.py's own percent_covered counts them (D-103);
        # the branch counts are absent when branch coverage is off.
        stmts = sum(v["summary"]["num_statements"] + v["summary"].get("num_branches", 0) for v in matched.values())
        covered = sum(v["summary"]["covered_lines"] + v["summary"].get("covered_branches", 0) for v in matched.values())
        pct = 100.0 * covered / stmts if stmts else 100.0
        if pct < threshold:
            problems.append(f"{prefix} {pct:.1f}% < {threshold}%")
    if problems:
        return CheckResult("Q5", "coverage thresholds", FAIL, "; ".join(problems))
    return CheckResult("Q5", "coverage thresholds", PASS, f"overall {overall:.1f}%")


def check_socket_isolation(root: Path) -> CheckResult:
    texts = []
    for name in ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"):
        p = root / name
        if p.exists():
            texts.append(p.read_text(encoding="utf-8"))
    if any("--disable-socket" in t for t in texts):
        return CheckResult("Q6", "network isolation (pytest-socket)", PASS)
    return CheckResult(
        "Q6",
        "network isolation (pytest-socket)",
        FAIL,
        "add '--disable-socket --allow-unix-socket' to pytest addopts",
    )


def check_fixtures(root: Path, milestone: int) -> CheckResult:
    fixtures = root / "tests" / "fixtures"
    if not fixtures.exists() or not any(fixtures.rglob("*.*")):
        status = SKIP if milestone < 1 else WARN
        return CheckResult("Q7", "fixture secret/PII scan", status, "no fixtures yet", required=False)
    if not SCRUB_CHECK.exists():
        return CheckResult("Q7", "fixture secret/PII scan", FAIL, f"missing {SCRUB_CHECK}")
    return check_cmd("Q7", "fixture secret/PII scan", [sys.executable, str(SCRUB_CHECK), str(fixtures)], root)


def check_audit(root: Path) -> CheckResult:
    code, out = run(uv("pip-audit", "--progress-spinner", "off"), root)
    if code == 0:
        return CheckResult("Q8", "dependency audit (pip-audit)", PASS)
    if "command not found" in out or "Failed to spawn" in out or "No such file" in out:
        return CheckResult(
            "Q8",
            "dependency audit (pip-audit)",
            FAIL,
            "pip-audit not installed: add it to the dev dependency group",
            True,
            tail(out),
        )
    return CheckResult("Q8", "dependency audit (pip-audit)", FAIL, f"exit {code}", True, tail(out))


def check_migrations(root: Path) -> CheckResult:
    if not (root / "alembic.ini").exists():
        return CheckResult("Q9", "alembic upgrade head + check", FAIL, "alembic.ini not found")
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            "EMPLOYMENTMAXXING_DB_URL": f"sqlite:///{Path(tmp) / 'gate.db'}",
            "EMPLOYMENTMAXXING_DATA_DIR": tmp,
        }
        code, out = run(uv("alembic", "upgrade", "head"), root, env)
        if code != 0:
            return CheckResult("Q9", "alembic upgrade head + check", FAIL, "upgrade failed", True, tail(out))
        code, out = run(uv("alembic", "check"), root, env)
        if code != 0:
            return CheckResult(
                "Q9", "alembic upgrade head + check", FAIL, "model/migration drift", True, tail(out)
            )
    return CheckResult("Q9", "alembic upgrade head + check", PASS)


def check_marker(
    cid: str, name: str, marker: str, root: Path, required_from: int, milestone: int, skip_flag: bool = False
) -> CheckResult:
    if milestone < required_from:
        return CheckResult(cid, name, SKIP, f"required from M{required_from}", required=False)
    if skip_flag:
        return CheckResult(cid, name, SKIP, "skipped by flag: NOT a pass for this milestone", required=True)
    code, out = run(uv("pytest", "-m", marker, "-q"), root)
    if code == 0:
        return CheckResult(cid, name, PASS)
    if code == 5:
        return CheckResult(cid, name, FAIL, f"no '{marker}' tests collected", True, tail(out))
    return CheckResult(cid, name, FAIL, f"exit {code}", True, tail(out))


# ------------------------------------------------------- acceptance IDs

ID_RE = re.compile(r"(AT-[A-Z0-9]+-|E2E-)(\d{2})(?:\.\.(\d{2}))?")
BARE_RE = re.compile(r"^\s*(\d{2})(?:\.\.(\d{2}))?\b")


def expand(prefix: str, a: str, b: str | None) -> list[str]:
    start, end = int(a), int(b) if b else int(a)
    return [f"{prefix}{i:02d}" for i in range(start, end + 1)]


def parse_row_ids(row: str) -> set[str]:
    ids: set[str] = set()
    prefix: str | None = None
    # Rows look like "AT-SRC-01..04, 07 for greenhouse; AT-SRC-06; E2E-01 (partial)".
    # A bare number at the start of a comma segment inherits the previous prefix.
    for segment in row.split(","):
        bare = BARE_RE.match(segment)
        if bare and prefix:
            ids.update(expand(prefix, bare.group(1), bare.group(2)))
        for m in ID_RE.finditer(segment):
            prefix = m.group(1)
            ids.update(expand(prefix, m.group(2), m.group(3)))
    return ids


def required_ids(acceptance: str, milestone: int) -> set[str]:
    all_defined = {f"{p}{n}" for p, n, _ in ID_RE.findall(acceptance.split("## 4.")[0])}
    if milestone >= 8:
        return all_defined
    ids: set[str] = set()
    table = acceptance.split("## 4.")[1].split("## 5.")[0] if "## 4." in acceptance else ""
    for line in table.splitlines():
        m = re.match(r"\|\s*M(\d)\s*\|(.*)\|\s*$", line)
        if m and int(m.group(1)) <= milestone:
            ids |= parse_row_ids(m.group(2))
    return ids & all_defined if all_defined else ids


def check_acceptance_ids(root: Path, milestone: int) -> CheckResult:
    acceptance = (root / "docs" / "ACCEPTANCE.md").read_text(encoding="utf-8")
    need = required_ids(acceptance, milestone)
    tests_dir = root / "tests"
    corpus = ""
    if tests_dir.exists():
        corpus = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in tests_dir.rglob("*.py"))
    missing = sorted(i for i in need if i not in corpus and i.replace("-", "_") not in corpus)
    if missing:
        return CheckResult(
            "AT",
            "acceptance IDs have tests",
            FAIL,
            f"{len(missing)} of {len(need)} required IDs have no test",
            True,
            ", ".join(missing),
        )
    return CheckResult("AT", "acceptance IDs have tests", PASS, f"{len(need)} IDs covered")


def check_todos(root: Path, milestone: int) -> CheckResult:
    src = root / "src"
    offenders = []
    if src.exists():
        for p in src.rglob("*.py"):
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if re.search(r"\b(TODO|FIXME)\b", line) and not re.search(r"D-\d{3}|#\d+|issue", line):
                    offenders.append(f"{p.relative_to(root)}:{n}: {line.strip()[:100]}")
    if not offenders:
        return CheckResult("TODO", "untracked TODO/FIXME in src/", PASS, required=milestone >= 8)
    status = FAIL if milestone >= 8 else WARN
    return CheckResult(
        "TODO",
        "untracked TODO/FIXME in src/",
        status,
        f"{len(offenders)} found",
        milestone >= 8,
        "\n".join(offenders[:20]),
    )


# --------------------------------------------------------------- report


def write_report(gate: GateResult, gate_dir: Path) -> Path:
    lines = [
        f"### M{gate.milestone}: {gate.finished_at[:10]}",
        f"- run_gate.py result: **{'PASS' if gate.passed else 'FAIL'}** (exit {0 if gate.passed else 1})",
        "",
        "| ID | Check | Status | Detail |",
        "|---|---|---|---|",
    ]
    for c in gate.checks:
        req = "" if c.required else " (optional)"
        lines.append(f"| {c.id} | {c.name}{req} | {c.status} | {c.detail.replace('|', '/')} |")
    failures = [c for c in gate.checks if c.status in (FAIL, WARN) and c.output_tail]
    if failures:
        lines += ["", "<details><summary>Failure output</summary>", ""]
        for c in failures:
            lines += [f"**{c.id}: {c.name}**", "```", c.output_tail, "```"]
        lines += ["</details>"]
    if gate.milestone >= 8:
        lines += [
            "",
            (
                "Manual DoD items (ACCEPTANCE §5) still need evidence: live check (docs/LIVE_CHECK.md), "
                "usefulness smoke test, fresh-install test per OS, README content, CHANGELOG v1.0.0."
            ),
        ]
    lines += [
        "",
        "- ATs covered: (list) · Deviations: (DECISIONS links or 'none') · Blocked on human: (or 'none')",
    ]
    out = gate_dir / f"report-M{gate.milestone}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (gate_dir / f"result-M{gate.milestone}.json").write_text(
        json.dumps({**asdict(gate), "passed": gate.passed}, indent=2), encoding="utf-8"
    )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--milestone", "-m", type=int, required=True, choices=range(9))
    ap.add_argument("--quick", action="store_true", help="Q1-Q4 only; never counts as a gate pass")
    ap.add_argument("--skip-e2e", action="store_true")
    ap.add_argument(
        "--e2e-elsewhere",
        action="store_true",
        help="Q10 isn't run here because the same commit's E2E runs on another machine (the Linux check "
        "in WSL, whose browser can't start without system packages; D-102). Unlike --skip-e2e, the "
        "gate can still pass; say where E2E ran",
    )
    ap.add_argument(
        "--ci",
        action="store_true",
        help="CI runners: Q1-Q10 as docs/ACCEPTANCE.md section 1 defines for CI; Q11 (perf) is measured "
        "on the reference machine, because shared CI runners vary too much in speed",
    )
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    root = find_root()
    gate_dir = root / ".gate"
    gate_dir.mkdir(exist_ok=True)

    if args.report_only:
        data = json.loads((gate_dir / f"result-M{args.milestone}.json").read_text(encoding="utf-8"))
        data.pop("passed", None)
        gate = GateResult(
            data["milestone"],
            data["started_at"],
            data["finished_at"],
            [CheckResult(**c) for c in data["checks"]],
        )
        print(write_report(gate, gate_dir).read_text(encoding="utf-8"))
        return 0 if gate.passed else 1

    if shutil.which("uv") is None:
        print(
            "run_gate: 'uv' is not on PATH. Install uv first (https://docs.astral.sh/uv/).", file=sys.stderr
        )
        return 2

    m = args.milestone
    gate = GateResult(m, _dt.datetime.now(_dt.timezone.utc).isoformat())
    gate.checks.append(check_cmd("Q1", "ruff check", uv("ruff", "check", "."), root))
    gate.checks.append(check_cmd("Q2", "ruff format --check", uv("ruff", "format", "--check", "."), root))
    gate.checks.append(check_types(root))
    gate.checks.extend(check_tests(root, gate_dir, m))
    if not args.quick:
        gate.checks.append(check_socket_isolation(root))
        gate.checks.append(check_fixtures(root, m))
        gate.checks.append(check_audit(root))
        gate.checks.append(check_migrations(root))
        if args.e2e_elsewhere and not args.skip_e2e:
            gate.checks.append(
                CheckResult(
                    "Q10",
                    "E2E (Playwright)",
                    SKIP,
                    "runs on another machine for this commit (--e2e-elsewhere, D-102)",
                    required=False,
                )
            )
        else:
            gate.checks.append(check_marker("Q10", "E2E (Playwright)", "e2e", root, 2, m, args.skip_e2e))
        if args.ci:
            gate.checks.append(
                CheckResult(
                    "Q11",
                    "performance budgets",
                    SKIP,
                    "CI runs Q1-Q10 (ACCEPTANCE section 1); Q11 is measured on the reference machine",
                    required=False,
                )
            )
        else:
            gate.checks.append(check_marker("Q11", "performance budgets", "perf", root, 8, m))
        gate.checks.append(check_acceptance_ids(root, m))
        gate.checks.append(check_todos(root, m))
    else:
        gate.checks.append(
            CheckResult(
                "--",
                "QUICK MODE",
                WARN,
                "Q1-Q4 only; this is NOT a gate pass, so don't paste it into PROGRESS.md",
                required=False,
            )
        )
    gate.finished_at = _dt.datetime.now(_dt.timezone.utc).isoformat()

    report = write_report(gate, gate_dir)
    width = max(len(c.name) for c in gate.checks) + 2
    for c in gate.checks:
        print(f"{c.status:5} {c.id:5} {c.name:<{width}} {c.detail}")
    print(f"\nGate M{m}: {'PASS' if gate.passed else 'FAIL'}. Report: {report.relative_to(root)}")
    return 0 if gate.passed else 1


if __name__ == "__main__":
    sys.exit(main())
