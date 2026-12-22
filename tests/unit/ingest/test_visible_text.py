"""What a visitor can read on a page (P-058)."""

from __future__ import annotations

import pytest

from employmentmaxxing.ingest.html_scan import visible_text


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<title>Writer | Acme</title><p>Apply\n  <b>now</b></p>", "Writer | Acme Apply now"),
        ("<p>One</p><script>var a = '<p>job not found</p>';</script><p>Two</p>", "One Two"),
        ('<script type="application/json">{"gone": "Job not found"}</script>Hi', "Hi"),
        ("<style>.a::after{content:'job not found'}</style>Hi", "Hi"),
        ("<template><div>Job not found</div></template>Hi", "Hi"),
        ("<noscript>Job not found</noscript>Hi", "Hi"),
        ("<div hidden><div>Job</div> not found</div>Hi", "Hi"),
        ('<div style="color: red; display : none">Job not found</div>Hi', "Hi"),
        ('<div style="visibility:hidden">Job not found</div>Hi', "Hi"),
        ('<div style="display:block">Hi</div><!-- job not found -->', "Hi"),
        ("<input hidden>Hi<br hidden/> there", "Hi there"),  # these hold no text and have no end tag
        ("<p hidden>Never closed, so the rest is hidden too", ""),
        ("Tom &amp; Jerry", "Tom & Jerry"),
        ("", ""),
    ],
)
def test_visible_text(html: str, text: str) -> None:
    assert visible_text(html) == text
