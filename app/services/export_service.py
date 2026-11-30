from ..domain.errors import InvalidInput, NotFound
from ..domain.models import ExportContext, ExportResult
from ..domain.ports import Exporter
from .annotation_service import AnnotationService, LabelService
from .video_service import VideoService


class ExportService:
    """Depends only on abstractions; formats are injected as a registry."""

    def __init__(self, exporters: list[Exporter], videos: VideoService,
                 annotations: AnnotationService, labels: LabelService, activity=None):
        self.exporters = {e.key: e for e in exporters}
        self.videos, self.annotations, self.labels = videos, annotations, labels
        self.activity = activity

    @property
    def formats(self) -> list[str]:
        return sorted(self.exporters)

    def export(self, video_id: str, fmt: str) -> ExportResult:
        exporter = self.exporters.get(fmt)
        if not exporter:
            raise NotFound(f"unknown export format '{fmt}'")
        video = self.videos.get(video_id)
        if video.fps is None:
            raise InvalidInput("video is not ready")
        boxes = sorted(self.annotations.get(video_id), key=lambda b: (b.frame, b.track))
        names = [l.name for l in self.labels.list(video.created_by)]     # the video owner's species order
        names += [n for n in dict.fromkeys(b.label for b in boxes) if n not in names]  # keep deleted-but-used labels
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in video.name)
        if self.activity:
            self.activity.record("exported", video_id, video.name, {"format": fmt, "boxes": len(boxes)})
        return exporter.export(ExportContext(video, boxes, names, str(self.videos.media_path(video_id, "video")), safe))
