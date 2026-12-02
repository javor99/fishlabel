"""Pure domain entities. No framework, database or ffmpeg knowledge here."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Iterator
from typing import Optional

from pydantic import BaseModel, Field


class Role(str, Enum):
    ADMIN = "admin"
    MEMBER = "member"


@dataclass
class User:
    id: str
    name: str
    role: Role
    password_hash: str
    active: bool = True
    created: float = 0.0
    last_login: Optional[float] = None

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "role": self.role.value, "active": self.active,
                "created": self.created, "last_login": self.last_login}


@dataclass(frozen=True)
class Actor:
    """Who is making the current request (a user, via one login session)."""
    user_id: str
    name: str
    role: Role
    session_id: str

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN


@dataclass
class SessionInfo:
    id: str                       # sha256 of the cookie token (the token itself is never stored)
    user_id: str
    created: float
    expires: float
    last_seen: float
    ip: str = ""
    agent: str = ""


@dataclass
class VideoLock:
    """One session at a time may edit a video; others view it read-only."""
    video_id: str
    session_id: str
    user_id: str
    user_name: str
    token: str
    acquired: float
    heartbeat: float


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
    last_frame: int = 0                # where the (current) user left off
    last_opened: Optional[float] = None
    created_by: Optional[str] = None   # user id of the uploader
    progress: float = 0.0              # 0-100 while processing (in memory only, not stored)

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
    by: Optional[str] = None      # who created this box (a user name)
    auto: Optional[bool] = None   # produced by the assisted tracker (needs human review)


@dataclass
class VideoSummary:
    video: Video
    n_boxes: int = 0
    n_frames_annotated: int = 0
    n_tracks: int = 0
    n_auto: int = 0                                   # boxes made by the assisted tracker
    labels: dict = field(default_factory=dict)        # species -> box count
    label_seconds: dict = field(default_factory=dict)  # species -> seconds on screen
    labelled_seconds: float = 0.0                     # time with at least one box
    auto_seconds: float = 0.0                         # time with a SAM-made box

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
    actor: Optional[str] = None   # which user did it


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


@dataclass
class TrackRequest:
    """Ask a tracker to segment the object under a point and follow it forward."""
    video_id: str
    video_path: str
    frame: int
    x: float                     # click position in source-video pixels
    y: float
    width: int
    height: int
    fps: float
    max_frames: int              # frames to follow *after* the clicked one
    prompts: list = field(default_factory=list)   # names to try in order, e.g. ["orange clownfish", "clownfish", "fish"]
    box: Optional[tuple] = None   # AI's tight box around the clicked object: normalised (x, y, w, h)

    @property
    def prompt(self) -> Optional[str]:
        return self.prompts[0] if self.prompts else None


@dataclass
class TrackedBox:
    frame: int
    x: float
    y: float
    w: float
    h: float
    score: Optional[float] = None
    end: bool = False            # object lost after this frame


@dataclass
class TrackerStatus:
    available: bool
    model: Optional[str] = None
    device: Optional[str] = None
    detail: Optional[str] = None


@dataclass
class TrackSession:
    """What a click produced: the text prompt SAM used (typed or AI-described) and the box stream."""
    prompt: str                  # primary name
    described: bool              # True if an AI model named the object (frame was sent to it)
    boxes: "Iterator[TrackedBox]"
    prompts: list = field(default_factory=list)


@dataclass
class TrackNote:
    """Progress message from a tracker while it searches (e.g. "trying 'animal'")."""
    text: str


@dataclass
class TrackRestart:
    """The tracker found a longer track with another name: drop the boxes so far, what follows replaces them."""
    prompt: Optional[str] = None


@dataclass
class Description:
    """What the AI says is under the click: names (specific -> broad) and a tight box (normalised xywh)."""
    names: list
    box: Optional[tuple] = None


@dataclass
class SimilarScan:
    """A whole-video search for objects that look like a tracked one. Results are raw candidates; scenes are derived."""
    id: str
    video_id: str
    track: int
    label: str
    reference: list = field(default_factory=list)          # [{"frame", "box"}] boxes of the tracked animal
    reference_range: tuple = (0.0, 0.0)                    # seconds covered by the reference track
    params: dict = field(default_factory=dict)             # interval_s, prompts
    state: str = "preparing"                               # preparing | running | done | error | cancelled
    error: Optional[str] = None
    stage: str = "making a light copy of the video"
    progress: dict = field(default_factory=lambda: {"done_s": 0.0, "total_s": 0.0, "pct": 0.0, "eta_s": None})
    thresholds: Optional[dict] = None
    candidates: list = field(default_factory=list)
    remote_id: Optional[str] = None
    cursor: int = 0
    created: float = 0.0
    finished: Optional[float] = None
    verdicts: dict = field(default_factory=dict)           # legacy (old accept/reject answers); kept so stored scans still load
