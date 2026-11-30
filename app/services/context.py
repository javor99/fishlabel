"""Who is acting right now. A ContextVar set once per request (see api/deps.py); services read it for attribution."""
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Optional

from ..domain.models import Actor

_current: ContextVar[Optional[Actor]] = ContextVar("fishlabel_actor", default=None)


def set_actor(actor: Optional[Actor]) -> Token:
    return _current.set(actor)


def current_actor() -> Optional[Actor]:
    return _current.get()


def actor_name() -> Optional[str]:
    a = _current.get()
    return a.name if a else None
