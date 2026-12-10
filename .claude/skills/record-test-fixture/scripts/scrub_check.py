#!/usr/bin/env python3
"""Scan test fixtures for secrets and personal data.

Usage:  python scrub_check.py tests/fixtures [more paths...]
Exit 0 = clean, 1 = findings, 2 = usage error.

Allow-list: put exact strings (one per line, '#' comments allowed) in
<scanned dir>/.scrub-allow for genuine false positives, and say why in a comment.
Stdlib only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

SECRET_KV = re.compile(
    r"(?i)\b(app_key|app_id|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|client[_-]?secret|"
    r"secret[_-]?key|password|passwd|authorization(?:-key)?|x-api-key)\b"
    r"\s*[\"']?\s*[:=]\s*[\"']?(?:bearer\s+|basic\s+)?([^\"'&\s,}<>]{6,})"
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\d-])(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?![\d-])")
CANARY = re.compile(r"CANARY-SECRET")

SAFE_VALUES = {"<redacted>", "redacted", "REDACTED", "******", "xxxxxx", "example", "placeholder", "null"}
SAFE_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
SCANNED_SUFFIXES = {".json", ".xml", ".html", ".htm", ".txt", ".rss", ".yaml", ".yml", ".csv"}


def load_allow(root: Path) -> set[str]:
    allow_file = (root if root.is_dir() else root.parent) / ".scrub-allow"
    if not allow_file.exists():
        return set()
    return {
        line.strip()
        for line in allow_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def mask(value: str) -> str:
    return value if len(value) <= 6 else value[:3] + "…" + value[-2:]


def scan_text(text: str, allow: set[str]) -> list[tuple[int, str, str]]:
    findings: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in SECRET_KV.finditer(line):
            value = m.group(2)
            if value in SAFE_VALUES or value.lower() in SAFE_VALUES or m.group(0) in allow or value in allow:
                continue
            findings.append((lineno, "secret-like key/value", f"{m.group(1)}={mask(value)}"))
        for m in EMAIL.finditer(line):
            email = m.group(0)
            if email.lower().endswith(SAFE_EMAIL_DOMAINS) or email in allow:
                continue
            findings.append((lineno, "email address", mask(email)))
        for m in PHONE.finditer(line):
            phone = m.group(0)
            digits = re.sub(r"\D", "", phone)[-10:]
            if digits[3:7] == "5550" or phone in allow:  # 555-01xx fictional range
                continue
            findings.append((lineno, "phone number", mask(phone)))
        if CANARY.search(line):
            findings.append((lineno, "test canary secret", "CANARY-SECRET"))
    return findings


def iter_files(path: Path):
    if path.is_file():
        yield path
    elif path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file() and p.suffix.lower() in SCANNED_SUFFIXES:
                yield p


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    total = 0
    for arg in argv:
        root = Path(arg)
        if not root.exists():
            print(f"scrub_check: {root} does not exist", file=sys.stderr)
            return 2
        allow = load_allow(root)
        for f in iter_files(root):
            text = f.read_text(encoding="utf-8", errors="replace")
            for lineno, kind, snippet in scan_text(text, allow):
                print(f"{f}:{lineno}: {kind}: {snippet}")
                total += 1
    if total:
        print(
            f"\nscrub_check: {total} finding(s). Re-record with --env-param/--env-header, scrub the file, "
            f"or allow-list genuine false positives in .scrub-allow with a reason.",
            file=sys.stderr,
        )
        return 1
    print("scrub_check: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
