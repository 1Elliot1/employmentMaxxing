"""Claude board finder (D-094), pure parts: pricing, page digests, settings and log redaction."""

from __future__ import annotations

import json

import pytest

from employmentmaxxing.agent.board_finder import ANSWER_SCHEMA, Limits, estimate_input_tokens, request_for
from employmentmaxxing.agent.pricing import HIGHEST, PRICES, call_usage, dollars, worst_case_micro_usd
from employmentmaxxing.agent.tools import TOOLS, clean_text, digest_page, normalize_url
from employmentmaxxing.config import Settings, parse_settings
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.logging import Redactor
from emx_agent import answer, message, usage


def test_AT_AGENT_07_prices_every_kind_of_token() -> None:
    """Input, output, cache writes and cache reads each at the model's own rate (micro-dollars)."""
    response = answer(False, use=usage(1000, 200, cache_write=2000, cache_read=10_000))
    priced = call_usage(response)
    assert (priced.input_tokens, priced.output_tokens) == (1000, 200)
    assert (priced.cache_write_tokens, priced.cache_read_tokens) == (2000, 10_000)
    # 1000 x $4 + 200 x $20 + 2000 x $5 + 10000 x $0.20 per million tokens = 20,000 micro-dollars.
    assert priced.cost_micro_usd == 4000 + 4000 + 10_000 + 2000


def test_AT_AGENT_07_each_fallback_attempt_is_priced_at_its_own_model() -> None:
    """A declined attempt and its fallback are both billed: usage.iterations is the source of truth."""
    response = answer(
        False,
        use=usage(
            1000,
            200,
            iterations=[
                {**usage(1000, 10), "type": "message", "model": "claude-opus-5-5"},
                {**usage(1000, 200), "type": "fallback_message", "model": "claude-opus-4-8"},
            ],
        ),
    )
    # Opus 5.5: 1000 x 4 + 10 x 20 = 4,200. Opus 4.8: 1000 x 5 + 200 x 25 = 10,000.
    assert call_usage(response).cost_micro_usd == 4200 + 10_000


def test_AT_AGENT_07_unknown_model_is_priced_at_the_highest_rate() -> None:
    response = message(
        [{"type": "text", "text": "{}"}], "end_turn", model="claude-someday-9", use=usage(1000, 100)
    )
    assert call_usage(response).cost_micro_usd == 1000 * HIGHEST.input + 100 * HIGHEST.output
    assert HIGHEST.output == max(p.output for p in PRICES.values())


def test_AT_AGENT_07_worst_case_and_rounding_never_understate() -> None:
    # Every input token at the dearer cache-write rate, plus the whole output allowance.
    assert worst_case_micro_usd("claude-opus-5-5", 1000, 4096) == 1000 * 5 + 4096 * 20
    assert (
        worst_case_micro_usd("claude-someday-9", 1000, 10) == 1000 * HIGHEST.cache_write + 10 * HIGHEST.output
    )
    assert [dollars(v) for v in (0, 1, 10_000, 10_001, 2_000_000)] == [
        "$0.00",
        "$0.01",
        "$0.01",
        "$0.02",
        "$2.00",
    ]


def test_request_shape_for_each_model() -> None:
    """Strict tools, a cached prefix, low effort, a JSON answer; server-side fallbacks where offered."""
    opus = request_for("claude-opus-5-5", [{"role": "user", "content": "x"}], Limits())
    assert opus["max_tokens"] == 4096 and opus["cache_control"] == {"type": "ephemeral"}
    assert opus["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": ANSWER_SCHEMA},
    }
    assert opus["betas"] == ["server-side-fallback-2026-07-01"] and opus["fallbacks"] == "default"
    assert all(tool["strict"] is True for tool in opus["tools"]) and opus["tools"] is TOOLS
    assert "thinking" not in opus and "tool_choice" not in opus  # Opus 5.5 rejects disabling or forcing
    haiku = request_for("claude-haiku-5-5", [], Limits())
    assert "betas" not in haiku and "fallbacks" not in haiku  # Haiku has no server-side fallback


