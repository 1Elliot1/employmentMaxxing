"""Domain errors. Code raises these, never a bare `Exception`."""

from __future__ import annotations


class EmploymentMaxxingError(Exception):
    """Base class for every error EmploymentMaxxing raises on purpose."""


class ConfigError(EmploymentMaxxingError):
    """A settings file, profile file or environment variable is invalid."""


class MigrationError(EmploymentMaxxingError):
    """The database schema is missing, ahead of this version, or failed to upgrade."""


class DatabaseDamaged(MigrationError):
    """The database file is damaged. It was left as it is."""


class BackupError(EmploymentMaxxingError):
    """A backup can't be read or put in place. The current data wasn't changed."""


class SourceError(EmploymentMaxxingError):
    """A job source failed (bad response, parse failure, unexpected shape)."""


class RateLimited(SourceError):
    """A job source asked us to slow down for longer than we are willing to wait."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class BotCheck(RateLimited):
    """A job source only lets web browsers in. We stop at its first refusal and never try to get
    round the check; the source is asked again a day later (D-121)."""

    REST_SECONDS = 24 * 60 * 60.0

    def __init__(self, message: str) -> None:
        super().__init__(message, self.REST_SECONDS)


class BudgetExhausted(SourceError):
    """The configured call budget for a source is spent for the current period."""


class NotFound(EmploymentMaxxingError):
    """A requested record or remote board does not exist."""


class InvalidInput(EmploymentMaxxingError):
    """A value the user typed (or imported) can't be used. `field` names the form field."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class BlockedURL(EmploymentMaxxingError):
    """A user-supplied URL (or a redirect target) is not safe to fetch (NFR-SEC-5)."""


class LookupFailed(BlockedURL):
    """The URL's host name has no address. Not a safety block: the site may just not exist (P-021)."""
