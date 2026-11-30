"""Composition root: the only place concrete classes are wired to abstractions."""
from dataclasses import dataclass

from .config import Settings
from .infrastructure.ffmpeg import FfmpegVideoProcessor
from .infrastructure.sqlite import (Database, SqliteAnnotationRepository, SqliteLabelRepository,
                                    SqliteVideoRepository, SqliteActivityRepository)
from .infrastructure.storage import FileSystemStorage
from .infrastructure.openai_describer import NullDescriber, OpenAIObjectDescriber
from .infrastructure.sam_remote import NullTracker, RemoteSamTracker
from .services.activity_service import ActivityLog
from .services.annotation_service import AnnotationService, LabelService
from .services.assist_service import AssistService
from .services.export_service import ExportService
from .services.exporters import CocoExporter, CsvExporter, FramesExporter, YoloExporter
from .services.video_service import VideoService


@dataclass
class Container:
    settings: Settings
    video_service: VideoService
    annotation_service: AnnotationService
    label_service: LabelService
    export_service: ExportService
    assist_service: AssistService
    activity: ActivityLog


def build_container(settings: Settings, processor=None, tracker=None, describer=None) -> Container:
    db = Database(settings.db_path)
    videos, annotations, labels = SqliteVideoRepository(db), SqliteAnnotationRepository(db), SqliteLabelRepository(db)
    processor = processor or FfmpegVideoProcessor()
    activity = ActivityLog(SqliteActivityRepository(db), videos)
    video_service = VideoService(videos, annotations, FileSystemStorage(settings.videos_dir), processor, activity)
    annotation_service = AnnotationService(videos, annotations, activity)
    label_service = LabelService(labels, annotation_service)
    exporters = [CsvExporter(), CocoExporter(), YoloExporter(), FramesExporter(processor)]
    describer = describer or (OpenAIObjectDescriber(settings.openai_api_key, settings.describe_model)
                              if settings.openai_api_key else NullDescriber())
    tracker = tracker or (RemoteSamTracker(settings.sam_url, settings.sam_token) if settings.sam_url else NullTracker())
    assist_service = AssistService(video_service, tracker, describer, processor, settings.assist_max_seconds, activity)
    return Container(settings, video_service, annotation_service, label_service,
                     ExportService(exporters, video_service, annotation_service, label_service, activity),
                     assist_service, activity)
