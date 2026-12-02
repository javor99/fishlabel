"""Abstractions (ports) the services depend on. Infrastructure implements them (DIP)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import AsyncIterator, Optional

from typing import Iterator

from .models import (ActivityEvent, Box, Description, ExportContext, ExportResult, Label, SessionInfo, SimilarScan,
                     TrackedBox, TrackerStatus, TrackNote, TrackRequest, User, Video, VideoLock, VideoMeta)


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
    @abstractmethod
    def get_progress(self, user_id: str) -> dict:
        """{video_id: (last_frame, last_opened)} for one user."""
    @abstractmethod
    def set_progress(self, video_id: str, user_id: str, frame: int, opened: float) -> None: ...


class AnnotationRepository(ABC):
    @abstractmethod
    def get(self, video_id: str) -> list[Box]: ...
    @abstractmethod
    def replace(self, video_id: str, boxes: list[Box]) -> None: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...


class LabelRepository(ABC):
    """Species lists are per owner (every account has its own). owner=None is the original shared list, used as the
    starting point for accounts that have not customised theirs yet and for videos that have no owner."""
    @abstractmethod
    def list(self, owner: Optional[str] = None) -> list[Label]: ...
    @abstractmethod
    def replace(self, labels: list[Label], owner: Optional[str] = None) -> None: ...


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
    def proxy_file(self, video_id: str) -> Path: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...


class VideoProcessor(ABC):
    """Turns an arbitrary uploaded file into a browser-playable CFR video + thumbnail."""
    @abstractmethod
    def process(self, source: Path, video_out: Path, thumb_out: Path, on_progress=None) -> VideoMeta:
        """Convert the upload. `on_progress(percent 0-100)` is called as it goes."""
    @abstractmethod
    def make_proxy(self, video: Path, out: Path, max_side: int) -> None:
        """Small, lightweight copy (same frames, lower resolution) for shipping to a remote GPU."""
    @abstractmethod
    def extract_frame_jpeg(self, video: Path, time_s: float) -> bytes: ...
    @abstractmethod
    def extract_preview_jpeg(self, video: Path, time_s: float, mark: Optional[tuple[float, float]] = None,
                             max_side: int = 1024) -> bytes:
        """Downscaled frame; `mark` = (x, y) in source pixels gets a visible square drawn on it."""

    def extract_crop_jpeg(self, video: Path, time_s: float, box: tuple[float, float, float, float], margin: float = 0.25,
                          max_side: int = 384) -> bytes:
        """The part of a frame inside `box` (x, y, w, h in source pixels, plus `margin`), downscaled."""
        raise NotImplementedError


class Exporter(ABC):
    """Strategy: one export format. Register new ones without touching ExportService (OCP)."""
    key: str

    @abstractmethod
    def export(self, ctx: ExportContext) -> ExportResult: ...


class ObjectTracker(ABC):
    """Click-to-box + short-term tracking (e.g. SAM 3.1). Implementations may be remote."""
    configured = True        # False => feature disabled (no backend set up)

    @abstractmethod
    def status(self) -> TrackerStatus: ...

    def prepare(self, video_id: str, video_path: str, on_progress=None) -> None:
        """Make the video available to the tracker ahead of time (e.g. upload it). Idempotent. Default: nothing."""

    @abstractmethod
    def track(self, request: TrackRequest) -> Iterator[TrackedBox | TrackNote]:
        """Yield TrackNote progress messages while searching, then the box on the clicked frame, then following frames."""


class ObjectDescriber(ABC):
    """Names the object under a click so an open-vocabulary model (SAM) can find it. May be an external service."""
    @abstractmethod
    def status(self) -> dict: ...

    @property
    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def describe(self, image_jpeg: bytes, x: float, y: float, width: int, height: int) -> Description:
        """image has the click marked; x,y,width,height are in source pixels.
        Returns 1-3 short names (most specific first) and, if the model can, a tight box around the object."""

    def same_creature(self, crop_a: bytes, crop_b: bytes) -> bool | None:
        """Is the creature in crop_b the SAME individual as in crop_a? None = cannot tell (not supported / failed)."""
        return None


class ActivityRepository(ABC):
    @abstractmethod
    def add(self, event: ActivityEvent) -> ActivityEvent: ...
    @abstractmethod
    def update(self, event: ActivityEvent) -> None: ...
    @abstractmethod
    def latest(self, video_id: str, kind: str, actor: Optional[str] = None) -> Optional[ActivityEvent]: ...
    @abstractmethod
    def recent(self, limit: int, actor: Optional[str] = None) -> list[ActivityEvent]: ...


class SimilaritySearcher(ABC):
    """Scans a whole video on the GPU machine for crops that look like a reference."""
    configured = True

    @abstractmethod
    def start(self, spec: dict) -> str: ...
    @abstractmethod
    def poll(self, remote_id: str, since: int) -> dict: ...
    @abstractmethod
    def cancel(self, remote_id: str) -> None: ...


class ScanRepository(ABC):
    @abstractmethod
    def save(self, scan: SimilarScan) -> None: ...
    @abstractmethod
    def get(self, scan_id: str) -> Optional[SimilarScan]: ...
    @abstractmethod
    def list_for_video(self, video_id: str) -> list[SimilarScan]: ...
    @abstractmethod
    def active(self) -> list[SimilarScan]: ...
    @abstractmethod
    def delete(self, scan_id: str) -> None: ...


# ---------------------------------------------------------------- accounts, sessions, edit locks
class PasswordHasher(ABC):
    @abstractmethod
    def hash(self, password: str) -> str: ...
    @abstractmethod
    def verify(self, password: str, hashed: str) -> bool: ...


class UserRepository(ABC):
    @abstractmethod
    def add(self, user: User) -> None: ...
    @abstractmethod
    def get(self, user_id: str) -> Optional[User]: ...
    @abstractmethod
    def get_by_name(self, name: str) -> Optional[User]: ...
    @abstractmethod
    def list(self) -> list[User]: ...
    @abstractmethod
    def save(self, user: User) -> None: ...
    @abstractmethod
    def delete(self, user_id: str) -> None: ...


class SessionRepository(ABC):
    @abstractmethod
    def add(self, session: SessionInfo) -> None: ...
    @abstractmethod
    def get(self, session_id: str) -> Optional[SessionInfo]: ...
    @abstractmethod
    def save(self, session: SessionInfo) -> None: ...
    @abstractmethod
    def delete(self, session_id: str) -> None: ...
    @abstractmethod
    def delete_for_user(self, user_id: str) -> None: ...
    @abstractmethod
    def delete_expired(self, now: float) -> None: ...
    @abstractmethod
    def list_active(self, now: float) -> list[SessionInfo]: ...


class LockRepository(ABC):
    @abstractmethod
    def get(self, video_id: str) -> Optional[VideoLock]: ...
    @abstractmethod
    def save(self, lock: VideoLock) -> None: ...
    @abstractmethod
    def delete(self, video_id: str) -> None: ...
    @abstractmethod
    def list(self) -> list[VideoLock]: ...
