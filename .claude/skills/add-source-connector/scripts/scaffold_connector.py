#!/usr/bin/env python3
"""Scaffold a EmploymentMaxxing connector: module, contract-test stubs, fixture folder.

Usage (from the repo root):
  python .claude/skills/add-source-connector/scripts/scaffold_connector.py \
      --id workable --kind ats --display-name "Workable" \
      --attribution-url "https://www.workable.com" --tier 1

Never overwrites existing files. Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from string import Template

ASSETS = Path(__file__).resolve().parent.parent / "assets"
KIND_DIRS = {"ats": "ats", "api": "apis", "feed": "feeds", "scraper": "plugins"}
DEFAULT_MILESTONE = {  # SPEC §12 build plan
    "greenhouse": 1,
    "lever": 1,
    "ashby": 1,
    "smartrecruiters": 3,
    "workable": 3,
    "workday": 3,
    "jsonld": 3,
    "adzuna": 4,
    "usajobs": 4,
    "remotive": 4,
    "himalayas": 4,
    "jobicy": 4,
    "remoteok": 4,
    "wwr": 4,
    "problogger": 4,
    "superpath": 4,
    "jobspy": 7,
}


def find_root() -> Path:
    here = Path.cwd().resolve()
    for p in [here, *here.parents]:
        if (p / "SPEC.md").exists():
            return p
    sys.exit("scaffold_connector: run from inside the EmploymentMaxxing repo (SPEC.md not found)")


def write_new(path: Path, content: str) -> str:
    if path.exists():
        return f"skip (exists)  {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"created        {path}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", required=True, help="connector id, lowercase, e.g. workable")
    ap.add_argument("--kind", required=True, choices=sorted(KIND_DIRS))
    ap.add_argument("--display-name", required=True)
    ap.add_argument("--attribution-url", required=True)
    ap.add_argument(
        "--tier",
        type=int,
        choices=[1, 2, 3, 4],
        required=True,
        help="1=ATS/official, 2=API, 3=feed, 4=scraper",
    )
    ap.add_argument(
        "--milestone",
        type=int,
        choices=range(1, 9),
        help="milestone that must implement it (defaults from SPEC §12)",
    )
    args = ap.parse_args()

    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.id):
        sys.exit("scaffold_connector: --id must be lowercase letters/digits/underscores")
    milestone = args.milestone or DEFAULT_MILESTONE.get(args.id)
    if milestone is None:
        sys.exit("scaffold_connector: unknown id; pass --milestone explicitly")

    root = find_root()
    class_name = "".join(part.capitalize() for part in args.id.split("_")) + "Connector"
    values = {
        "id": args.id,
        "kind": args.kind,
        "display_name": args.display_name,
        "attribution_url": args.attribution_url,
        "tier": str(args.tier),
        "class_name": class_name,
        "milestone": str(milestone),
    }
    module = Template((ASSETS / "connector_template.py.tmpl").read_text(encoding="utf-8")).substitute(values)
    tests = Template((ASSETS / "test_connector_template.py.tmpl").read_text(encoding="utf-8")).substitute(
        values
    )
    fixture_readme = (
        f"# Fixtures for {args.display_name}\n\n"
        "Record with the record-test-fixture skill. Minimum cases:\n"
        "- `board_basic` or `search_basic`: a normal response\n"
        "- one edge case: `empty`, `not_found_404`, `page_2`, `malformed_date`, `rate_limited_429` (synthetic)\n"
        "Use fictional companies (acme, globex, initech, umbrella) via --replace.\n"
    )

    pkg_dir = root / "src" / "employmentmaxxing" / "connectors" / KIND_DIRS[args.kind]
    report = [
        write_new(pkg_dir / f"{args.id}.py", module),
        write_new(root / "tests" / "integration" / "connectors" / f"test_{args.id}.py", tests),
        write_new(root / "tests" / "fixtures" / args.id / "README.md", fixture_readme),
    ]
    if not (pkg_dir / "__init__.py").exists():
        report.append(write_new(pkg_dir / "__init__.py", ""))
    print("\n".join(report))
    print(f"""
Next steps (add-source-connector skill):
  1. Register it in src/employmentmaxxing/connectors/registry.py:
       from employmentmaxxing.connectors.{KIND_DIRS[args.kind]}.{args.id} import {class_name}
       REGISTRY["{args.id}"] = {class_name}
  2. Record fixtures (record-test-fixture skill) into tests/fixtures/{args.id}/
  3. Implement fetch() + normalize() against the fixture; set the policy from docs/SOURCES.md
  4. Replace the skipped test stubs (they will fail the M{milestone} gate while skipped)
  5. Update docs/SOURCES.md (clear "(verify)"), the Sources page blurb, DECISIONS if needed
  6. uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone {milestone} --quick""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
