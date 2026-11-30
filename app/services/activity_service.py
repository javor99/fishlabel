import time

from ..domain.models import ActivityEvent
from ..domain.ports import ActivityRepository, VideoRepository
from .context import actor_name


class ActivityLog:
    """Permanent, human-readable history ("what I did before"). Other services call record()."""
    COALESCE_SECONDS = 600      # keep one 'annotated' row per video per 10-minute work burst

    def __init__(self, repo: ActivityRepository, videos: VideoRepository):
        self.repo, self.videos = repo, videos

    def record(self, kind: str, video_id: str, video_name: str, detail: dict | None = None, coalesce: bool = False) -> None:
        now, detail, who = time.time(), dict(detail or {}), actor_name()
        if coalesce:
            last = self.repo.latest(video_id, kind, who)
            if last and now - last.ts < self.COALESCE_SECONDS:
                for k, v in detail.items():                       # numeric fields accumulate
                    last.detail[k] = last.detail.get(k, 0) + v if isinstance(v, (int, float)) else v
                last.ts, last.video_name = now, video_name
                self.repo.update(last)
                return
        self.repo.add(ActivityEvent(kind, video_id, video_name, detail, now, actor=who))

    def recent(self, limit: int = 30, actor: str | None = None) -> list[dict]:
        """`actor` limits it to that person's own events (None = everyone's)."""
        existing = {v.id for v in self.videos.list()}
        return [{"id": e.id, "ts": e.ts, "kind": e.kind, "video_id": e.video_id, "video_name": e.video_name,
                 "detail": e.detail, "actor": e.actor, "video_exists": e.video_id in existing} for e in self.repo.recent(limit, actor)]
