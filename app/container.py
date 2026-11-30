"""Composition root: the only place concrete classes are wired to abstractions."""
from dataclasses import dataclass

from .config import Settings
from .infrastructure.ffmpeg import FfmpegVideoProcessor
from .infrastructure.sqlite import (Database, SqliteAnnotationRepository, SqliteLabelRepository,
                                    SqliteVideoRepository, SqliteActivityRepository, SqliteScanRepository,
                                    SqliteLockRepository, SqliteSessionRepository, SqliteUserRepository)
from .infrastructure.security import ScryptHasher
from .infrastructure.storage import FileSystemStorage
from .infrastructure.openai_describer import NullDescriber, OpenAIObjectDescriber
from .infrastructure.sam_remote import NullSearcher, NullTracker, RemoteSamTracker, RemoteSimilaritySearcher
from .services.activity_service import ActivityLog
from .services.annotation_service import AnnotationService, LabelService
from .services.assist_service import AssistService
from .services.auth_service import AuthService, LoginThrottle
from .services.jobs import JobQueue
from .services.lock_service import LockService
from .services.export_service import ExportService
from .services.exporters import CocoExporter, CsvExporter, FramesExporter, YoloExporter
from .services.similar_service import SimilarService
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
    similar_service: SimilarService
    auth_service: AuthService
    lock_service: LockService
    jobs: JobQueue


def build_container(settings: Settings, processor=None, tracker=None, describer=None, searcher=None) -> Container:
    db = Database(settings.db_path)
    videos, annotations, labels = SqliteVideoRepository(db), SqliteAnnotationRepository(db), SqliteLabelRepository(db)
    processor = processor or FfmpegVideoProcessor()
    activity = ActivityLog(SqliteActivityRepository(db), videos)
    video_service = VideoService(videos, annotations, FileSystemStorage(settings.videos_dir), processor, activity, settings.max_upload_bytes)
    annotation_service = AnnotationService(videos, annotations, activity)
    label_service = LabelService(labels, annotation_service)
    exporters = [CsvExporter(), CocoExporter(), YoloExporter(), FramesExporter(processor)]
    describer = describer or (OpenAIObjectDescriber(settings.openai_api_key, settings.describe_model)
                              if settings.openai_api_key else NullDescriber())
    tracker = tracker or (RemoteSamTracker(settings.sam_url, settings.sam_token) if settings.sam_url else NullTracker())
    assist_service = AssistService(video_service, tracker, describer, processor, settings.assist_max_seconds, activity)
    searcher = searcher or (RemoteSimilaritySearcher(settings.sam_url, settings.sam_token) if settings.sam_url else NullSearcher())
    similar_service = SimilarService(video_service, annotation_service, assist_service, searcher, SqliteScanRepository(db), activity)
    auth_service = AuthService(SqliteUserRepository(db), SqliteSessionRepository(db), ScryptHasher(settings.scrypt_n),
                               LoginThrottle(settings.login_max_failures), settings.session_days, settings.min_password)
    return Container(settings, video_service, annotation_service, label_service,
                     ExportService(exporters, video_service, annotation_service, label_service, activity),
                     assist_service, activity, similar_service, auth_service,
                     LockService(SqliteLockRepository(db), settings.lock_ttl, session_active=auth_service.session_active), JobQueue(settings.max_jobs))
