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

    def __init__(self, locks: LockRepository, ttl: float = 45.0, clock=time.time, session_active=None):
        self.locks, self.ttl, self.clock = locks, ttl, clock
        self.session_active = session_active        # callable(session_id) -> bool; a lock cannot outlive its login session

    def _alive(self, lock: VideoLock | None) -> bool:
        if lock is None or self.clock() - lock.heartbeat > self.ttl:
            return False
        # logged out / session expired / password changed / account disabled: the lock is gone with the session
        return self.session_active is None or self.session_active(lock.session_id.split(":")[0])

    def acquire(self, video_id: str, actor: Actor, tab: str = "") -> VideoLock:
        """Take the editing lock. `tab` tells two browser tabs of the same login apart."""
        owner = f"{actor.session_id}:{tab}"
        cur = self.locks.get(video_id)
        if self._alive(cur) and cur.session_id != owner:
            raise Locked(f"{cur.user_name} is editing this video right now", cur.user_name)
        now = self.clock()
        if cur is not None and cur.session_id == owner:              # re-opening in the same tab: keep the token
            cur.heartbeat = now
            self.locks.save(cur)
            return cur
        lock = VideoLock(video_id, owner, actor.user_id, actor.name, secrets.token_urlsafe(16), now, now)
        self.locks.save(lock)
        return lock

    def _mine(self, video_id: str, token: str | None) -> VideoLock | None:
        """The lock row if `token` is still its token. Validity is "nobody took it over", not "heartbeat is fresh": the TTL
        only decides when *others* may take over, so a tab that slept (browsers throttle hidden tabs) simply carries on."""
        lock = self.locks.get(video_id)
        if lock and token and secrets.compare_digest(lock.token, token):
            return lock
        return None

    def heartbeat(self, video_id: str, token: str | None) -> VideoLock:
        lock = self._mine(video_id, token)
        if lock is None:
            raise self._lost(video_id)
        lock.heartbeat = self.clock()
        self.locks.save(lock)
        return lock

    def release(self, video_id: str, token: str | None) -> None:
        if self._mine(video_id, token):
            self.locks.delete(video_id)

    def require(self, video_id: str, token: str | None) -> None:
        """Raise Locked unless `token` is the current lock for this video. A successful save counts as a heartbeat."""
        self.heartbeat(video_id, token)

    def _lost(self, video_id: str) -> Locked:
        holder = self.holder(video_id)
        if holder:
            return Locked(f"{holder.user_name} is editing this video", holder.user_name)
        return Locked("Open the video again to edit it (your editing session ended)", None)

    def is_mine(self, lock: VideoLock | None, session_id: str) -> bool:
        return bool(lock) and lock.session_id.split(":")[0] == session_id

    def force(self, video_id: str) -> None:
        """Admin: break someone's lock (their next save is refused and their editor drops to read-only)."""
        self.locks.delete(video_id)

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
        """Live locks held by anyone but this login session (any of its tabs)."""
        return [l for l in self.active().values() if l.session_id.split(":")[0] != session_id]
