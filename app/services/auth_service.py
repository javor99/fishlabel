from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque

from ..domain.errors import AuthRequired, Forbidden, InvalidInput, TooManyAttempts
from ..domain.models import Actor, Role, SessionInfo, User
from ..domain.ports import PasswordHasher, SessionRepository, UserRepository


class LoginThrottle:
    """Brute-force protection for a password-only login (there is no username to guess, so a short password could
    otherwise be tried quickly). Per client address: `max_failures` wrong passwords per `window`, then locked out until
    the oldest failure ages out. Across all addresses: `global_max` failures per window also locks everyone out briefly."""

    def __init__(self, max_failures: int = 5, window: float = 600, global_max: int = 40, clock=time.monotonic):
        self.max_failures, self.window, self.global_max, self.clock = max_failures, window, global_max, clock
        self._by_ip: dict[str, deque] = defaultdict(deque)
        self._all: deque = deque()
        self._lock = threading.Lock()

    def _purge(self, q: deque, now: float) -> None:
        while q and now - q[0] > self.window:
            q.popleft()

    def check(self, ip: str) -> None:
        with self._lock:
            now = self.clock()
            q = self._by_ip[ip]
            self._purge(q, now); self._purge(self._all, now)
            if len(q) >= self.max_failures:
                raise TooManyAttempts("Too many wrong passwords. Try again later.", retry_after=int(self.window - (now - q[0])) + 1)
            if len(self._all) >= self.global_max:
                raise TooManyAttempts("Too many failed logins. Try again in a few minutes.", retry_after=int(self.window - (now - self._all[0])) + 1)

    def failure(self, ip: str) -> None:
        with self._lock:
            now = self.clock()
            self._by_ip[ip].append(now); self._all.append(now)

    def success(self, ip: str) -> None:
        with self._lock:
            self._by_ip.pop(ip, None)