def test_estimate_errs_high() -> None:
    """About three characters per token, so a page of text is never underestimated."""
    small = estimate_input_tokens([{"role": "user", "content": "hi"}])
    big = estimate_input_tokens([{"role": "user", "content": "word " * 3000}])
    assert big - small >= 15_000 // 3 - 1


def test_digest_keeps_links_as_written_and_reads_no_code() -> None:
    html = (
        "<title> Careers </title><style>.x{}</style>"
        '<p>Hello <b>there</b></p><script>var token = "do not show";</script>'
        '<a href="/careers/openings#top">Open  positions</a>'
        '<a href="https://Acme.example/Team/">Team</a>'
        '<a href="mailto:jobs@acme.example">Mail</a><a href="javascript:alert(1)">x</a>'
        '<a href="ftp://acme.example/file">ftp</a>'
        '<a href="https://jobs.lever.co/acme">Jobs</a>'
        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
    )
    digest = digest_page(html, "https://acme.example/careers", 200)
    assert digest.title == "Careers"
    assert "Hello there" in digest.text and "do not show" not in digest.text
    urls = [link["url"] for link in digest.links]
    assert urls[0] == "https://jobs.lever.co/acme"  # job-board links first
    assert "https://acme.example/careers/openings" in urls  # fragment dropped, otherwise as written
    assert "https://Acme.example/Team/" in urls
    assert not any(u.startswith(("mailto:", "javascript:", "ftp:")) for u in urls)
    assert digest.links[urls.index("https://acme.example/careers/openings")]["text"] == "Open positions"
    assert "https://boards.greenhouse.io/acme" in digest.board_links
    result = json.loads(digest.as_tool_result())
    assert result["note"].startswith("Untrusted content")


def test_digest_sizes_are_bounded() -> None:
    links = "".join(f'<a href="/p{n}">page {n}</a>' for n in range(300))
    digest = digest_page(f"<p>{'x' * 20_000}</p>{links}", "https://acme.example/", 200)
    assert len(digest.links) == 80 and len(digest.text) <= 4000


def test_clean_text_and_normalize_url() -> None:
    assert clean_text("a\x1b[31m b\u0000\n\n c", 50) == "a[31m b c"
    assert clean_text("x" * 20, 10) == "x" * 9 + "…"
    assert normalize_url("HTTPS://Acme.Example/Careers/#top") == "https://acme.example/Careers"
    assert normalize_url("https://acme.example/") == "https://acme.example/"


def test_AT_AGENT_01_finder_settings_default_off_and_are_validated() -> None:
    assert Settings().board_finder_enabled is False
    assert parse_settings({}).board_finder_model == "claude-opus-5-5"
    ok = parse_settings({"board_finder_enabled": True, "board_finder_model": "claude-haiku-5-5"})
    assert ok.board_finder_enabled and ok.board_finder_model == "claude-haiku-5-5"
    for bad in (
        {"board_finder_enabled": "yes"},
        {"board_finder_model": "gpt-4"},
        {"board_finder_monthly_cents": 0},
        {"board_finder_monthly_cents": 100_000},
        {"board_finder_run_cents": 501},
    ):
        with pytest.raises(ConfigError):
            parse_settings(bad)


def test_AT_AGENT_08_anthropic_keys_are_redacted_even_before_they_are_learned() -> None:
    redactor = Redactor()
    line = "sent x-api-key: sk-ant-test0-abcdefXYZ_123 and Authorization: Bearer sk-ant-test1-qwerty99"
    cleaned = redactor.redact(line)
    assert "sk-ant-test0-abcdefXYZ_123" not in cleaned and "qwerty99" not in cleaned
    assert redactor.redact("key=sk-ant-zzzzzzzz").count("<redacted>") >= 1
