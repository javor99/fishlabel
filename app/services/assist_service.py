from __future__ import annotations

import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
            # boxes are smoothed one by one (so search notes and restarts can pass through in order); a restart means
            # "a longer track was found with another name: forget the boxes so far"
            smoother, n, items, shown = TrackSmoother(v.fps, self.smoothing), 0, itertools.chain([first], stream), []
            for item in items:
                if isinstance(item, TrackNote):
                    yield {"stage": "finding", "detail": item.text}
                elif isinstance(item, TrackRestart):
                    yield {"restart": True, "prompt": item.prompt}
                    smoother, n, shown = TrackSmoother(v.fps, self.smoothing), 0, []
                else:
                    if n >= max_frames + 1 or (n > 0 and item.frame <= frame):
                        break
                    n += 1
                    shown.append(smoother.update(item))
                    yield asdict(shown[-1])
            yield from self._audit(v, shown)
        except DomainError as e:
            yield {"error": str(e), "kind": next((k for t, k in _KINDS.items() if isinstance(e, t)), "error")}
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()

    def _audit(self, v, boxes: list[TrackedBox], every_s: float = 1.5, max_checks: int = 8) -> Iterator[dict]:
        """The AI looks at the track once it is done: does it still follow the SAME kind of creature the whole way? SAM can
        slide from one animal onto another (an octopus among fish). Samples crops along the track and compares each with
        the first; if a sample (and the next one, when there is one) shows a different creature, the track is cut just
        before it: {"cut_after": frame}."""
        same = getattr(self.describer, "same_creature", None)
        if not boxes or len(boxes) < 3 or not self.describer.available or same is None:
            return
        step = max(1, round(every_s * v.fps))
        picks = boxes[step::step][:max_checks]
        if not picks:
            return
        yield {"stage": "checking", "detail": "Checking the track stays on the same creature…"}
        path = self.videos.media_path(v.id, "video")

        def crop(tb):
            return self.processor.extract_crop_jpeg(path, (tb.frame + 0.5) / v.fps, (tb.x, tb.y, tb.w, tb.h))

        def verdict(tb):
            try:
                return same(ref, crop(tb))
            except Exception:  # noqa: BLE001 - an AI hiccup must never break a track that SAM produced
                return None
        try:
            ref = crop(boxes[0])
        except Exception:  # noqa: BLE001
            return
        with ThreadPoolExecutor(4) as pool:
            res = list(pool.map(verdict, picks))
        for i, r in enumerate(res):
            if r is False and (i + 1 >= len(res) or res[i + 1] is not True):
                good = picks[i - 1].frame if i else boxes[0].frame
                yield {"cut_after": good, "reason": "it moved onto a different creature"}
                return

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
