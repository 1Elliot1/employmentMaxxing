"""Helpers for the Claude board finder tests (D-094): a scripted model and fake careers pages.

No test calls the Anthropic API. `ScriptedClaude` stands in for `client.beta.messages`: it returns
real SDK `BetaMessage` objects in order and keeps a copy of every request. The careers pages
belong to fictional companies (acme, globex, initech) on reserved `.example` domains.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
from anthropic.types.beta import BetaMessage

from employmentmaxxing.agent.board_finder import plain_data

START = "https://acme.example/careers"
OPENINGS = "https://acme.example/careers/openings"
GH_BOARD = "https://job-boards.greenhouse.io/acme"
GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
LEVER_GLOBEX_API = "https://api.lever.co/v0/postings/globex"
LEVER_GLOBEX_EU_API = "https://api.eu.lever.co/v0/postings/globex"  # Lever tries its EU host after a 404
GH_CANONICAL = "https://boards.greenhouse.io/acme"  # how the board parser writes the link
CANARY_KEY = "sk-ant-test0-canary7Q2xV9wLm4Tz8Rk1Hs6Pd3Nb5Fc0Yg"

Turn = BetaMessage | Callable[[dict[str, Any]], BetaMessage] | Exception


def usage(
    input_tokens: int = 1000,
    output_tokens: int = 200,
    cache_write: int = 0,
    cache_read: int = 0,
    iterations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A usage block as the API reports it."""
    data: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": cache_write,
        "cache_read_input_tokens": cache_read,
    }
    if iterations is not None:
        data["iterations"] = iterations
    return data


def message(
    content: list[dict[str, Any]],
    stop_reason: str,
    *,
    model: str = "claude-opus-5-5",
    use: dict[str, Any] | None = None,
) -> BetaMessage:
    """A real SDK message object, as `beta.messages.create` returns it."""
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": use or usage(),
        }
    )


_THINKING = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}


def tool_calls(*calls: tuple[str, str], use: dict[str, Any] | None = None) -> BetaMessage:
    """Claude asking for tools: ("open_page", url) or ("check_board_link", url) pairs."""
    blocks: list[dict[str, Any]] = [dict(_THINKING)]
    for number, (name, url) in enumerate(calls):
        blocks.append({"type": "tool_use", "id": f"toolu_{number:02d}", "name": name, "input": {"url": url}})
    return message(blocks, "tool_use", use=use)


def answer(found: bool, board_url: str = "", evidence: str = "", **kwargs: Any) -> BetaMessage:
    """Claude's final JSON answer."""
    text = json.dumps({"found": found, "board_url": board_url, "evidence": evidence})
    return message([dict(_THINKING), {"type": "text", "text": text}], "end_turn", **kwargs)


def text_answer(text: str, stop_reason: str = "end_turn") -> BetaMessage:
    """A final message with arbitrary text (for malformed answers)."""
    return message([{"type": "text", "text": text}], stop_reason)


class ScriptedClaude:
    """Returns the scripted turns in order; records a copy of every request."""

    def __init__(self, *turns: Turn) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, Any]] = []
        self.closed = False

    async def create(self, **kwargs: Any) -> BetaMessage:
        self.requests.append(json.loads(json.dumps(plain_data(kwargs))))
        if not self.turns:
            raise AssertionError("the script ran out: the loop made more calls than expected")
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn(kwargs) if callable(turn) else turn

    async def aclose(self) -> None:
        self.closed = True

    def tool_results(self, request: int) -> list[dict[str, Any]]:
        """The tool results sent in request number `request` (0-based)."""
        last = self.requests[request]["messages"][-1]
        return [block for block in last["content"] if block.get("type") == "tool_result"]


def html_page(body: str, title: str = "Careers at Acme") -> Callable[[httpx.Request], httpx.Response]:
    """A responder serving an HTML page."""

    def respond(request: httpx.Request) -> httpx.Response:
        html = f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"
        return httpx.Response(
            200, headers={"content-type": "text/html; charset=utf-8"}, content=html.encode(), request=request
        )

    return respond


START_PAGE = html_page(
    "<h1>Join Acme</h1><p>We build rockets.</p>"
    '<a href="/careers/openings#top">See open positions</a> '
    '<a href="https://social.example/acme">Follow us</a>'
    "<script>window.config = {};</script>"
)
OPENINGS_PAGE = html_page(
    '<h1>Open positions</h1><a href="https://job-boards.greenhouse.io/acme">View all jobs</a>', "Openings"
)
# The same page with its list built by a script, as most are: detection finds nothing by itself there.
SCRIPTED_PAGE = html_page('<h1>Open positions</h1><div id="jobs"></div>', "Openings")
