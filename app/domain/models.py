"""Pure domain entities. No framework, database or ffmpeg knowledge here."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class VideoStatus(str, Enum):
    PROCESSING = "processing"
    READY = "ready"
    ERROR = "error"


@dataclass
class VideoMeta:
    """Technical facts about a processed video."""
    fps: float
    width: int
    height: int
    frames: int

    @property
    def duration(self) -> float:
        return self.frames / self.fps if self.fps else 0.0


@dataclass
class Video:
    id: str
    name: str
    status: VideoStatus = VideoStatus.PROCESSING
    error: Optional[str] = None
    fps: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    frames: Optional[int] = None
    duration: Optional[float] = None
    created: float = 0.0
    updated: float = 0.0
    last_frame: int = 0                # where the user left off
    last_opened: Optional[float] = None

    def mark_ready(self, meta: VideoMeta, now: float) -> None:
        self.status, self.error = VideoStatus.READY, None
        self.fps, self.width, self.height, self.frames = meta.fps, meta.width, meta.height, meta.frames
        self.duration, self.updated = meta.duration, now

    def mark_failed(self, message: str) -> None:
        self.status, self.error = VideoStatus.ERROR, message[:500]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


class Label(BaseModel):
    name: str = Field(min_length=1)
    color: str = "#ffffff"


class Box(BaseModel):
    """A labelled rectangle on one frame, in source-video pixel coordinates.
    Boxes sharing `track` are the same individual fish across frames."""
    model_config = {"extra": "ignore"}
    id: Optional[int] = None
    frame: int = Field(ge=0)
    track: int = 0
    label: str
    x: float
    y: float
    w: float = Field(ge=0)
    h: float = Field(ge=0)
    note: Optional[str] = None
    end: Optional[bool] = None
    auto: Optional[bool] = None   # machine-made box (needs human review)


@dataclass
class VideoSummary:
    video: Video
    n_boxes: int = 0
    n_frames_annotated: int = 0
    n_tracks: int = 0
    n_auto: int = 0                                   # machine-made boxes
    labels: dict = field(default_factory=dict)        # species -> box count
    label_seconds: dict = field(default_factory=dict)  # species -> seconds on screen
    labelled_seconds: float = 0.0                     # time with at least one box
    auto_seconds: float = 0.0                         # time with a machine-made box

    def to_dict(self) -> dict:
        return {**self.video.to_dict(), "n_boxes": self.n_boxes, "n_frames_annotated": self.n_frames_annotated,
                "n_tracks": self.n_tracks, "n_auto": self.n_auto, "labels": self.labels,
                "label_seconds": self.label_seconds, "labelled_seconds": self.labelled_seconds, "auto_seconds": self.auto_seconds}


@dataclass
class ActivityEvent:
    kind: str                       # uploaded | annotated | sam_track | exported | renamed | deleted
    video_id: str
    video_name: str
    detail: dict = field(default_factory=dict)
    ts: float = 0.0
    id: Optional[int] = None


@dataclass
class ExportContext:
    video: Video
    boxes: list[Box]
    labels: list[str]            # ordered class names (catalogue + any used-but-deleted labels)
    video_path: str
    safe_name: str = ""


@dataclass
class ExportResult:
    content: bytes
    media_type: str
    filename: str
