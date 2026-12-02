from __future__ import annotations

import threading
import time
from dataclasses import asdict
from typing import Iterator

from ..domain.errors import DomainError, InvalidInput, NothingFound, TrackerUnavailable, UpstreamError
from ..domain.models import TrackedBox, TrackNote, TrackRequest, TrackRestart
from ..domain.ports import ObjectDescriber, ObjectTracker, VideoProcessor
from .track_smoother import SmoothingConfig, TrackSmoother
from .video_service import VideoService

_KINDS = {NothingFound: "nothing_found", TrackerUnavailable: "unavailable", UpstreamError: "upstream"}


class AssistService:
    """Click -> (AI name) -> SAM track.

    Slow steps (making/uploading a light copy of the video, asking the AI, SAM warm-up) are reported as stream
    events so the HTTP connection never goes silent and the UI can show what is really happening.
    The light copy is prepared in the background as soon as a video is opened (`prepare`)."""

    def __init__(self, videos: VideoService, tracker: ObjectTracker, describer: ObjectDescriber,
                 processor: VideoProcessor, max_seconds: float, activity=None, smoothing: SmoothingConfig | None = None):
        self.videos, self.tracker, self.describer, self.processor = videos, tracker, describer, processor
        self.max_seconds, self.activity, self.smoothing = max_seconds, activity, smoothing
        self._prep: dict[str, dict] = {}
        self._lock = threading.Lock()

    def status(self) -> dict:
        s = self.tracker.status()
        return {"available": s.available, "model": s.model, "device": s.device, "detail": s.detail,
                "max_seconds": self.max_seconds, "describer": self.describer.status()}

    # ------------------------------------------------------------------ preparing (light copy + upload)
    def prepare(self, video_id: str) -> dict:
        self.videos.get(video_id)
        if not self.tracker.configured:
            raise TrackerUnavailable(self.tracker.status().detail)
        with self._lock:
            st = self._prep.get(video_id)
            if st and st["state"] in ("preparing", "ready"):
                return dict(st)
            st = self._prep[video_id] = {"state": "preparing", "pct": 0.0, "detail": "making a light copy"}
        threading.Thread(target=self._do_prepare, args=(video_id, st), daemon=True).start()
        return dict(st)

    def prepare_status(self, video_id: str) -> dict:
        return dict(self._prep.get(video_id) or {"state": "idle", "pct": 0.0, "detail": ""})

    def _do_prepare(self, video_id: str, st: dict) -> None:
        try:
            path = self.videos.ensure_proxy(video_id)
            st["detail"] = "sending to the GPU"
            self.tracker.prepare(video_id, str(path), lambda p: st.__setitem__("pct", round(p, 3)))
            st.update(state="ready", pct=1.0, detail="")
        except Exception as e:  # noqa: BLE001 - surfaced to the user through the status
            st.update(state="error", detail=str(e)[:200] or type(e).__name__)

    # ------------------------------------------------------------------ the click
    def track(self, video_id: str, frame: int, x: float, y: float, prompt: str | None = None) -> Iterator[dict]:
        """Validates now (so bad requests fail fast as HTTP errors), then returns an event generator."""
        v = self.videos.get(video_id)
        if v.frames is None:
            raise InvalidInput("video is not ready")
        if not 0 <= frame < v.frames:
            raise InvalidInput("frame out of range")
        if not (0 <= x <= v.width and 0 <= y <= v.height):
            raise InvalidInput("point outside the video")
        if not self.tracker.configured:
            raise TrackerUnavailable(self.tracker.status().detail)
        max_frames = max(0, min(round(self.max_seconds * v.fps), v.frames - 1 - frame))
        return self._run(v, frame, x, y, (prompt or "").strip() or None, max_frames)

    def _run(self, v, frame: int, x: float, y: float, prompt: str | None, max_frames: int) -> Iterator[dict]:
        stream = None
        try:
            yield {"stage": "starting"}
            self.prepare(v.id)                                     # upload runs in the background while we ask the AI
            prompts, described, box = ([prompt] if prompt else []), False, None
            if not prompts and self.describer.available:
                yield {"stage": "describing"}
                image = self.processor.extract_preview_jpeg(self.videos.media_path(v.id, "video"), (frame + 0.5) / v.fps, mark=(x, y))
                desc = self.describer.describe(image, x, y, v.width, v.height)
                prompts, described, box = desc.names, True, desc.box
            yield {"prompt": prompts[0] if prompts else "", "prompts": prompts, "described": described, "box": box}
            yield from self._await_prepared(v.id)
            yield {"stage": "finding"}
            stream = self.tracker.track(TrackRequest(
                video_id=v.id, video_path=str(self.videos.ensure_proxy(v.id)), frame=frame, x=x, y=y, width=v.width,
                height=v.height, fps=v.fps, max_frames=max_frames, prompts=prompts, box=box))
            first = None
            for item in stream:                                    # notes while searching, then the first real box
                if isinstance(item, TrackNote):
                    yield {"stage": "finding", "detail": item.text}
                    continue
                first = item
                break
            if first is None:
                raise NothingFound(f"No {' / '.join(repr(p) for p in prompts) or 'object'} found at that point. "
                                   "Type another word in the Magic click box or draw the box by hand.")
            if self.activity:
                self.activity.record("sam_track", v.id, v.name, {"prompt": prompts[0] if prompts else "", "described": described, "frame": frame})
            while first is not None:                               # one pass per track; a restart means "a longer one was found"
                restart: list[TrackRestart] = []
                smoother = TrackSmoother(v.fps, self.smoothing)                   # no sudden jumps ever reach the user
                for tb in smoother.smooth(self._bounded(first, self._until_restart(stream, restart), max_frames + 1, frame)):
                    yield asdict(tb)
                if not restart:
                    break
                yield {"restart": True, "prompt": restart[0].prompt}
                first = next(stream, None)
        except DomainError as e:
            yield {"error": str(e), "kind": next((k for t, k in _KINDS.items() if isinstance(e, t)), "error")}
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()

    def _await_prepared(self, video_id: str) -> Iterator[dict]:
        last, quiet = None, time.monotonic()
        while True:
            st = self.prepare_status(video_id)
            if st["state"] == "ready":
                return
            if st["state"] == "error":
                raise UpstreamError(f"Could not send the video to the GPU: {st['detail']}")
            if st["state"] == "idle":
                self.prepare(video_id)
            snap = (st["detail"], round(st["pct"], 2))
            if snap != last:
                last, quiet = snap, time.monotonic()
                yield {"stage": "uploading", "pct": st["pct"], "detail": st["detail"]}
            elif time.monotonic() - quiet > 5:                     # heartbeat: keep the connection alive
                quiet = time.monotonic()
                yield {"ping": 1}
            time.sleep(0.25)

    @staticmethod
    def _until_restart(stream, seen: list):
        """Boxes up to the tracker's restart marker (which is recorded in `seen`), so the next track starts clean."""
        for item in stream:
            if isinstance(item, TrackRestart):
                seen.append(item)
                return
            if not isinstance(item, TrackNote):               # search notes after the first box are not boxes
                yield item

    @staticmethod
    def _bounded(first: TrackedBox, rest: Iterator[TrackedBox], limit: int, start: int):
        n = 1
        yield first
        for tb in rest:
            if n >= limit or tb.frame <= start:
                break
            n += 1
            yield tb
