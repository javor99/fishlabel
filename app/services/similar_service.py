from __future__ import annotations

import threading
import time
import uuid

from ..domain.errors import InvalidInput, NotFound, TrackerUnavailable, UpstreamError
from ..domain.models import SimilarScan
from ..domain.ports import ScanRepository, SimilaritySearcher
from .annotation_service import AnnotationService
from .assist_service import AssistService
from .scenes import auto_threshold, build_scenes, total_screen_time
from .video_service import VideoService

MAX_REFERENCES, MIN_REF_SIDE = 12, 10


BROAD_PROMPTS = ("sea creature", "animal")


def broad_prompts(label: str) -> list[str]:
    """What SAM is asked to propose when scanning: the species' own name (if it is a real one), then broad words, so a
    candidate is found even where SAM does not know the exact name. Everything proposed is then compared with the
    reference by appearance, so a wider net only costs time, not precision."""
    import re
    stem = re.sub(r"\(.*?\)", " ", label or "").strip().lower()
    names = [stem] if stem and stem not in ("fish", "unidentified", *BROAD_PROMPTS) else []
    return [*names, *BROAD_PROMPTS]


def verdict_key(t: float) -> str:
    """One accept/reject per proposed object, identified by its time in the video."""
    return f"{t:.2f}"


class SimilarService:
    """Find more of what you tracked, across the whole video. The heavy lifting runs on the GPU worker; this service
    prepares the video, starts the scan, keeps polling it in the background (so closing the browser doesn't stop it),
    stores the raw hits and derives scenes (with on-screen durations) on demand."""

    def __init__(self, videos: VideoService, annotations: AnnotationService, assist: AssistService,
                 searcher: SimilaritySearcher, repo: ScanRepository, activity=None, poll_seconds: float = 1.5):
        self.videos, self.annotations, self.assist, self.searcher = videos, annotations, assist, searcher
        self.repo, self.activity, self.poll_seconds = repo, activity, poll_seconds
        self._cancelled: set[str] = set()
        self._cancel_lock = threading.Lock()

    # ------------------------------------------------------------------ start / lifecycle
    def start(self, video_id: str, track: int, interval_s: float = 2.0, prompts: list[str] | None = None,
              ref_from_s: float | None = None, ref_to_s: float | None = None) -> SimilarScan:
        if not self.searcher.configured:
            raise TrackerUnavailable("Similarity search needs the SAM worker (set FISHLABEL_SAM_URL)")
        v = self.videos.get(video_id)
        if v.frames is None:
            raise InvalidInput("video is not ready")
        if not 0.5 <= interval_s <= 60:
            raise InvalidInput("interval_s must be between 0.5 and 60")
        boxes = sorted((b for b in self.annotations.get(video_id) if b.track == track), key=lambda b: b.frame)
        if ref_from_s is not None or ref_to_s is not None:                  # learn from only part of the track
            lo, hi = ref_from_s or 0.0, ref_to_s if ref_to_s is not None else float("inf")
            boxes = [b for b in boxes if lo <= b.frame / v.fps < hi]
        usable = [b for b in boxes if min(b.w, b.h) >= MIN_REF_SIDE]
        if not usable:
            raise InvalidInput("that track has no boxes big enough to learn from")
        step = max(1, len(usable) // MAX_REFERENCES)
        picked = usable[::step][:MAX_REFERENCES]
        scan = SimilarScan(id=uuid.uuid4().hex[:10], video_id=video_id, track=track, label=boxes[0].label, created=time.time(),
                           reference=[{"frame": b.frame, "box": [b.x, b.y, b.w, b.h]} for b in picked],
                           reference_range=(boxes[0].frame / v.fps, (boxes[-1].frame + 1) / v.fps),
                           params={"interval_s": interval_s, "prompts": prompts or broad_prompts(boxes[0].label)})
        scan.progress["total_s"] = round(v.duration or 0, 1)
        self.repo.save(scan)
        threading.Thread(target=self._run, args=(scan.id,), daemon=True).start()
        return scan

    def resume(self) -> None:
        """After a restart: keep following scans that were running on the worker; give up on ones still preparing."""
        for s in self.repo.active():
            if s.state == "running" and s.remote_id:
                threading.Thread(target=self._follow, args=(s.id,), daemon=True).start()
            else:
                self._fail(s, "interrupted by a restart - start the search again")

    def _run(self, scan_id: str) -> None:
        scan = self.repo.get(scan_id)
        try:
            v = self.videos.get(scan.video_id)
            self.assist.prepare(scan.video_id)
            deadline = time.time() + 6 * 3600
            while True:                                            # wait for the light copy to be on the GPU machine
                st = self.assist.prepare_status(scan.video_id)
                if st["state"] == "ready":
                    break
                if st["state"] == "error":
                    raise UpstreamError(f"Could not send the video to the GPU: {st['detail']}")
                scan.stage = f"{st['detail'] or 'preparing'}" + (f" {round(100 * st['pct'])}%" if st["pct"] else "")
                self.repo.save(scan)
                if time.time() > deadline or self._is_cancelled(scan.id):
                    raise UpstreamError("preparing the video took too long")
                time.sleep(1)
            scan = self.repo.get(scan_id)
            scan.remote_id = self.searcher.start({"video_id": scan.video_id, "width": v.width, "height": v.height, "fps": v.fps,
                                                  "duration": v.duration, "references": scan.reference, "prompts": scan.params["prompts"],
                                                  "interval_s": scan.params["interval_s"]})
            scan.state, scan.stage = "running", "scanning the video"
            self.repo.save(scan)
            self._follow(scan_id)
        except Exception as e:  # noqa: BLE001
            self._fail(self.repo.get(scan_id) or scan, str(e) or type(e).__name__)

    def _follow(self, scan_id: str) -> None:
        try:
            while True:
                scan = self.repo.get(scan_id)
                if scan is None or scan.state not in ("running",):
                    return
                data = self.searcher.poll(scan.remote_id, scan.cursor)
                scan.candidates += data["candidates"]
                scan.cursor, scan.progress = data["next"], data["progress"]
                scan.thresholds = data.get("thresholds") or scan.thresholds
                if data["state"] in ("done", "error", "cancelled"):
                    scan.state, scan.error, scan.finished = data["state"], data.get("error"), time.time()
                    scan.stage = {"done": "finished", "cancelled": "cancelled", "error": "failed"}[data["state"]]
                self.repo.save(scan)
                if scan.state == "done":
                    self._log_done(scan)
                if scan.state != "running":
                    return
                time.sleep(self.poll_seconds)
        except Exception as e:  # noqa: BLE001
            self._fail(self.repo.get(scan_id), str(e) or type(e).__name__)

    def _fail(self, scan, message: str) -> None:
        if scan is None:
            return
        scan.state = "cancelled" if self._is_cancelled(scan.id) else "error"
        scan.error, scan.finished = None if scan.state == "cancelled" else message, time.time()
        self.repo.save(scan)

    def _log_done(self, scan: SimilarScan) -> None:
        if not self.activity:
            return
        v = self.videos.get(scan.video_id)
        r = self.results(scan.id)
        self.activity.record("similar_search", v.id, v.name, {"label": scan.label, "scenes": len(r["scenes"]),
                                                              "seconds": r["screen_time_s"]})

    # ------------------------------------------------------------------ read side
    def get(self, scan_id: str) -> SimilarScan:
        scan = self.repo.get(scan_id)
        if not scan:
            raise NotFound(f"scan {scan_id} not found")
        return scan

    def list(self, video_id: str) -> list[dict]:
        out = []
        for s in self.repo.list_for_video(video_id):
            r = self.results(s.id)
            out.append({"id": s.id, "track": s.track, "label": s.label, "state": s.state, "stage": s.stage, "error": s.error,
                        "progress": s.progress, "created": s.created, "scenes": len(r["scenes"]), "screen_time_s": r["screen_time_s"],
                        "interval_s": s.params.get("interval_s")})
        return out

    def results(self, scan_id: str, threshold: float | None = None, include_reference: bool = False) -> dict:
        scan = self.get(scan_id)
        v = self.videos.get(scan.video_id)
        th = scan.thresholds or {}
        auto = threshold is None and bool(th.get("low_confidence"))
        if threshold is not None:
            used = float(threshold)
        elif auto:                                                  # calibration not confident: show the best guesses
            used = max(auto_threshold(scan.candidates, scan.params.get("interval_s", 2.0), v.duration or 0.0,
                                      scan.reference_range, floor=th.get("floor", 0.0)), th.get("floor", 0.0))
        else:
            used = th.get("default", 0.6)
        scenes = build_scenes(scan.candidates, used, scan.params.get("interval_s", 2.0), v.duration or 0.0, scan.reference_range)
        shown = [s for s in scenes if include_reference or not s.is_reference]
        base = th.get("default", 0.6) if not th.get("low_confidence") else max(
            auto_threshold(scan.candidates, scan.params.get("interval_s", 2.0), v.duration or 0.0, scan.reference_range,
                           floor=th.get("floor", 0.0)), th.get("floor", 0.0))
        presets = {}                                                 # strict / balanced / loose, each with how many scenes it gives
        for name, t in (("strict", min(0.99, base + 0.08)), ("balanced", base), ("loose", max(th.get("floor", 0.0), base - 0.08))):
            n = sum(1 for s in build_scenes(scan.candidates, t, scan.params.get("interval_s", 2.0), v.duration or 0.0, scan.reference_range)
                    if include_reference or not s.is_reference)
            k = len(self._proposals(scan, t, v, include_reference))
            presets[name] = {"threshold": round(t, 4), "scenes": n, "proposals": k}
        items = []
        for s in shown:
            d = s.to_dict()                                          # stretches of video where matches were found (timeline highlight)
            d["frame"] = round(s.best["t"] * v.fps)
            items.append(d)
        proposals = self._proposals(scan, used, v, include_reference)
        return {"scan": {"id": scan.id, "video_id": scan.video_id, "track": scan.track, "label": scan.label, "state": scan.state,
                         "stage": scan.stage, "error": scan.error, "progress": scan.progress, "created": scan.created,
                         "interval_s": scan.params.get("interval_s"), "reference_range": list(scan.reference_range),
                         "references": len(scan.reference)},
                "thresholds": th, "threshold": used, "auto_threshold": auto, "presets": presets, "scenes": items, "proposals": proposals,
                "screen_time_s": total_screen_time(scenes, include_reference), "video_duration_s": v.duration,
                "reference_screen_time_s": round(sum(s.duration for s in scenes if s.is_reference), 2)}

    def _proposals(self, scan: SimilarScan, threshold: float, v, include_reference: bool = False) -> list[dict]:
        """Every proposed object, one by one (time + box + how alike), in video order: what the user goes through and accepts
        or rejects. Objects on the track the search started from are not proposals. Shaped like a one-moment scene so the
        client can treat them uniformly (start == end == t)."""
        interval = scan.params.get("interval_s", 2.0)
        scenes = build_scenes(scan.candidates, threshold, interval, v.duration or 0.0, scan.reference_range)
        spans = [(s.start, s.end) for s in scenes if include_reference or not s.is_reference]
        out = []
        for c in sorted(scan.candidates, key=lambda c: c["t"]):
            if c["score"] < threshold or not any(a <= c["t"] <= b for a, b in spans):
                continue
            m = {"t": c["t"], "box": c["box"], "score": c["score"]}
            out.append({"start": c["t"], "end": c["t"], "t": c["t"], "box": c["box"], "score": c["score"], "duration": 0,
                        "best": {**m, "thumb": c.get("thumb")}, "moments": [m], "frame": round(c["t"] * v.fps),
                        "verdict": scan.verdicts.get(verdict_key(c["t"]))})
        return out

    # ------------------------------------------------------------------ actions
    def _is_cancelled(self, scan_id: str) -> bool:
        with self._cancel_lock:
            return scan_id in self._cancelled

    def cancel(self, scan_id: str) -> None:
        scan = self.get(scan_id)
        with self._cancel_lock:
            self._cancelled.add(scan_id)
        if scan.remote_id and scan.state == "running":
            self.searcher.cancel(scan.remote_id)
        if scan.state in ("preparing", "running"):
            scan.state, scan.stage, scan.finished = "cancelled", "cancelled", time.time()
            self.repo.save(scan)

    def delete(self, scan_id: str) -> None:
        self.cancel(scan_id)
        self.repo.delete(scan_id)

    def feedback(self, scan_id: str, start: float, verdict: str | None) -> None:
        if verdict not in (None, "accept", "reject"):
            raise InvalidInput("verdict must be accept, reject or null")
        scan = self.get(scan_id)
        key = verdict_key(start)
        if verdict is None:
            scan.verdicts.pop(key, None)
        else:
            scan.verdicts[key] = verdict
        self.repo.save(scan)
