from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from dataclasses import asdict

from ..domain.models import ActivityEvent, Box, Label, Role, SessionInfo, SimilarScan, User, Video, VideoLock, VideoStatus
from ..domain.ports import (ActivityRepository, AnnotationRepository, LabelRepository, LockRepository, ScanRepository,
                            SessionRepository, UserRepository, VideoRepository)

DEFAULT_LABELS = [("Fish (unidentified)", "#ffd166"), ("Shark", "#ef476f"), ("Ray", "#118ab2"),
                  ("Grouper", "#06d6a0"), ("Snapper", "#f78c6b"), ("Wrasse", "#9b5de5")]


class Database:
    """Owns the schema and hands out connections.

    SQLite runs in WAL mode with a generous busy timeout: readers never block the writer and several people can save at
    the same time without "database is locked" errors. Each call opens its own short-lived connection (thread-safe)."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS videos(
                  id TEXT PRIMARY KEY, name TEXT, status TEXT, error TEXT,
                  fps REAL, width INT, height INT, frames INT, duration REAL, created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS labels(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, color TEXT, pos INT);
                CREATE TABLE IF NOT EXISTS species(
                  owner TEXT, name TEXT, color TEXT, pos INT, PRIMARY KEY(owner, name));
                CREATE TABLE IF NOT EXISTS species_seeded(owner TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS annotations(video_id TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, video_id TEXT, created REAL, state TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS activity(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, video_id TEXT, video_name TEXT, kind TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS users(
                  id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, role TEXT, password_hash TEXT,
                  active INT DEFAULT 1, created REAL, last_login REAL);
                CREATE TABLE IF NOT EXISTS sessions(
                  id TEXT PRIMARY KEY, user_id TEXT, created REAL, expires REAL, last_seen REAL, ip TEXT, agent TEXT);
                CREATE TABLE IF NOT EXISTS video_locks(
                  video_id TEXT PRIMARY KEY, session_id TEXT, user_id TEXT, user_name TEXT, token TEXT, acquired REAL, heartbeat REAL);
                CREATE TABLE IF NOT EXISTS progress(
                  video_id TEXT, user_id TEXT, last_frame INT, last_opened REAL, PRIMARY KEY(video_id, user_id));""")
            cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}      # lightweight migrations
            if "last_frame" not in cols:
                c.execute("ALTER TABLE videos ADD COLUMN last_frame INT DEFAULT 0")
            if "last_opened" not in cols:
                c.execute("ALTER TABLE videos ADD COLUMN last_opened REAL")
            if "created_by" not in cols:
                c.execute("ALTER TABLE videos ADD COLUMN created_by TEXT")
            if "actor" not in {r["name"] for r in c.execute("PRAGMA table_info(activity)")}:
                c.execute("ALTER TABLE activity ADD COLUMN actor TEXT")

    def connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        c.execute("PRAGMA synchronous=NORMAL")                 # safe with WAL, much faster commits
        return c


