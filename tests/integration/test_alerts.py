"""Alerts about Strong matches (D-118): AT-ALERT-01 and AT-ALERT-02."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from employmentmaxxing import cli, cli_ingest
from employmentmaxxing.clock import FrozenClock, SystemClock
from employmentmaxxing.config import parse_settings
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.ingest.runs import RefreshReport
from employmentmaxxing.notify.alerts import (
    MAX_JOBS,
    REMEMBERED,
    alert_state,
    run_alerts,
    scheduled_alerts,
)
from employmentmaxxing.notify.mailer import MAIL_LABELS, MailError
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.scheduler import Scheduler, record_full_refresh
from employmentmaxxing.settings_store import apply_to_context, save_company_blocklist, save_settings
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
APP = "http://127.0.0.1:8765"
ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
CONFIG = """\
timezone = "America/New_York"
alerts_enabled = true
smtp_host = "smtp.example.com"
smtp_from = "me@example.com"
"""


@pytest.fixture
def mail_ctx(tmp_path: Path) -> Iterator[AppContext]:
    data = tmp_path / "alert-data"
    data.mkdir()
    (data / "config.toml").write_text(CONFIG, encoding="utf-8")
    context = open_context(data, clock=FrozenClock(NOW))
    with context.session_factory() as session:
        create_saved(session, "Writers", "q=title:writer", NOW - timedelta(days=9), notify=True)
        create_saved(session, "Engineers", "q=title:engineer", NOW - timedelta(days=9), notify=False)
        session.commit()
    yield context
    context.close()


class Outbox:
    """Stands in for `send_mail`."""

    def __init__(self, error: str | None = None) -> None:
        self.sent: list[EmailMessage] = []
        self.error = error
        self.calls = 0

    def __call__(self, settings: Any, secrets: Any, message: EmailMessage) -> None:
        self.calls += 1
        if self.error:
            raise MailError(self.error)
        self.sent.append(message)

    @property
    def subjects(self) -> list[str]:
        return [str(message["Subject"]) for message in self.sent]

    def text(self, number: int = -1) -> str:
        part = self.sent[number].get_body(("plain",))
        assert part is not None
        return str(part.get_content())


def add(
    ctx: AppContext, title: str = "Senior Writer", score: int | None = 82, hours: float = 1, **fields: Any
) -> int:
    """A job first seen `hours` ago."""
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(
            session, source="remotive", posted=now - timedelta(hours=hours), now=now, title=title, **fields
        )
        job.score = score
        session.commit()
        return int(job.id)


def advance(ctx: AppContext, **by: float) -> datetime:
    clock = ctx.clock
    assert isinstance(clock, FrozenClock)
    clock.advance(timedelta(**by))
    return clock.now()


def refreshed(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        record_full_refresh(session, ctx.clock.now())


def state(ctx: AppContext) -> dict[str, Any]:
    with ctx.session_factory() as session:
        return alert_state(session)


def test_AT_ALERT_01_which_jobs_are_sent_and_only_once(mail_ctx: AppContext) -> None:
    """AT-ALERT-01: new Strong matches of searches with "Email me" on, not opened yet, once each."""
    best = add(mail_ctx, "Lead <b>Writer</b>", 91, company="Globex")
    edge = add(mail_ctx, "Senior Writer", 75, hours=23.9)
    add(mail_ctx, "Junior Writer", 74)
    add(mail_ctx, "Unscored Writer", None)
    add(mail_ctx, "Yesterday's Writer", 95, hours=24.1)
    add(mail_ctx, "Security Engineer", 99)  # its search doesn't email
    for seen in ("seen", "saved", "dismissed"):
        add(mail_ctx, f"{seen} Writer", 90, state=seen)
    add(mail_ctx, "Hidden Writer", 90, company="Initech")
    with mail_ctx.session_factory() as session, session.begin():
        save_company_blocklist(session, ["Initech"])
        create_saved(session, "Seniors", "q=title:senior", NOW - timedelta(days=9), notify=True)
    outbox = Outbox()
    assert run_alerts(mail_ctx, NOW, sender=outbox).status == "sent"
    assert outbox.subjects == ["EmploymentMaxxing: 2 strong matches"]
    text = outbox.text()
    assert "Strong matches: 2 new" in text
    assert text.index(f"{APP}/jobs/{best}") < text.index(f"{APP}/jobs/{edge}")  # best first
    assert text.count("/jobs/") == 2 and "Globex (score 91, Strong; Remotive)" in text
    page = outbox.sent[0].get_body(("html",))
    assert page is not None and "&lt;b&gt;Writer" in page.get_content()
    assert outbox.sent[0]["To"] == "me@example.com"
    assert run_alerts(mail_ctx, advance(mail_ctx, minutes=5), sender=outbox).status == "empty"
    third = add(mail_ctx, "Staff Writer", 80, hours=0)
    assert (
        run_alerts(mail_ctx, advance(mail_ctx, minutes=5), sender=outbox, app_url="http://x").status == "sent"
    )
    assert outbox.subjects[1:] == ["EmploymentMaxxing: Strong match: Staff Writer at Acme"]
    assert f"http://x/jobs/{third}" in outbox.text() and outbox.text().count("/jobs/") == 1
    assert state(mail_ctx)["job_ids"] == [best, edge, third]


def test_AT_ALERT_02_at_most_so_many_a_day(mail_ctx: AppContext) -> None:
    """AT-ALERT-02: `alerts_per_day` emails per local day; the jobs that miss out go with the next."""
    apply_to_context(mail_ctx, save_settings(mail_ctx.paths, {"alerts_per_day": 2}))
    outbox = Outbox()
    for number in range(2):
        add(mail_ctx, f"Writer {number}", hours=0)
        assert run_alerts(mail_ctx, advance(mail_ctx, hours=1), sender=outbox).status == "sent"
    add(mail_ctx, "Writer kept", hours=0)
    held = run_alerts(mail_ctx, advance(mail_ctx, hours=1), sender=outbox)
    assert (held.status, held.detail, len(outbox.sent)) == ("limit", "2 sent today already", 2)
    # 18:00 UTC now. 02:00 UTC is the next day there, but still the same one in New York.
    assert run_alerts(mail_ctx, advance(mail_ctx, hours=8), sender=outbox).status == "limit"
    assert run_alerts(mail_ctx, advance(mail_ctx, hours=4), sender=outbox).status == "sent"
    assert outbox.subjects[-1] == "EmploymentMaxxing: Strong match: Writer kept at Acme"
    add(mail_ctx, "Writer next day", hours=0)
    assert run_alerts(mail_ctx, advance(mail_ctx, hours=1), sender=outbox).status == "sent"
    assert state(mail_ctx)["sent_today"] == 2


def test_a_long_list_is_split(mail_ctx: AppContext) -> None:
    for number in range(MAX_JOBS + 1):
        add(mail_ctx, f"Writer {number}", 99 - number % 20)
    outbox = Outbox()
    run_alerts(mail_ctx, NOW, sender=outbox)
    run_alerts(mail_ctx, NOW, sender=outbox)
    assert [outbox.text(n).count("/jobs/") for n in (0, 1)] == [MAX_JOBS, 1]


def test_the_list_of_sent_jobs_stays_short(mail_ctx: AppContext) -> None:
    from employmentmaxxing.notify.alerts import _save_state

    _save_state(mail_ctx, job_ids=list(range(5000, 5000 + REMEMBERED)))
    new = add(mail_ctx)
    run_alerts(mail_ctx, NOW, sender=Outbox())
    kept = state(mail_ctx)["job_ids"]
    assert len(kept) == REMEMBERED and kept[-1] == new and kept[0] == 5001


@pytest.mark.parametrize(
    ("title", "subject"),
    [
        (
            "Writer\r\nBcc: all@example.com",
            "EmploymentMaxxing: Strong match: Writer Bcc: all@example.com at Acme",
        ),
        ("Writer " + "x" * 400, "EmploymentMaxxing: Strong match: Writer " + "x" * 160),
    ],
)
def test_a_listings_title_cannot_break_the_subject(mail_ctx: AppContext, title: str, subject: str) -> None:
    add(mail_ctx, title)
    outbox = Outbox()
    assert run_alerts(mail_ctx, NOW, sender=outbox).status == "sent"
    assert outbox.subjects == [subject] and outbox.sent[0]["Bcc"] is None


class Runner:
    """Stands in for the RefreshManager."""

    running = False

    def start(self) -> bool:
        return False

    def is_running(self) -> bool:
        return self.running

    def failed_at(self) -> datetime | None:
        return None


@pytest.fixture
def ticker(
    mail_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Callable[[], str | None], Runner, Outbox]]:
    outbox, runner = Outbox(), Runner()
    monkeypatch.setattr("employmentmaxxing.notify.alerts.send_mail", outbox)
    scheduler = Scheduler(mail_ctx, runner, alerts=scheduled_alerts(mail_ctx, "http://127.0.0.1:9000"))
    yield (lambda: scheduler.tick().alert), runner, outbox


def test_once_after_each_finished_refresh(mail_ctx: AppContext, ticker: Any) -> None:
    tick, runner, outbox = ticker
    add(mail_ctx, "First Writer")
    assert tick() is None  # nothing has been refreshed yet
    refreshed(mail_ctx)
    runner.running = True
    assert tick() is None  # another refresh is running: scores come at its end
    runner.running = False
    assert tick() == "sent" and "http://127.0.0.1:9000/jobs/" in outbox.text()
    add(mail_ctx, "Second Writer", hours=0)
    advance(mail_ctx, minutes=1)
    assert tick() is None and len(outbox.sent) == 1  # waits for the next refresh
    refreshed(mail_ctx)
    assert [tick(), tick()] == ["sent", None] and len(outbox.sent) == 2


def test_the_running_app_sends_them(mail_ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    outbox = Outbox()
    monkeypatch.setattr("employmentmaxxing.notify.alerts.send_mail", outbox)
    new = add(mail_ctx)
    refreshed(mail_ctx)
    app = create_app(mail_ctx, port=9100, scheduler=True)
    with TestClient(app, base_url="http://127.0.0.1:9100"):
        assert app.state.scheduler.tick().alert == "sent"
    assert f"http://127.0.0.1:9100/jobs/{new}" in outbox.text()


def test_a_mail_server_that_refuses_is_asked_once_per_refresh(mail_ctx: AppContext, ticker: Any) -> None:
    """Asking every minute could lock the user's email account."""
    tick, _runner, outbox = ticker
    add(mail_ctx)
    refreshed(mail_ctx)
    outbox.error = "the mail server refused the username or app password"
    assert [tick(), tick(), outbox.calls] == ["failed", None, 1]
    assert state(mail_ctx)["detail"] == outbox.error and "job_ids" not in state(mail_ctx)
    outbox.error = None
    advance(mail_ctx, hours=6)
    refreshed(mail_ctx)
    assert tick() == "sent" and state(mail_ctx)["sent_today"] == 1  # the failed one doesn't count


