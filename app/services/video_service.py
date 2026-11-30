from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import AsyncIterator

from ..domain.errors import NotFound, TooLarge
from ..domain.models import Video, VideoStatus, VideoSummary
from ..domain.ports import AnnotationRepository, MediaStorage, VideoProcessor, VideoRepository
from .context import current_actor


class VideoService:
    def __init__(self, videos: VideoRepository, annotations: AnnotationRepository,
                 storage: MediaStorage, processor: VideoProcessor, activity=None, max_upload_bytes: int = 20 * 1024 ** 3):
        self.videos, self.annotations, self.storage, self.processor = videos, annotations, storage, processor
        self.activity = activity                       # optional ActivityLog
        self.max_upload_bytes = max_upload_bytes
        self._progress: dict[str, float] = {}           # live conversion percent per video (memory only)

    def _log(self, kind, video, detail=None, coalesce=False):
        if self.activity:
            self.activity.record(kind, video.id, video.name, detail, coalesce)

    def get(self, video_id: str) -> Video:
        v = self.videos.get(video_id)
        if not v:
            raise NotFound(f"video {video_id} not found")
        v.progress = round(self._progress.get(v.id, 0.0), 1)
        return v

    @staticmethod
    def can_access(v: Video, actor) -> bool:
        """Everyone has their own library: members reach only their own uploads; admins reach everything."""
        return actor is None or actor.is_admin or v.created_by == actor.user_id

    def owned_ids(self, actor) -> set:
        """Videos this person owns (admins also own the old ones from before accounts existed): the scope of species renames/deletes."""
        return {v.id for v in self.videos.list()
                if v.created_by == actor.user_id or (v.created_by is None and actor.is_admin)}

    def for_user(self, v: Video, progress: dict | None = None) -> Video:
        """Show *this user's* place in the video (everyone has their own 'continue where you left off')."""
        a = current_actor()
        if a:
            p = (progress if progress is not None else self.videos.get_progress(a.user_id)).get(v.id)
            if p:
                v.last_frame, v.last_opened = p
            else:
                v.last_frame, v.last_opened = 0, None
        return v

    def list_summaries(self, actor=None) -> list[VideoSummary]:
        """`actor` limits the result to the videos that person may see (None = everything)."""
        out = []
        a = current_actor()
        progress = self.videos.get_progress(a.user_id) if a else None
        for v in self.videos.list():
            if not self.can_access(v, actor):
                continue
            v.progress = round(self._progress.get(v.id, 0.0), 1)
            self.for_user(v, progress)
            boxes = self.annotations.get(v.id)
            labels: dict = {}
            label_frames: dict = {}
            for b in boxes:
                labels[b.label] = labels.get(b.label, 0) + 1
                label_frames.setdefault(b.label, set()).add(b.frame)
            fps = v.fps or 25.0
            out.append(VideoSummary(v, len(boxes), len({b.frame for b in boxes}), len({b.track for b in boxes}),
                                    sum(1 for b in boxes if b.auto), labels,
                                    {k: round(len(f) / fps, 2) for k, f in label_frames.items()},
                                    round(len({b.frame for b in boxes}) / fps, 2), round(len({b.frame for b in boxes if b.auto}) / fps, 2)))
        return out

    async def ingest(self, filename: str, chunks: AsyncIterator[bytes], owner_id: str | None = None) -> Video:
        """Store the upload and register it; processing happens later via process()."""
        video_id, now = uuid.uuid4().hex[:10], time.time()
        total = 0

        async def limited():                           # refuse (and clean up) uploads over the size limit
            nonlocal total
            async for chunk in chunks:
                total += len(chunk)
                if total > self.max_upload_bytes:
                    raise TooLarge(f"Upload is larger than the {self.max_upload_bytes / 1024 ** 3:.0f} GB limit")
                yield chunk
        try:
            await self.storage.save_upload(video_id, filename, limited())
        except BaseException:                          # too large, or the browser dropped the connection: no half files
            self.storage.delete(video_id)
            raise
        video = Video(id=video_id, name=Path(filename).stem or "video", created=now, updated=now, created_by=owner_id)
        self.videos.add(video)
        self._log("uploaded", video)
        return video

    def resume_processing(self, submit) -> int:
        """After a restart: videos left in 'processing' are re-queued, or failed if their upload file is gone."""
        n = 0
        for v in self.videos.list():
            if v.status != VideoStatus.PROCESSING:
                continue
            if self.storage.original_file(v.id) is not None:
                submit(self.process, v.id); n += 1
            else:
                v.mark_failed("interrupted by a restart - please upload again")
                self.videos.save(v)
        return n

    def process(self, video_id: str) -> None:
        video = self.get(video_id)
        folder_src = self.storage.original_file(video_id)
        try:
            if folder_src is None:
                raise FileNotFoundError("uploaded file missing")
            meta = self.processor.process(folder_src, self.storage.video_file(video_id),
                                          self.storage.thumbnail_file(video_id),
                                          lambda p: self._progress.__setitem__(video_id, p))
            folder_src.unlink(missing_ok=True)
            video.mark_ready(meta, time.time())
        except Exception as e:  # noqa: BLE001 - reported to the user via status
            video.mark_failed(str(e))
        self._progress.pop(video_id, None)
        video.progress = 0.0
        self.videos.save(video)

    def rename(self, video_id: str, name: str) -> Video:
        v = self.get(video_id)
        old, v.name = v.name, name
        self.videos.save(v)
        self._log("renamed", v, {"from": old})
        return v

    def touch_progress(self, video_id: str, frame: int | None) -> Video:
        """Remember where the user was (server-side, so it follows them across browsers)."""
        v = self.get(video_id)
        frame = max(0, min(int(frame), v.frames - 1)) if frame is not None and v.frames else None
        a, now = current_actor(), time.time()
        if a:                                          # per user: one person's position never moves another's
            if frame is None:
                frame = (self.videos.get_progress(a.user_id).get(v.id) or (0, None))[0]
            self.videos.set_progress(v.id, a.user_id, frame, now)
            v.last_frame, v.last_opened = frame, now
        else:
            if frame is not None:
                v.last_frame = frame
            v.last_opened = now
            self.videos.save(v)
        return v

    def delete(self, video_id: str) -> None:
        v = self.videos.get(video_id)
        if v:
            self._log("deleted", v)
        self.storage.delete(video_id)
        self.videos.delete(video_id)
        self.annotations.delete(video_id)

    PROXY_MAX_SIDE = 1280
    PROXY_MIN_BYTES = 40_000_000

    def ensure_proxy(self, video_id: str) -> Path:
        """A light copy for the remote GPU. Reuses the original when it is already small."""
        v, original = self.get(video_id), self.media_path(video_id, "video")
        proxy = self.storage.proxy_file(video_id)
        if proxy.exists():
            return proxy
        if max(v.width or 0, v.height or 0) <= self.PROXY_MAX_SIDE and original.stat().st_size < self.PROXY_MIN_BYTES:
            return original
        self.processor.make_proxy(original, proxy, self.PROXY_MAX_SIDE)
        return proxy

    def media_path(self, video_id: str, kind: str) -> Path:
        p = self.storage.video_file(video_id) if kind == "video" else self.storage.thumbnail_file(video_id)
        if not p.exists():
            raise NotFound(f"{kind} not available")
        return p


__all__ = ["VideoService", "VideoStatus"]
