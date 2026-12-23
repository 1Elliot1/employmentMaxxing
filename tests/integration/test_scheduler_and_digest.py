"""The scheduler (FR-208) and the daily email digest (FR-802): AT-SCHED-01 and AT-DIGEST-01."""

from __future__ import annotations

import logging
import smtplib
import time as real_time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing import cli
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, Job, Setting
from employmentmaxxing.notify.digest import (
    STATE_KEY,
    build_digest,
    digest_state,
    due_today,
    render_html,
    render_text,
    run_digest,
    scheduled_digest,
    subject_for,
)
from employmentmaxxing.notify.mailer import MailError, build_message, missing_mail_settings, send_mail
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.scheduler import Scheduler, last_full_refresh, next_refresh_at, record_full_refresh
from employmentmaxxing.web.app import create_app
from emx_testing import Router, insert_job, run_refresh

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
PASSWORD = "Canary-S3cret-pw-4417"
CONFIG = """\
timezone = "UTC"
digest_enabled = true
digest_time = "08:00"
digest_min_score = 55
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
smtp_username = "me@example.com"
smtp_from = "me@example.com"
digest_to = "me@example.com"
"""


class FakeRunner:
    """Stands in for the RefreshManager."""

    def __init__(self) -> None:
        self.running = False
        self.starts = 0
        self.failed: datetime | None = None

    def start(self) -> bool:
        if self.running:
            return False
        self.running = True
        self.starts += 1
        return True

    def is_running(self) -> bool:
        return self.running

    def failed_at(self) -> datetime | None:
        return self.failed


def _finish(ctx: AppContext, runner: FakeRunner) -> None:
    runner.running = False
    with ctx.session_factory() as session, session.begin():
        record_full_refresh(session, ctx.clock.now())


