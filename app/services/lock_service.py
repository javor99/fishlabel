from __future__ import annotations

import secrets
import time

from ..domain.errors import Locked
from ..domain.models import Actor, VideoLock
from ..domain.ports import LockRepository


class LockService:
    """One editor per video at a time, so two people can never overwrite each other's work.

    The lock belongs to a login *session* (not just an account), so even two people sharing one account are kept apart.
    It lives while the editor keeps sending heartbeats; if they close the tab or lose the connection it expires after
    `ttl` seconds and someone else may take over. Writes must present the lock's token."""

    def __init__(self, locks: LockRepository, ttl: float = 45.0, clock=time.time):
        self.locks, self.ttl, self.clock = locks, ttl, clock

    def _alive(self, lock: VideoLock | None) -> bool:
        return lock is not None and self.clock() - lock.heartbeat <= self.ttl

    def acquire(self, video_id: str, actor: Actor) -> VideoLock:
        cur = self.locks.get(video_id)
        if self._alive(cur) and cur.session_id != actor.session_id:
            raise Locked(f"{cur.user_name} is editing this video right now", cur.user_name)
        now = self.clock()
        lock = VideoLock(video_id, actor.session_id, actor.user_id, actor.name, secrets.token_urlsafe(16), now, now)
        if self._alive(cur) and cur.session_id == actor.session_id:      # same session re-opening: keep its token
            lock = cur; lock.heartbeat = now
        self.locks.save(lock)
        return lock

    def heartbeat(self, video_id: str, token: str | None) -> VideoLock:
        lock = self.locks.get(video_id)
        if not self._alive(lock) or not token or not secrets.compare_digest(lock.token, token):
            raise Locked("Your editing session for this video ended", lock.user_name if self._alive(lock) else None)
        lock.heartbeat = self.clock()
        self.locks.save(lock)
        return lock

    def release(self, video_id: str, token: str | None) -> None:
        lock = self.locks.get(video_id)
        if lock and token and secrets.compare_digest(lock.token, token):
            self.locks.delete(video_id)

    def force(self, video_id: str) -> None:
        """Admin: break someone's lock (their next save is refused and their editor drops to read-only)."""
        self.locks.delete(video_id)

    def require(self, video_id: str, token: str | None) -> None:
        """Raise Locked unless `token` is the current, live lock for this video."""
        lock = self.locks.get(video_id)
        if not self._alive(lock) or not token or not secrets.compare_digest(lock.token, token):
            holder = lock.user_name if self._alive(lock) else None
            raise Locked(f"{holder} is editing this video" if holder else "Open the video again to edit it (no active editing session)", holder)

    def holder(self, video_id: str) -> VideoLock | None:
        lock = self.locks.get(video_id)
        return lock if self._alive(lock) else None

    def active(self) -> dict[str, VideoLock]:
        out = {}
        for l in self.locks.list():
            if self._alive(l):
                out[l.video_id] = l
        return out

    def held_by_others(self, session_id: str) -> list[VideoLock]:
        return [l for l in self.active().values() if l.session_id != session_id]
