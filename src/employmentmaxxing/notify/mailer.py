"""Sending one email through the user's own SMTP server (FR-802).

The password comes from `.env` (SMTP_PASSWORD) and is only handed to `smtplib.login`. Error
messages are passed through the log redactor, so a server that echoes credentials back can't
leak them into the log or the UI (AT-DIGEST-01, AT-SEC-05).
"""

from __future__ import annotations

import smtplib
import ssl
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from typing import Any

from employmentmaxxing import APP_NAME
from employmentmaxxing.config import Settings
from employmentmaxxing.errors import EmploymentMaxxingError
from employmentmaxxing.logging import redactor

PASSWORD_KEY = "SMTP_PASSWORD"  # noqa: S105 - the name of the .env entry, not a password
TIMEOUT_SECONDS = 30
# What `missing_mail_settings` names, as the Settings page labels it.
MAIL_LABELS = {
    "smtp_host": "Mail server",
    "smtp_from": "From address",
    "digest_to": "Send to",
    f"{PASSWORD_KEY} in .env": "App password",
}

SmtpFactory = Callable[..., Any]


class MailError(EmploymentMaxxingError):
    """The email couldn't be sent (settings missing, server refused, network down)."""


def missing_mail_settings(settings: Settings, secrets: Mapping[str, str]) -> list[str]:
    """What still has to be filled in before email can be sent (plain-language names)."""
    missing = []
    if not settings.smtp_host:
        missing.append("smtp_host")
    if not (settings.smtp_from or settings.smtp_username):
        missing.append("smtp_from")
    if not (settings.digest_to or settings.smtp_from):
        missing.append("digest_to")
    if settings.smtp_username and not secrets.get(PASSWORD_KEY):
        missing.append(f"{PASSWORD_KEY} in .env")
    return missing


def build_message(settings: Settings, subject: str, text: str, html: str | None) -> EmailMessage:
    """A plain-text email with an HTML alternative."""
    sender = settings.smtp_from or settings.smtp_username or ""
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"{APP_NAME} <{sender}>"
    message["To"] = settings.digest_to or sender
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    return message


def send_mail(
    settings: Settings,
    secrets: Mapping[str, str],
    message: EmailMessage,
    *,
    smtp: SmtpFactory = smtplib.SMTP,
    smtp_ssl: SmtpFactory = smtplib.SMTP_SSL,
) -> None:
    """Send `message`. Raises MailError with a redacted, plain-language reason."""
    missing = missing_mail_settings(settings, secrets)
    if missing:
        raise MailError("email isn't set up yet: missing " + ", ".join(missing))
    context = ssl.create_default_context()
    host, port = settings.smtp_host or "", settings.smtp_port
    try:
        if settings.smtp_security == "ssl":
            client = smtp_ssl(host, port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            client = smtp(host, port, timeout=TIMEOUT_SECONDS)
        try:
            if settings.smtp_security == "starttls":
                client.starttls(context=context)
            if settings.smtp_username:
                client.login(settings.smtp_username, secrets[PASSWORD_KEY])
            client.send_message(message)
        finally:
            client.quit()
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError("the mail server refused the username or app password") from _clean(exc)
    except (smtplib.SMTPException, OSError) as exc:
        reason = redactor().redact(f"{type(exc).__name__}: {exc}")[:300]
        raise MailError(f"couldn't send the email ({reason})") from _clean(exc)


def _clean(exc: BaseException) -> MailError:
    """A stand-in cause carrying only the redacted text, so tracebacks can't show a password."""
    return MailError(redactor().redact(f"{type(exc).__name__}: {exc}")[:300])