def test_AT_SCHED_01_fires_on_interval_skips_when_busy_and_survives_restart(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-SCHED-01: due at once when never refreshed; skipped while a refresh runs; next run is
    `refresh_interval_hours` after the last finished one, also for a freshly started scheduler."""
    runner = FakeRunner()
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # Setup is done (P-171)
    scheduler = Scheduler(ctx, runner)
    assert scheduler.interval == timedelta(hours=6)
    first = scheduler.tick()
    assert (first.refresh, runner.starts) == ("started", 1)
    assert scheduler.tick().refresh == "busy" and runner.starts == 1
    frozen_clock.advance(timedelta(minutes=20))
    _finish(ctx, runner)
    finished = frozen_clock.now()
    frozen_clock.advance(timedelta(hours=5, minutes=59))
    waiting = scheduler.tick()
    assert waiting.refresh == "not_due" and waiting.next_refresh_at == finished + timedelta(hours=6)
    frozen_clock.advance(timedelta(minutes=1))
    assert scheduler.tick().refresh == "started" and runner.starts == 2
    _finish(ctx, runner)
    restarted = Scheduler(ctx, FakeRunner())  # the app restarted: state comes from the database
    frozen_clock.advance(timedelta(hours=3))
    after = restarted.tick()
    assert after.refresh == "not_due" and after.next_refresh_at == frozen_clock.now() + timedelta(hours=3)
    runner.running = True
    frozen_clock.advance(timedelta(hours=4))
    assert Scheduler(ctx, runner).tick().refresh == "busy"  # due, but one is already running


def test_full_refresh_records_its_finish(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """Only a full refresh (every enabled source) moves the schedule; a single source doesn't."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    run_refresh(ctx, Router(), sources=["greenhouse"])
    with ctx.session_factory() as session:
        assert last_full_refresh(session) is None
        assert next_refresh_at(session, timedelta(hours=6), NOW) == NOW
    frozen_clock.advance(timedelta(minutes=5))
    run_refresh(ctx, Router())
    with ctx.session_factory() as session:
        assert last_full_refresh(session) == NOW + timedelta(minutes=5)


def test_scheduler_thread_starts_with_serve_and_survives_errors(ctx: AppContext) -> None:
    """`serve` (scheduler=True) starts the loop; a failing tick is logged and the loop goes on."""
    with TestClient(create_app(ctx, scheduler=True), base_url="http://127.0.0.1:8765") as client:
        background = client.app.state.scheduler  # type: ignore[attr-defined]
        assert isinstance(background, Scheduler) and background._thread is not None
        assert client.get("/api/health").status_code == 200
    assert background._thread is None

    class Exploding(FakeRunner):
        def start(self) -> bool:
            raise RuntimeError("boom")

    runner = Exploding()
    looping = Scheduler(ctx, runner, tick_seconds=0.01)
    looping.start()
    looping.start()  # a second start is ignored
    real_time.sleep(0.1)
    thread = looping._thread
    assert thread is not None and thread.is_alive()
    looping.stop()


# ---------------------------------------------------------------- digest


@pytest.fixture
def mail_ctx(tmp_path: Path) -> Iterator[AppContext]:
    data = tmp_path / "mail-data"
    data.mkdir()
    (data / "config.toml").write_text(CONFIG, encoding="utf-8")
    (data / ".env").write_text(f"SMTP_PASSWORD={PASSWORD}\n", encoding="utf-8")
    context = open_context(data, clock=FrozenClock(NOW))
    yield context
    context.close()


class FakeSMTP:
    """Records what smtplib would have done."""

    sent: list[EmailMessage] = []  # noqa: RUF012 - shared record across instances
    actions: list[str] = []  # noqa: RUF012
    fail_login: bool = False

    def __init__(self, host: str, port: int, timeout: float, **kwargs: Any) -> None:
        FakeSMTP.actions.append(f"connect {host}:{port}" + (" ssl" if "context" in kwargs else ""))

    def starttls(self, context: Any) -> None:
        FakeSMTP.actions.append("starttls")

    def login(self, user: str, password: str) -> None:
        FakeSMTP.actions.append(f"login {user} {'(right password)' if password == PASSWORD else '(wrong)'}")
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, f"5.7.8 bad credentials {user} {password}".encode())

    def send_message(self, message: EmailMessage) -> None:
        FakeSMTP.sent.append(message)

    def quit(self) -> None:
        FakeSMTP.actions.append("quit")


@pytest.fixture(autouse=True)
def _reset_fake_smtp() -> None:
    FakeSMTP.sent, FakeSMTP.actions, FakeSMTP.fail_login = [], [], False


def _sender(settings: Any, secrets: Any, message: EmailMessage) -> None:
    send_mail(settings, secrets, message, smtp=FakeSMTP, smtp_ssl=FakeSMTP)


def _seed(ctx: AppContext) -> dict[str, int]:
    now = ctx.clock.now()
    ids: dict[str, int] = {}
    with ctx.session_factory() as session:
        for key, title, score, first_seen in [
            ("new_high", "Brand <b>Writer</b>", 82, now - timedelta(hours=3)),
            ("new_low", "Junior Writer", 40, now - timedelta(hours=2)),
            ("old_high", "Senior Writer", 90, now - timedelta(days=3)),
            ("other", "Data Engineer", 95, now - timedelta(hours=1)),
        ]:
            job = insert_job(session, source="remotive", posted=first_seen, now=now, title=title)
            job.score = score
            ids[key] = int(job.id)
        session.commit()
        create_saved(
            session, "Writers", "q=title:writer&posted_within=30d", now - timedelta(days=5), notify=True
        )
        create_saved(session, "Engineers", "q=title:engineer", now - timedelta(days=5), notify=False)
        today = now.date()
        for title, due, status in [
            ("Due today", today, "applied"),
            ("Overdue", today - timedelta(days=2), "screening"),
            ("Later", today + timedelta(days=1), "applied"),
            ("Closed", today - timedelta(days=1), "rejected"),
        ]:
            session.add(
                Application(
                    status=status,
                    snapshot={"title": title, "company": "Acme"},
                    next_action="Follow up",
                    next_action_due=due,
                    notes="",
                    tags=[],
                    created_at=now,
                    updated_at=now,
                )
            )
        session.commit()
    return ids


