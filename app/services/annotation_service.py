from __future__ import annotations

import time

from ..domain.errors import InvalidInput, NotFound
from ..domain.models import Box, Label
from ..domain.ports import AnnotationRepository, LabelRepository, VideoRepository
from .context import actor_name


class AnnotationService:
    def __init__(self, videos: VideoRepository, annotations: AnnotationRepository, activity=None):
        self.videos, self.annotations, self.activity = videos, annotations, activity

    def _require(self, video_id: str):
        v = self.videos.get(video_id)
        if not v:
            raise NotFound(f"video {video_id} not found")
        return v

    def get(self, video_id: str) -> list[Box]:
        self._require(video_id)
        return self.annotations.get(video_id)

    def replace(self, video_id: str, boxes: list[Box]) -> int:
        v = self._require(video_id)
        before = {b.id: b for b in self.annotations.get(video_id) if b.id is not None}
        who = actor_name()
        for b in boxes:                                    # who drew it: stamped once, when the box first appears
            if b.by is None and b.id in before:
                b.by = before[b.id].by                     # a client that doesn't echo "by" must not erase it
            elif who and b.by is None:
                b.by = who
        self.annotations.replace(video_id, boxes)
        if self.activity:
            after = {b.id: b for b in boxes if b.id is not None}
            added = [b for i, b in after.items() if i not in before]
            fps = v.fps or 25.0
            removed = [b for i, b in before.items() if i not in after]
            detail = {"added": len(added), "removed": len(removed),
                      "edited": len([i for i, b in after.items() if i in before and b != before[i]]),
                      "auto": sum(1 for b in added if b.auto)}
            if any(detail.values()):
                detail["seconds"] = round(len(added) / fps, 2)                 # what users read: screen time, not box counts
                detail["removed_seconds"] = round(len(removed) / fps, 2)
                detail["auto_seconds"] = round(detail["auto"] / fps, 2)
                self.activity.record("annotated", video_id, v.name, detail, coalesce=True)
        v.updated = time.time()
        self.videos.save(v)
        return len(boxes)


    # ---- species cascades (labels are global, boxes live in every video)
    def label_usage(self, video_ids: set | None = None) -> dict:
        """{species: {"boxes": n, "videos": m}} across all videos (or only `video_ids`)."""
        usage: dict = {}
        for v in self.videos.list():
            if video_ids is not None and v.id not in video_ids:
                continue
            frames: dict = {}
            for b in self.annotations.get(v.id):
                u = usage.setdefault(b.label, {"boxes": 0, "videos": 0, "seconds": 0.0})
                u["boxes"] += 1
                if b.label not in frames:
                    frames[b.label] = set()
                    u["videos"] += 1
                frames[b.label].add(b.frame)
            for label, fs in frames.items():                      # screen time = distinct moments the species is visible
                usage[label]["seconds"] = round(usage[label]["seconds"] + len(fs) / (v.fps or 25.0), 2)
        return usage

    def remove_label(self, name: str, video_ids: set | None = None) -> dict:
        """Delete every box of this species from the given videos (default: every video)."""
        removed = affected = 0
        seconds = 0.0
        for v in self.videos.list():
            if video_ids is not None and v.id not in video_ids:
                continue
            boxes = self.annotations.get(v.id)
            keep = [b for b in boxes if b.label != name]
            if len(keep) != len(boxes):
                self.annotations.replace(v.id, keep)
                v.updated = time.time()
                self.videos.save(v)
                gone = [b for b in boxes if b.label == name]
                secs = len({b.frame for b in gone}) / (v.fps or 25.0)
                removed, affected, seconds = removed + len(gone), affected + 1, seconds + secs
                if self.activity:
                    self.activity.record("annotated", v.id, v.name, {"removed": len(gone), "removed_seconds": round(secs, 2)}, coalesce=True)
        return {"removed_boxes": removed, "removed_seconds": round(seconds, 2), "videos": affected}

    def rename_label(self, old: str, new: str, video_ids: set | None = None) -> dict:
        """Rename a species in the given videos (default: every video)."""
        changed = 0
        for v in self.videos.list():
            if video_ids is not None and v.id not in video_ids:
                continue
            boxes = self.annotations.get(v.id)
            n = sum(1 for b in boxes if b.label == old)
            if n:
                self.annotations.replace(v.id, [b.model_copy(update={"label": new}) if b.label == old else b for b in boxes])
                changed += n
        return {"renamed_boxes": changed}


class LabelService:
    """Species lists. Every account has its own (`owner` = user id); renaming or deleting one only touches that
    person's own videos (`video_ids`), never anyone else's."""

    def __init__(self, labels: LabelRepository, annotations: "AnnotationService | None" = None):
        self.labels, self.annotations = labels, annotations

    def list(self, owner: str | None = None) -> list[Label]:
        return self.labels.list(owner)

    def replace(self, labels: list[Label], owner: str | None = None) -> list[Label]:
        self.labels.replace(labels, owner)
        return self.labels.list(owner)

    def usage(self, video_ids: set | None = None) -> dict:
        return self.annotations.label_usage(video_ids) if self.annotations else {}

    def delete(self, name: str, owner: str | None = None, video_ids: set | None = None) -> dict:
        """Remove the species from the list AND all of its boxes from the given videos."""
        self.labels.replace([l for l in self.labels.list(owner) if l.name != name], owner)
        result = self.annotations.remove_label(name, video_ids) if self.annotations else {"removed_boxes": 0, "videos": 0}
        return {**result, "labels": [l.model_dump() for l in self.labels.list(owner)]}

    def rename(self, old: str, new: str, owner: str | None = None, video_ids: set | None = None) -> dict:
        new = new.strip()
        if not new:
            raise InvalidInput("species name cannot be empty")
        current = self.labels.list(owner)
        if old != new:
            if any(l.name == new for l in current):                       # renaming onto an existing species merges them
                updated = [l for l in current if l.name != old]
            else:
                updated = [l.model_copy(update={"name": new}) if l.name == old else l for l in current]
            self.labels.replace(updated, owner)
        result = self.annotations.rename_label(old, new, video_ids) if self.annotations and old != new else {"renamed_boxes": 0}
        return {**result, "labels": [l.model_dump() for l in self.labels.list(owner)]}
