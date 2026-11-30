"""Abstractions (ports) the services depend on. Infrastructure implements them (DIP)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import AsyncIterator, Optional

from .models import ActivityEvent, Box, ExportContext, ExportResult, Label, Video, VideoMeta


class VideoRepository(ABC):
    @abstractmethod
    def add(self, video: Video) -> None: ...
    @abstractmethod
    def get(self, video_id: str) -> Optional[Video]: ...
    @abstractmethod
    def list(self) -> list[Video]: ...
    @abstractmethod
    def save(self, video: Video) -> None: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...


class AnnotationRepository(ABC):
    @abstractmethod
    def get(self, video_id: str) -> list[Box]: ...
    @abstractmethod
    def replace(self, video_id: str, boxes: list[Box]) -> None: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...


class LabelRepository(ABC):
    @abstractmethod
    def list(self) -> list[Label]: ...
    @abstractmethod
    def replace(self, labels: list[Label]) -> None: ...


class MediaStorage(ABC):
    @abstractmethod
    async def save_upload(self, video_id: str, filename: str, chunks: AsyncIterator[bytes]) -> Path: ...
    @abstractmethod
    def original_file(self, video_id: str) -> Optional[Path]: ...
    @abstractmethod
    def video_file(self, video_id: str) -> Path: ...
    @abstractmethod
    def thumbnail_file(self, video_id: str) -> Path: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...


class VideoProcessor(ABC):
    """Turns an arbitrary uploaded file into a browser-playable CFR video + thumbnail."""
    @abstractmethod
    def process(self, source: Path, video_out: Path, thumb_out: Path) -> VideoMeta: ...
    @abstractmethod
    def extract_frame_jpeg(self, video: Path, time_s: float) -> bytes: ...


class Exporter(ABC):
    """Strategy: one export format. Register new ones without touching ExportService (OCP)."""
    key: str

    @abstractmethod
    def export(self, ctx: ExportContext) -> ExportResult: ...


class ActivityRepository(ABC):
    @abstractmethod
    def add(self, event: ActivityEvent) -> ActivityEvent: ...
    @abstractmethod
    def update(self, event: ActivityEvent) -> None: ...
    @abstractmethod
    def latest(self, video_id: str, kind: str) -> Optional[ActivityEvent]: ...
    @abstractmethod
    def recent(self, limit: int) -> list[ActivityEvent]: ...
