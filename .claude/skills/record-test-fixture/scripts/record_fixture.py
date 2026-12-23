#!/usr/bin/env python3
"""Record a live HTTP response as a scrubbed, trimmed, anonymized EmploymentMaxxing test fixture.

Example:
  python record_fixture.py --source lever --case board_basic \
      --url "https://api.lever.co/v0/postings/<real-site>?mode=json" \
      --max-items 5 --replace "<real-site>=acme" --replace "<Real Co>=Acme Inc"

Secrets: pass them through environment variables only:
  --env-param app_key=ADZUNA_APP_KEY        (adds ?app_key=$ADZUNA_APP_KEY)
  --env-header Authorization-Key=USAJOBS_API_KEY

Writes tests/fixtures/<source>/<case>.json, then runs scrub_check on it and
deletes the file if anything secret-looking remains. Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrub_check import scan_text

KEEP_HEADERS = {"content-type", "etag", "last-modified", "retry-after", "cf-mitigated"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\d-])(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?![\d-])")
SECRET_PARAM = re.compile(r"(?i)(key|token|secret|auth|password|app_id)")


def parse_pairs(values: list[str], sep: str) -> list[tuple[str, str]]:
    out = []
    for v in values:
        if sep not in v:
            sys.exit(f"record_fixture: expected NAME{sep}VALUE, got {v!r}")
        a, b = v.split(sep, 1)
        out.append((a.strip(), b.strip()))
    return out


def build_url(url: str, env_params: list[tuple[str, str]]) -> tuple[str, str]:
    """Return (real_url, redacted_url_for_meta)."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    for name, value in query:
        if SECRET_PARAM.search(name):
            print(
                f"record_fixture: warning: query param {name!r} looks secret; use --env-param instead.",
                file=sys.stderr,
            )
    real_q = list(query)
    meta_q = [(n, "<redacted>" if SECRET_PARAM.search(n) else v) for n, v in query]
    for name, env in env_params:
        if env not in os.environ:
            sys.exit(f"record_fixture: environment variable {env} is not set")
        real_q.append((name, os.environ[env]))
        meta_q.append((name, "<redacted>"))
    real = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(real_q)))
    meta = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(meta_q, safe="<>")))
    return real, meta


def fetch(url: str, method: str, headers: dict[str, str], body: bytes | None, timeout: int):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:  # keep 404/429 bodies: they make good fixtures
        return err.code, dict(err.headers.items()), err.read()


def largest_list(node: Any, path: str = "$") -> tuple[str, list[Any]] | None:
    best: tuple[str, list[Any]] | None = None
    if isinstance(node, list):
        best = (path, node)
        for i, child in enumerate(node[:3]):
            cand = largest_list(child, f"{path}[{i}]")
            if cand and len(cand[1]) > len(best[1]):
                best = cand
    elif isinstance(node, dict):
        for k, child in node.items():
            cand = largest_list(child, f"{path}.{k}")
            if cand and (best is None or len(cand[1]) > len(best[1])):
                best = cand
    return best


def trim_json(body: Any, n: int) -> dict[str, Any] | None:
    found = largest_list(body)
    if not found or len(found[1]) <= n:
        return None
    path, lst = found
    original = len(lst)
    del lst[n:]
    return {"path": path, "original_length": original, "kept": n}


def trim_rss(text: str, n: int) -> dict[str, Any] | None:
    items = list(re.finditer(r"<item\b.*?</item>", text, flags=re.DOTALL | re.IGNORECASE))
    if len(items) <= n:
        return None
    cut_start, cut_end = items[n].start(), items[-1].end()
    return {
        "path": "rss/item",
        "original_length": len(items),
        "kept": n,
        "_text": text[:cut_start] + text[cut_end:],
    }


def apply_replacements(text: str, pairs: list[tuple[str, str]]) -> str:
    # Longest originals first, so "Realco Industries" is replaced before "realco".
    for old, new in sorted(pairs, key=lambda p: len(p[0]), reverse=True):
        for o, nw in {
            (old, new),
            (old.lower(), new.lower()),
            (old.upper(), new.upper()),
            (old.title(), new.title()),
        }:
            if o:
                text = text.replace(o, nw)
    return text


