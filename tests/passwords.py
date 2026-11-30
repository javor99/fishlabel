"""Throwaway passwords for the tests, generated fresh on every run, so no password literals live in the repo."""
import secrets


def _pw() -> str:
    return secrets.token_urlsafe(9)


IVOR, A1, A2, A3, NEW3, FRESH, OTHER, FIRST, CLI, SECOND = (_pw() for _ in range(10))
