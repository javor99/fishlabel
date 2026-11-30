class DomainError(Exception):
    """Base class for errors the API maps to HTTP responses."""


class NotFound(DomainError):
    pass


class InvalidInput(DomainError):
    pass


class TrackerUnavailable(DomainError):
    """No assisted tracker configured / reachable (HTTP 503)."""


class NothingFound(DomainError):
    """The tracker found no object at the clicked point (HTTP 422)."""


class UpstreamError(DomainError):
    """The tracker backend failed (HTTP 502)."""


class AuthRequired(DomainError):
    """Not logged in / wrong credentials (HTTP 401)."""


class Forbidden(DomainError):
    """Logged in, but not allowed to do this (HTTP 403)."""


class TooManyAttempts(DomainError):
    """Too many failed logins; try again later (HTTP 429)."""

    def __init__(self, message: str, retry_after: int = 60):
        super().__init__(message)
        self.retry_after = retry_after


class Locked(DomainError):
    """Someone else is editing this video, or your edit lock expired (HTTP 423)."""

    def __init__(self, message: str, holder: str | None = None):
        super().__init__(message)
        self.holder = holder


class TooLarge(DomainError):
    """Upload exceeds the configured size limit (HTTP 413)."""
