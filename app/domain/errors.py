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