def test_an_unexpected_error_is_not_repeated_every_minute(
    mail_ctx: AppContext, ticker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tick, _runner, _outbox = ticker

    def broken(*_args: Any) -> None:
        raise ValueError("unexpected")

    monkeypatch.setattr("employmentmaxxing.notify.alerts.send_mail", broken)
    add(mail_ctx)
    refreshed(mail_ctx)
    with pytest.raises(ValueError, match="unexpected"):
        tick()
    assert tick() is None


def test_nothing_to_send_is_not_a_problem_with_the_settings(ctx: AppContext) -> None:
    assert run_alerts(ctx, ctx.clock.now(), sender=Outbox()).status == "empty"


def test_off_unless_turned_on(ctx: AppContext, mail_ctx: AppContext, ticker: Any) -> None:
    assert not ctx.settings.alerts_enabled and ctx.settings.alerts_per_day == 3
    tick, _runner, outbox = ticker
    apply_to_context(mail_ctx, save_settings(mail_ctx.paths, {"alerts_enabled": False}))
    add(mail_ctx)
    refreshed(mail_ctx)
    assert tick() is None and state(mail_ctx) == {}
    apply_to_context(mail_ctx, save_settings(mail_ctx.paths, {"alerts_enabled": True}))
    assert tick() == "sent" and len(outbox.sent) == 1  # today's matches, as soon as it's turned on


@pytest.mark.parametrize(
    "bad", [{"alerts_enabled": "yes"}, {"alerts_per_day": 0}, {"alerts_per_day": 25}, {"alerts_per_day": "3"}]
)
def test_settings_are_checked(bad: dict[str, Any]) -> None:
    with pytest.raises(ConfigError, match=next(iter(bad))):
        parse_settings(bad)
    assert parse_settings({"alerts_enabled": True, "alerts_per_day": 24}).alerts_per_day == 24


def test_the_pages(mail_ctx: AppContext) -> None:
    """Settings turns it on; Saved searches says what it does and how the last check went."""
    with TestClient(create_app(mail_ctx), base_url=ORIGIN) as web:

        def box() -> str:
            page = web.get("/saved").text
            return " ".join(page[page.index('id="alerts-heading"') :].split("</section>")[0].split())

        def save(**fields: str) -> str:
            return web.post("/settings/preferences", data={"timezone": "UTC", **fields}, headers=HTMX).text

        assert "at most 3 a day" in box() and "score 75 or more" in box() and "Last check" not in box()
        add(mail_ctx)
        run_alerts(mail_ctx, NOW, sender=Outbox())
        assert "Last check: sent 1 job (<time" in box()
        run_alerts(mail_ctx, NOW, sender=Outbox())
        assert "no new strong matches, so nothing was sent" in box()
        add(mail_ctx, "Another Writer")
        run_alerts(mail_ctx, NOW, sender=Outbox("the <server> is down"))
        assert "couldn&#39;t be sent (<time" in box() and "): the &lt;server&gt; is down." in box()
        assert "Saved." in save(alerts_enabled="on", alerts_per_day="1") and "at most 1 a day" in box()
        run_alerts(mail_ctx, NOW, sender=Outbox())
        assert "today&#39;s alerts are used up" in box()
        page = web.get("/settings").text
        assert 'name="alerts_enabled" value="on" checked' in page
        assert 'name="alerts_per_day" type="number" min="1" max="24" value="1"' in page
        assert "Nothing was saved" in save(alerts_per_day="0")
        assert (
            "Saved." in save(alerts_enabled="on", smtp_host="")
            and "email isn't set up yet: missing Mail server." in box()
        )
        assert run_alerts(mail_ctx, NOW, sender=Outbox()).status == "not_configured"
        assert "Last check: not set up" in box()
        assert "Saved." in save() and "Alerts are off." in box()
        assert 'name="alerts_enabled" value="on">' in web.get("/settings").text


def test_P167_missing_mail_settings_have_the_names_settings_uses(mail_ctx: AppContext) -> None:
    """They were "smtp_host" and "SMTP_PASSWORD in .env", which nothing on the Settings page is called."""
    empty = {"smtp_host": "", "smtp_from": "", "digest_enabled": True}
    apply_to_context(mail_ctx, save_settings(mail_ctx.paths, empty))
    with TestClient(create_app(mail_ctx), base_url=ORIGIN) as web:
        assert web.get("/saved").text.count("missing Mail server, From address, Send to.") == 2
        updates = {"smtp_host": "smtp.example.com", "smtp_username": "me@example.com"}
        apply_to_context(mail_ctx, save_settings(mail_ctx.paths, updates | {"digest_to": "me@example.com"}))
        assert web.get("/saved").text.count("missing App password.") == 2
        settings = web.get("/settings").text
    for label in MAIL_LABELS.values():
        assert f">{label}</label>" in settings


def test_refresh_alert_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`refresh --alert` for a scheduled task, whether or not the app sends alerts itself."""
    data = tmp_path / "cli-data"
    data.mkdir()
    (data / "config.toml").write_text(CONFIG.replace("alerts_enabled = true\n", ""), encoding="utf-8")
    ctx = open_context(data, clock=SystemClock())
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "Writers", "q=title:writer", ctx.clock.now(), notify=True)
    add(ctx)
    ctx.close()

    async def nothing(ctx: AppContext, *_args: Any) -> RefreshReport:
        return RefreshReport(started_at=ctx.clock.now())

    monkeypatch.setattr(cli_ingest, "run_refresh", nothing)
    outbox = Outbox()
    monkeypatch.setattr("employmentmaxxing.notify.alerts.send_mail", outbox)

    def refresh(*args: str) -> tuple[int, str]:
        result = CliRunner().invoke(cli.app, ["refresh", *args, "--data-dir", str(data)])
        return result.exit_code, result.output

    code, output = refresh()
    assert code == 0 and "lert" not in output and outbox.calls == 0
    outbox.error = "no answer"
    code, output = refresh("--alert")
    assert code == 1 and "Alert not sent: no answer." in output
    outbox.error = None
    code, output = refresh("--alert")
    assert code == 0 and "Nothing to refresh" in output and "Alert sent: 1 job." in output
    code, output = refresh("--alert")
    assert code == 0 and "No alert: no new strong matches." in output