def _sid(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    """Accounts, password-only login and server-side sessions.

    Login takes only a password; each account has its own, so the password identifies the account (we enforce that
    passwords are unique). Passwords are stored as salted scrypt hashes, session cookies as random tokens whose SHA-256
    is stored (a database leak does not reveal usable cookies)."""

    def __init__(self, users: UserRepository, sessions: SessionRepository, hasher: PasswordHasher, throttle: LoginThrottle,
                 session_days: float = 14, min_password: int = 4, clock=time.time):
        self.users, self.sessions, self.hasher, self.throttle = users, sessions, hasher, throttle
        self.session_seconds, self.min_password, self.clock = session_days * 86400, min_password, clock

    # ------------------------------------------------------------------ login / sessions
    def _match(self, password: str) -> User | None:
        found = None
        for u in self.users.list():                      # always check every account: same work whatever the answer
            if u.active and self.hasher.verify(password, u.password_hash) and found is None:
                found = u
        return found

    def login(self, password: str, ip: str = "", agent: str = "") -> tuple[str, User]:
        self.throttle.check(ip)
        user = self._match(password or "")
        if user is None:
            self.throttle.failure(ip)
            raise AuthRequired("Wrong password")
        self.throttle.success(ip)
        now = self.clock()
        token = secrets.token_urlsafe(32)
        self.sessions.add(SessionInfo(_sid(token), user.id, now, now + self.session_seconds, now, ip, agent[:200]))
        user.last_login = now
        self.users.save(user)
        self.sessions.delete_expired(now)
        return token, user

    def session_active(self, session_id: str) -> bool:
        """Is this login session still valid? (the auth-off local session always is)"""
        if session_id == "local":
            return True
        s = self.sessions.get(session_id)
        return s is not None and s.expires >= self.clock()

    def authenticate(self, token: str | None) -> Actor | None:
        if not token:
            return None
        s = self.sessions.get(_sid(token))
        now = self.clock()
        if s is None or s.expires < now:
            return None
        user = self.users.get(s.user_id)
        if user is None or not user.active:
            return None
        if now - s.last_seen > 60:                       # sliding expiry, written at most once a minute
            s.last_seen, s.expires = now, now + self.session_seconds
            self.sessions.save(s)
        return Actor(user.id, user.name, user.role, s.id)

    def logout(self, token: str | None) -> None:
        if token:
            self.sessions.delete(_sid(token))

    # ------------------------------------------------------------------ account management (admin)
    def _check_password(self, password: str, exclude_user: str | None = None) -> None:
        if len(password or "") < self.min_password:
            raise InvalidInput(f"Password must be at least {self.min_password} characters")
        for u in self.users.list():
            if u.id != exclude_user and self.hasher.verify(password, u.password_hash):
                raise InvalidInput("That password is already used by another account (each account needs its own)")

    def create_user(self, name: str, password: str, role: Role = Role.MEMBER) -> User:
        name = (name or "").strip()
        if not name:
            raise InvalidInput("Name is required")
        if self.users.get_by_name(name):
            raise InvalidInput(f"There is already an account called {name!r}")
        self._check_password(password)
        user = User(uuid.uuid4().hex[:10], name, role, self.hasher.hash(password), True, self.clock())
        self.users.add(user)
        return user

    def _user(self, user_id: str) -> User:
        u = self.users.get(user_id)
        if not u:
            raise InvalidInput("No such account")
        return u

    def _other_active_admins(self, user_id: str) -> int:
        return sum(1 for u in self.users.list() if u.id != user_id and u.active and u.role == Role.ADMIN)

    def set_password(self, user_id: str, new_password: str) -> None:
        u = self._user(user_id)
        self._check_password(new_password, exclude_user=user_id)
        u.password_hash = self.hasher.hash(new_password)
        self.users.save(u)
        self.sessions.delete_for_user(user_id)           # everyone logged in with the old password is logged out

    def change_own_password(self, actor: Actor, current: str, new: str) -> None:
        u = self._user(actor.user_id)
        if not self.hasher.verify(current or "", u.password_hash):
            raise AuthRequired("Current password is wrong")
        self._check_password(new, exclude_user=u.id)
        u.password_hash = self.hasher.hash(new)
        self.users.save(u)
        self.sessions.delete_for_user(u.id)

    def update_user(self, actor: Actor, user_id: str, *, name: str | None = None, role: Role | None = None, active: bool | None = None) -> User:
        u = self._user(user_id)
        demoting = (role is not None and role != Role.ADMIN and u.role == Role.ADMIN) or (active is False and u.role == Role.ADMIN)
        if demoting and self._other_active_admins(u.id) == 0:
            raise Forbidden("There must always be at least one active admin")
        if name is not None:
            name = name.strip()
            other = self.users.get_by_name(name)
            if not name or (other and other.id != u.id):
                raise InvalidInput("That name is empty or already taken")
            u.name = name
        if role is not None:
            u.role = role
        if active is not None:
            u.active = active
        self.users.save(u)
        if active is False or role is not None:
            self.sessions.delete_for_user(u.id)
        return u

    def delete_user(self, actor: Actor, user_id: str) -> None:
        u = self._user(user_id)
        if u.id == actor.user_id:
            raise Forbidden("You can't delete your own account")
        if u.role == Role.ADMIN and self._other_active_admins(u.id) == 0:
            raise Forbidden("There must always be at least one active admin")
        self.sessions.delete_for_user(u.id)
        self.users.delete(u.id)

    def list_users(self) -> list[User]:
        return self.users.list()

    def active_sessions(self) -> list[dict]:
        now, users = self.clock(), {u.id: u for u in self.users.list()}
        return [{"id": s.id[:8], "user": users[s.user_id].name if s.user_id in users else "?", "last_seen": s.last_seen,
                 "ip": s.ip, "agent": s.agent} for s in self.sessions.list_active(now)]