def test_AT_DIGEST_01_contents_sending_and_secrecy(
    mail_ctx: AppContext, caplog: pytest.LogCaptureFixture
) -> None:
    """AT-DIGEST-01: the digest holds new jobs at or above the minimum score from notify-enabled
    searches, plus due follow-ups; SMTP is mocked; the password never shows up in logs or the DB."""
    caplog.set_level(logging.DEBUG)
    ids = _seed(mail_ctx)
    with mail_ctx.session_factory() as session:
        digest = build_digest(session, mail_ctx.settings, now=NOW, tz=UTC, profiles=None)
    assert [s.name for s in digest.sections] == ["Writers"]
    assert [j.id for j in digest.sections[0].jobs] == [ids["new_high"]]
    assert [(f.title, f.overdue) for f in digest.follow_ups] == [("Overdue", True), ("Due today", False)]
    assert subject_for(digest) == "EmploymentMaxxing: 1 new job, 2 follow-ups due"
    text = render_text(digest, "http://127.0.0.1:8765")
    assert f"http://127.0.0.1:8765/jobs/{ids['new_high']}" in text and "score 82, Strong" in text
    html = render_html(digest, "http://127.0.0.1:8765")
    assert "&lt;b&gt;Writer&lt;/b&gt;" in html and "<b>Writer</b>" not in html

    outcome = run_digest(mail_ctx, NOW, sender=_sender)
    assert outcome.status == "sent"
    assert FakeSMTP.actions == [
        "connect smtp.example.com:587",
        "starttls",
        "login me@example.com (right password)",
        "quit",
    ]
    message = FakeSMTP.sent[0]
    assert (
        message["To"] == "me@example.com"
        and message["Subject"] == "EmploymentMaxxing: 1 new job, 2 follow-ups due"
    )
    assert PASSWORD not in message.as_string()
    with mail_ctx.session_factory() as session:
        state = digest_state(session)
        assert (
            state["status"] == "sent"
            and state["sent_at"] == NOW.isoformat()
            and state["date"] == "2026-12-09"
        )
        stored = " ".join(str(row.value) for row in session.scalars(select(Setting)))
        assert PASSWORD not in stored

    # Next day: nothing new and the follow-ups handled -> nothing is sent.
    with mail_ctx.session_factory() as session, session.begin():
        for app in session.scalars(select(Application)):
            app.next_action_due = None
    clock = mail_ctx.clock
    assert isinstance(clock, FrozenClock)
    clock.advance(timedelta(days=1))
    FakeSMTP.sent.clear()
    quiet = run_digest(mail_ctx, clock.now(), sender=_sender)
    assert quiet.status == "empty" and FakeSMTP.sent == []

    # A refused login: reported plainly, the password nowhere.
    with mail_ctx.session_factory() as session, session.begin():
        job = session.get(Job, ids["new_high"])
        assert job is not None
        job.first_seen_at = clock.now() - timedelta(minutes=5)
    FakeSMTP.fail_login = True
    failed = run_digest(mail_ctx, clock.now(), sender=_sender)
    assert (
        failed.status == "failed" and failed.detail == "the mail server refused the username or app password"
    )
    logs = caplog.text + "".join(p.read_text(encoding="utf-8") for p in mail_ctx.paths.logs_dir.glob("*"))
    assert PASSWORD not in logs and PASSWORD not in failed.detail
    with mail_ctx.session_factory() as session:
        assert PASSWORD not in str(session.get(Setting, STATE_KEY).value)  # type: ignore[union-attr]