def scrub_pii(text: str) -> str:
    def phone_sub(m: re.Match[str]) -> str:
        return "555-0100"

    text = EMAIL.sub(
        lambda m: (
            m.group(0)
            if m.group(0).lower().endswith(("example.com", "example.org", "example.net"))
            else "redacted@example.com"
        ),
        text,
    )
    return PHONE.sub(phone_sub, text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="connector id, e.g. greenhouse")
    ap.add_argument("--case", required=True, help="fixture case name, e.g. board_basic")
    ap.add_argument("--url", required=True)
    ap.add_argument("--method", default="GET", choices=["GET", "POST"])
    ap.add_argument("--json-body", help="JSON request body (POST)")
    ap.add_argument("--header", action="append", default=[], help="'Name: value' (non-secret)")
    ap.add_argument("--env-param", action="append", default=[], help="param=ENV_VAR (secret query param)")
    ap.add_argument("--env-header", action="append", default=[], help="Header=ENV_VAR (secret header)")
    ap.add_argument("--max-items", type=int, default=5)
    ap.add_argument("--replace", action="append", default=[], help="REAL=fictional (repeatable)")
    ap.add_argument("--out-dir", default="tests/fixtures")
    ap.add_argument("--force", action="store_true", help="overwrite an existing fixture")
    ap.add_argument("--timeout", type=int, default=30)
    args = ap.parse_args()

    if not re.fullmatch(r"[a-z0-9_]+", args.source) or not re.fullmatch(r"[a-z0-9_]+", args.case):
        sys.exit("record_fixture: --source and --case must be lowercase letters, digits, underscores")
    out = Path(args.out_dir) / args.source / f"{args.case}.json"
    if out.exists() and not args.force:
        sys.exit(f"record_fixture: {out} exists (use --force, or a new --case name to keep both)")

    real_url, meta_url = build_url(args.url, parse_pairs(args.env_param, "="))
    contact = os.environ.get("EMPLOYMENTMAXXING_CONTACT_EMAIL", "")
    headers = {
        "User-Agent": f"EmploymentMaxxing-fixture-recorder/1 (personal job search{'; ' + contact if contact else ''})",
        "Accept": "application/json, application/rss+xml, text/xml, text/html;q=0.8",
    }
    for line in args.header:
        name, value = line.split(":", 1)
        headers[name.strip()] = value.strip()
    secret_header_names = []
    for name, env in parse_pairs(args.env_header, "="):
        if env not in os.environ:
            sys.exit(f"record_fixture: environment variable {env} is not set")
        headers[name] = os.environ[env]
        secret_header_names.append(name)
    body_bytes = None
    if args.json_body:
        json.loads(args.json_body)  # validate
        body_bytes = args.json_body.encode()
        headers["Content-Type"] = "application/json"

    status, resp_headers, raw = fetch(real_url, args.method, headers, body_bytes, args.timeout)
    ctype = next((v for k, v in resp_headers.items() if k.lower() == "content-type"), "")
    text = raw.decode("utf-8", errors="replace")

    trimmed = None
    body: Any
    if "json" in ctype or text.lstrip()[:1] in ("{", "["):
        body_format = "json"
        body = json.loads(text)
        trimmed = trim_json(body, args.max_items)
        text = json.dumps(body, ensure_ascii=False)
    else:
        body_format = "xml" if ("xml" in ctype or "<rss" in text[:500]) else "html"
        if body_format == "xml":
            t = trim_rss(text, args.max_items)
            if t:
                text = t.pop("_text")
                trimmed = t

    text = scrub_pii(apply_replacements(text, parse_pairs(args.replace, "=")))
    body = json.loads(text) if body_format == "json" else text
    meta_url = apply_replacements(meta_url, parse_pairs(args.replace, "="))

    fixture = {
        "_meta": {
            "source": args.source,
            "case": args.case,
            "url": meta_url,
            "method": args.method,
            "request_body": json.loads(args.json_body) if args.json_body else None,
            "secret_headers_sent": secret_header_names,
            "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "trimmed": trimmed,
            "replacements": [new for _, new in parse_pairs(args.replace, "=")],
            "scrubbed": True,
            "synthetic": False,
        },
        "status": status,
        "headers": {k.lower(): v for k, v in resp_headers.items() if k.lower() in KEEP_HEADERS},
        "body_format": body_format,
        "body": body,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(fixture, indent=2, ensure_ascii=False)
    for secret in [os.environ[e] for _, e in parse_pairs(args.env_param + args.env_header, "=")]:
        if secret and secret in serialized:
            sys.exit("record_fixture: a secret value would have been written. Aborting, nothing saved.")
    out.write_text(serialized + "\n", encoding="utf-8")

    findings = scan_text(serialized, set())
    if findings:
        out.unlink()
        for lineno, kind, snippet in findings:
            print(f"{out}:{lineno}: {kind}: {snippet}", file=sys.stderr)
        print(
            "record_fixture: secret-looking content remained after scrubbing. Fixture deleted.",
            file=sys.stderr,
        )
        return 1
    print(
        f"record_fixture: wrote {out} (status {status}, {body_format}"
        f"{', trimmed ' + str(trimmed['original_length']) + '→' + str(trimmed['kept']) if trimmed else ''})"
    )
    if any(old in serialized for old, _ in parse_pairs(args.replace, "=")):
        print(
            "record_fixture: warning: some --replace originals still appear (check casing/URL-encoding).",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
