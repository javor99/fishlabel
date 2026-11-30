class DomainError(Exception):
    """Base class for errors the API maps to HTTP responses."""


class NotFound(DomainError):
    pass


class InvalidInput(DomainError):
    pass