class SqliteVideoRepository(VideoRepository):
    _COLS = ("id", "name", "status", "error", "fps", "width", "height", "frames", "duration", "created", "updated",
             "last_frame", "last_opened", "created_by")

    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> Video:
        d = dict(r)
        d["status"] = VideoStatus(d["status"])
        d["last_frame"] = d.get("last_frame") or 0
        return Video(**d)

    def add(self, v: Video) -> None:
        with self.db.connect() as c:
            c.execute(f"INSERT INTO videos({','.join(self._COLS)}) VALUES({','.join('?' * len(self._COLS))})",
                      [v.status.value if k == "status" else getattr(v, k) for k in self._COLS])

    def save(self, v: Video) -> None:
        sets = ",".join(f"{k}=?" for k in self._COLS[1:])
        with self.db.connect() as c:
            c.execute(f"UPDATE videos SET {sets} WHERE id=?",
                      [v.status.value if k == "status" else getattr(v, k) for k in self._COLS[1:]] + [v.id])

    def get(self, video_id: str) -> Optional[Video]:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        return self._row(r) if r else None

    def list(self) -> list[Video]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM videos ORDER BY created DESC")]

    def delete(self, video_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM videos WHERE id=?", (video_id,))
            c.execute("DELETE FROM progress WHERE video_id=?", (video_id,))
            c.execute("DELETE FROM video_locks WHERE video_id=?", (video_id,))

    def get_progress(self, user_id: str) -> dict:
        with self.db.connect() as c:
            return {r["video_id"]: (r["last_frame"] or 0, r["last_opened"])
                    for r in c.execute("SELECT * FROM progress WHERE user_id=?", (user_id,))}

    def set_progress(self, video_id: str, user_id: str, frame: int, opened: float) -> None:
        with self.db.connect() as c:
            c.execute("INSERT OR REPLACE INTO progress(video_id,user_id,last_frame,last_opened) VALUES(?,?,?,?)",
                      (video_id, user_id, frame, opened))


class SqliteAnnotationRepository(AnnotationRepository):
    def __init__(self, db: Database):
        self.db = db

    def get(self, video_id: str) -> list[Box]:
        with self.db.connect() as c:
            r = c.execute("SELECT data FROM annotations WHERE video_id=?", (video_id,)).fetchone()
        return [Box(**b) for b in json.loads(r["data"])] if r else []

    def replace(self, video_id: str, boxes: list[Box]) -> None:
        data = json.dumps([b.model_dump(exclude_none=True) for b in boxes])
        with self.db.connect() as c:
            c.execute("INSERT OR REPLACE INTO annotations(video_id,data) VALUES(?,?)", (video_id, data))

    def delete(self, video_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM annotations WHERE video_id=?", (video_id,))


class SqliteLabelRepository(LabelRepository):
    def __init__(self, db: Database):
        self.db = db
        with db.connect() as c:
            if c.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == 0:
                c.executemany("INSERT INTO labels(name,color,pos) VALUES(?,?,?)",
                              [(n, col, i) for i, (n, col) in enumerate(DEFAULT_LABELS)])

    @staticmethod
    def _labels(rows) -> list[Label]:
        return [Label(name=r["name"], color=r["color"]) for r in rows]

    def list(self, owner: Optional[str] = None) -> list[Label]:
        with self.db.connect() as c:
            if owner is None:
                return self._labels(c.execute("SELECT * FROM labels ORDER BY pos,id"))
            if not c.execute("SELECT 1 FROM species_seeded WHERE owner=?", (owner,)).fetchone():
                # first visit: start from the original list, then it is theirs to change freely
                c.execute("INSERT OR IGNORE INTO species(owner,name,color,pos) SELECT ?,name,color,pos FROM labels", (owner,))
                c.execute("INSERT OR IGNORE INTO species_seeded(owner) VALUES(?)", (owner,))
            return self._labels(c.execute("SELECT * FROM species WHERE owner=? ORDER BY pos,name", (owner,)))

    def replace(self, labels: list[Label], owner: Optional[str] = None) -> None:
        with self.db.connect() as c:
            if owner is None:
                c.execute("DELETE FROM labels")
                c.executemany("INSERT OR IGNORE INTO labels(name,color,pos) VALUES(?,?,?)",
                              [(l.name.strip(), l.color, i) for i, l in enumerate(labels)])
                return
            c.execute("DELETE FROM species WHERE owner=?", (owner,))
            c.executemany("INSERT OR IGNORE INTO species(owner,name,color,pos) VALUES(?,?,?,?)",
                          [(owner, l.name.strip(), l.color, i) for i, l in enumerate(labels)])
            c.execute("INSERT OR IGNORE INTO species_seeded(owner) VALUES(?)", (owner,))


class SqliteActivityRepository(ActivityRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> ActivityEvent:
        return ActivityEvent(kind=r["kind"], video_id=r["video_id"], video_name=r["video_name"],
                             detail=json.loads(r["detail"] or "{}"), ts=r["ts"], id=r["id"], actor=r["actor"])

    def add(self, e: ActivityEvent) -> ActivityEvent:
        with self.db.connect() as c:
            cur = c.execute("INSERT INTO activity(ts,video_id,video_name,kind,detail,actor) VALUES(?,?,?,?,?,?)",
                            (e.ts, e.video_id, e.video_name, e.kind, json.dumps(e.detail), e.actor))
            e.id = cur.lastrowid
        return e

    def update(self, e: ActivityEvent) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE activity SET ts=?, detail=?, video_name=? WHERE id=?", (e.ts, json.dumps(e.detail), e.video_name, e.id))

    def latest(self, video_id: str, kind: str, actor: Optional[str] = None):
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM activity WHERE video_id=? AND kind=? AND actor IS ? ORDER BY id DESC LIMIT 1",
                          (video_id, kind, actor)).fetchone()
        return self._row(r) if r else None

    def recent(self, limit: int, actor: Optional[str] = None) -> list[ActivityEvent]:
        with self.db.connect() as c:
            if actor is None:
                rows = c.execute("SELECT * FROM activity ORDER BY ts DESC, id DESC LIMIT ?", (limit,))
            else:
                rows = c.execute("SELECT * FROM activity WHERE actor=? ORDER BY ts DESC, id DESC LIMIT ?", (actor, limit))
            return [self._row(r) for r in rows]


class SqliteScanRepository(ScanRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> SimilarScan:
        d = json.loads(r["data"])
        d["reference_range"] = tuple(d.get("reference_range") or (0.0, 0.0))
        return SimilarScan(**d)

    def save(self, scan: SimilarScan) -> None:
        with self.db.connect() as c:
            c.execute("INSERT OR REPLACE INTO scans(id,video_id,created,state,data) VALUES(?,?,?,?,?)",
                      (scan.id, scan.video_id, scan.created, scan.state, json.dumps(asdict(scan))))

    def get(self, scan_id: str):
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone()
        return self._row(r) if r else None

    def list_for_video(self, video_id: str) -> list[SimilarScan]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM scans WHERE video_id=? ORDER BY created DESC", (video_id,))]

    def active(self) -> list[SimilarScan]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM scans WHERE state IN ('preparing','running')")]

    def delete(self, scan_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM scans WHERE id=?", (scan_id,))


class SqliteUserRepository(UserRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> User:
        return User(id=r["id"], name=r["name"], role=Role(r["role"]), password_hash=r["password_hash"],
                    active=bool(r["active"]), created=r["created"], last_login=r["last_login"])

    def add(self, u: User) -> None:
        with self.db.connect() as c:
            c.execute("INSERT INTO users(id,name,role,password_hash,active,created,last_login) VALUES(?,?,?,?,?,?,?)",
                      (u.id, u.name, u.role.value, u.password_hash, int(u.active), u.created, u.last_login))

    def get(self, user_id: str) -> Optional[User]:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return self._row(r) if r else None

    def get_by_name(self, name: str) -> Optional[User]:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM users WHERE name=? COLLATE NOCASE", (name,)).fetchone()
        return self._row(r) if r else None

    def list(self) -> list[User]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM users ORDER BY created, name")]

    def save(self, u: User) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE users SET name=?, role=?, password_hash=?, active=?, last_login=? WHERE id=?",
                      (u.name, u.role.value, u.password_hash, int(u.active), u.last_login, u.id))

    def delete(self, user_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM users WHERE id=?", (user_id,))


class SqliteSessionRepository(SessionRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> SessionInfo:
        return SessionInfo(id=r["id"], user_id=r["user_id"], created=r["created"], expires=r["expires"],
                           last_seen=r["last_seen"], ip=r["ip"] or "", agent=r["agent"] or "")

    def add(self, s: SessionInfo) -> None:
        with self.db.connect() as c:
            c.execute("INSERT INTO sessions(id,user_id,created,expires,last_seen,ip,agent) VALUES(?,?,?,?,?,?,?)",
                      (s.id, s.user_id, s.created, s.expires, s.last_seen, s.ip, s.agent))

    def get(self, session_id: str) -> Optional[SessionInfo]:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return self._row(r) if r else None

    def save(self, s: SessionInfo) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE sessions SET expires=?, last_seen=? WHERE id=?", (s.expires, s.last_seen, s.id))

    def delete(self, session_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def delete_for_user(self, user_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def delete_expired(self, now: float) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM sessions WHERE expires<?", (now,))

    def list_active(self, now: float) -> list[SessionInfo]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM sessions WHERE expires>=? ORDER BY last_seen DESC", (now,))]


class SqliteLockRepository(LockRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> VideoLock:
        return VideoLock(video_id=r["video_id"], session_id=r["session_id"], user_id=r["user_id"], user_name=r["user_name"],
                         token=r["token"], acquired=r["acquired"], heartbeat=r["heartbeat"])

    def get(self, video_id: str) -> Optional[VideoLock]:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM video_locks WHERE video_id=?", (video_id,)).fetchone()
        return self._row(r) if r else None

    def save(self, l: VideoLock) -> None:
        with self.db.connect() as c:
            c.execute("INSERT OR REPLACE INTO video_locks(video_id,session_id,user_id,user_name,token,acquired,heartbeat) VALUES(?,?,?,?,?,?,?)",
                      (l.video_id, l.session_id, l.user_id, l.user_name, l.token, l.acquired, l.heartbeat))

    def delete(self, video_id: str) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM video_locks WHERE video_id=?", (video_id,))

    def list(self) -> list[VideoLock]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM video_locks")]
