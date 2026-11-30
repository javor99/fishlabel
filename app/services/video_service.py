from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import AsyncIterator

from ..domain.errors import NotFound
from ..domain.models import Video, VideoStatus, VideoSummary
from ..domain.ports import AnnotationRepository, MediaStorage, VideoProcessor, VideoRepository


class VideoService:
    def __init__(self, videos: VideoRepository, annotations: AnnotationRepository,
                 storage: MediaStorage, processor: VideoProcessor, activity=None):
        self.videos, self.annotations, self.storage, self.processor = videos, annotations, storage, processor
        self.activity = activity                       # optional ActivityLog

    def _log(self, kind, video, detail=None, coalesce=False):
        if self.activity:
            self.activity.record(kind, video.id, video.name, detail, coalesce)

    def get(self, video_id: str) -> Video:
        v = self.videos.get(video_id)
        if not v:
            raise NotFound(f"video {video_id} not found")
        return v

    def list_summaries(self) -> list[VideoSummary]:
        out = []
        for v in self.videos.list():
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
        await self.storage.save_upload(video_id, filename, chunks)
        video = Video(id=video_id, name=Path(filename).stem or "video", created=now, updated=now, created_by=owner_id)
        self.videos.add(video)
        self._log("uploaded", video)
        return video

    def process(self, video_id: str) -> None:
        video = self.get(video_id)
        folder_src = self.storage.original_file(video_id)
        try:
            if folder_src is None:
                raise FileNotFoundError("uploaded file missing")
            meta = self.processor.process(folder_src, self.storage.video_file(video_id),
                                          self.storage.thumbnail_file(video_id))
            folder_src.unlink(missing_ok=True)
            video.mark_ready(meta, time.time())
        except Exception as e:  # noqa: BLE001 - reported to the user via status
            video.mark_failed(str(e))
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
        if frame is not None and v.frames:
            v.last_frame = max(0, min(int(frame), v.frames - 1))
        v.last_opened = time.time()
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