def test_digest_schedule_and_settings(
    mail_ctx: AppContext, ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sent once a day after digest_time; off when disabled; explains what's missing."""
    _seed(mail_ctx)
    clock = mail_ctx.clock
    assert isinstance(clock, FrozenClock)
    clock.set(datetime(2026, 12, 9, 7, 59, tzinfo=UTC))
    with mail_ctx.session_factory() as session:
        assert not due_today(session, mail_ctx.settings, clock.now(), UTC)
    clock.set(datetime(2026, 12, 9, 8, 0, tzinfo=UTC))
    with mail_ctx.session_factory() as session:
        assert due_today(session, mail_ctx.settings, clock.now(), UTC)
    hook = scheduled_digest(mail_ctx, "http://127.0.0.1:9000")
    runner = FakeRunner()
    runner.running = True
    monkeypatch.setattr("employmentmaxxing.notify.digest.send_mail", _sender)
    mail_ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # Setup is done (P-171)
    result = Scheduler(mail_ctx, runner, digest=hook).tick()
    sent_again = hook(clock.now())
    assert result.refresh == "busy" and result.digest == "sent" and len(FakeSMTP.sent) == 1
    assert sent_again is None  # once a day
    with ctx.session_factory() as session:
        assert not due_today(session, ctx.settings, NOW, UTC)  # digest_enabled is off by default
    assert missing_mail_settings(ctx.settings, {}) == ["smtp_host", "smtp_from", "digest_to"]
    not_set = run_digest(ctx, NOW, send=True, sender=_sender)
    assert not_set.status in ("empty", "not_configured")
    with pytest.raises(MailError, match="isn't set up"):
        send_mail(
            ctx.settings, {}, build_message(ctx.settings, "s", "t", None), smtp=FakeSMTP, smtp_ssl=FakeSMTP
        )


def test_ssl_and_network_errors(mail_ctx: AppContext) -> None:
    from dataclasses import replace

    settings = replace(mail_ctx.settings, smtp_security="ssl", smtp_port=465)
    send_mail(
        settings,
        mail_ctx.secrets,
        build_message(settings, "s", "t", "<p>h</p>"),
        smtp=FakeSMTP,
        smtp_ssl=FakeSMTP,
    )
    assert FakeSMTP.actions[0] == "connect smtp.example.com:465 ssl" and "starttls" not in FakeSMTP.actions

    def unreachable(*args: Any, **kwargs: Any) -> Any:
        raise OSError(f"connection refused while sending {PASSWORD}")

    with pytest.raises(MailError) as raised:
        send_mail(
            mail_ctx.settings, mail_ctx.secrets, build_message(settings, "s", "t", None), smtp=unreachable
        )
    assert "couldn't send the email" in str(raised.value) and PASSWORD not in str(raised.value)
    assert raised.value.__cause__ is not None and PASSWORD not in str(raised.value.__cause__)


def test_digest_command(mail_ctx: AppContext) -> None:
    """`employmentmaxxing digest` previews; `--send` reports what happened."""
    _seed(mail_ctx)
    data_dir = str(mail_ctx.paths.data_dir)
    runner = CliRunner()
    preview = runner.invoke(cli.app, ["digest", "--data-dir", data_dir])
    assert preview.exit_code == 0, preview.output
    assert "follow-ups due" in preview.output or "Nothing new" in preview.output
    empty_dir = Path(data_dir).parent / "empty-digest"
    quiet = runner.invoke(cli.app, ["digest", "--send", "--data-dir", str(empty_dir)])
    assert quiet.exit_code == 0 and "Nothing new" in quiet.output


def test_digest_dates_are_local(mail_ctx: AppContext) -> None:
    with mail_ctx.session_factory() as session:
        digest = build_digest(session, mail_ctx.settings, now=NOW, tz=UTC, profiles=None, since=NOW)
    assert digest.empty and digest.since == NOW and digest.job_count == 0
    assert date(2026, 12, 9) == NOW.date()
