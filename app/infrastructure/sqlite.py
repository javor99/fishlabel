from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from dataclasses import asdict

from ..domain.models import ActivityEvent, Box, Label, SimilarScan, Video, VideoStatus
from ..domain.ports import (ActivityRepository, AnnotationRepository, LabelRepository, ScanRepository,
                            VideoRepository)

DEFAULT_LABELS = [("Fish (unidentified)", "#ffd166"), ("Shark", "#ef476f"), ("Ray", "#118ab2"),
                  ("Grouper", "#06d6a0"), ("Snapper", "#f78c6b"), ("Wrasse", "#9b5de5")]


class Database:
    """Owns the schema and hands out connections."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS videos(
                  id TEXT PRIMARY KEY, name TEXT, status TEXT, error TEXT,
                  fps REAL, width INT, height INT, frames INT, duration REAL, created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS labels(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, color TEXT, pos INT);
                CREATE TABLE IF NOT EXISTS annotations(video_id TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, video_id TEXT, created REAL, state TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS activity(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, video_id TEXT, video_name TEXT, kind TEXT, detail TEXT);""")
            cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}      # lightweight migrations
            if "last_frame" not in cols:
                c.execute("ALTER TABLE videos ADD COLUMN last_frame INT DEFAULT 0")
            if "last_opened" not in cols:
                c.execute("ALTER TABLE videos ADD COLUMN last_opened REAL")

    def connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c


class SqliteVideoRepository(VideoRepository):
    _COLS = ("id", "name", "status", "error", "fps", "width", "height", "frames", "duration", "created", "updated",
             "last_frame", "last_opened")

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

    def list(self) -> list[Label]:
        with self.db.connect() as c:
            return [Label(name=r["name"], color=r["color"]) for r in c.execute("SELECT * FROM labels ORDER BY pos,id")]

    def replace(self, labels: list[Label]) -> None:
        with self.db.connect() as c:
            c.execute("DELETE FROM labels")
            c.executemany("INSERT OR IGNORE INTO labels(name,color,pos) VALUES(?,?,?)",
                          [(l.name.strip(), l.color, i) for i, l in enumerate(labels)])


class SqliteActivityRepository(ActivityRepository):
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row(r) -> ActivityEvent:
        return ActivityEvent(kind=r["kind"], video_id=r["video_id"], video_name=r["video_name"],
                             detail=json.loads(r["detail"] or "{}"), ts=r["ts"], id=r["id"])

    def add(self, e: ActivityEvent) -> ActivityEvent:
        with self.db.connect() as c:
            cur = c.execute("INSERT INTO activity(ts,video_id,video_name,kind,detail) VALUES(?,?,?,?,?)",
                            (e.ts, e.video_id, e.video_name, e.kind, json.dumps(e.detail)))
            e.id = cur.lastrowid
        return e

    def update(self, e: ActivityEvent) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE activity SET ts=?, detail=?, video_name=? WHERE id=?", (e.ts, json.dumps(e.detail), e.video_name, e.id))

    def latest(self, video_id: str, kind: str):
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM activity WHERE video_id=? AND kind=? ORDER BY id DESC LIMIT 1", (video_id, kind)).fetchone()
        return self._row(r) if r else None

    def recent(self, limit: int) -> list[ActivityEvent]:
        with self.db.connect() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM activity ORDER BY ts DESC, id DESC LIMIT ?", (limit,))]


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
