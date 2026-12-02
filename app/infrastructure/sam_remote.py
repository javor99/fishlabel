from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

import httpx

from ..domain.errors import NothingFound, TrackerUnavailable, UpstreamError
from ..domain.models import TrackedBox, TrackerStatus, TrackNote, TrackRequest, TrackRestart
from ..domain.ports import ObjectTracker, SimilaritySearcher


class NullTracker(ObjectTracker):
    """Used when no worker is configured: the UI hides the feature."""
    configured = False

    def status(self) -> TrackerStatus:
        return TrackerStatus(False, detail="Set FISHLABEL_SAM_URL to a running sam_worker to enable SAM assist")

    def track(self, request: TrackRequest) -> Iterator[TrackedBox]:
        raise TrackerUnavailable(self.status().detail)


class RemoteSamTracker(ObjectTracker):
    """Talks to a `sam_worker` (the process that owns the GPU + SAM 3.1 weights) over HTTP."""

    def __init__(self, base_url: str, token: str | None = None, client_factory=httpx.Client):
        self.base = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = lambda **kw: client_factory(base_url=self.base, headers=headers, **kw)

    def status(self) -> TrackerStatus:
        try:
            with self._client(timeout=2.0) as c:
                d = c.get("/health").json()
            if "model" not in d:
                return TrackerStatus(False, detail="SAM worker rejected the token (check FISHLABEL_SAM_TOKEN)")
            return TrackerStatus(True, d.get("model"), d.get("device"))
        except Exception as e:  # noqa: BLE001
            return TrackerStatus(False, detail=f"SAM worker unreachable at {self.base}: {type(e).__name__}")

    def prepare(self, video_id: str, video_path: str, on_progress=None) -> None:
        """Upload the (light) video once; the worker caches it. Reports 0..1 progress."""
        try:
            with self._client(timeout=httpx.Timeout(1800, connect=5)) as c:
                if c.head(f"/videos/{video_id}").status_code == 200:
                    if on_progress:
                        on_progress(1.0)
                    return
                total = max(1, Path(video_path).stat().st_size)

                def chunks():
                    sent = 0
                    with open(video_path, "rb") as f:
                        while chunk := f.read(256 * 1024):
                            sent += len(chunk)
                            if on_progress:
                                on_progress(min(1.0, sent / total))
                            yield chunk
                c.put(f"/videos/{video_id}", content=chunks(), headers={"Content-Length": str(total)}).raise_for_status()
        except httpx.TransportError as e:
            raise TrackerUnavailable(f"SAM worker unreachable: {type(e).__name__}") from e
        except httpx.HTTPStatusError as e:
            raise UpstreamError(f"SAM worker rejected the upload ({e.response.status_code})") from e

    def track(self, request: TrackRequest) -> Iterator[TrackedBox | TrackNote]:
        body = {"video_id": request.video_id, "frame": request.frame, "x": request.x, "y": request.y,
                "width": request.width, "height": request.height, "fps": request.fps, "max_frames": request.max_frames,
                "prompt": request.prompt, "prompts": request.prompts, "box": list(request.box) if request.box else None}
        try:
            with self._client(timeout=httpx.Timeout(900, connect=5)) as c:
                self.prepare(request.video_id, request.video_path)          # no-op if already cached on the worker
                with c.stream("POST", "/track", json=body) as r:
                    if r.status_code != 200:
                        raise UpstreamError(f"SAM worker returned {r.status_code}: {r.read()[:200]!r}")
                    for line in r.iter_lines():
                        if not line.strip():
                            continue
                        d = json.loads(line)
                        if "note" in d:
                            yield TrackNote(d["note"])
                            continue
                        if d.get("restart"):
                            yield TrackRestart(d.get("prompt"))
                            continue
                        if "error" in d:
                            raise (NothingFound if d.get("kind") == "nothing_found" else UpstreamError)(d["error"])
                        yield TrackedBox(frame=d["frame"], x=d["x"], y=d["y"], w=d["w"], h=d["h"],
                                         score=d.get("score"), end=bool(d.get("end")))
        except httpx.TransportError as e:
            raise TrackerUnavailable(f"SAM worker unreachable: {type(e).__name__}") from e


class NullSearcher(SimilaritySearcher):
    configured = False

    def start(self, spec):
        raise TrackerUnavailable("Set FISHLABEL_SAM_URL to a running sam_worker to enable similarity search")

    def poll(self, remote_id, since):
        raise TrackerUnavailable("similarity search is not configured")

    def cancel(self, remote_id):
        pass


class RemoteSimilaritySearcher(SimilaritySearcher):
    """The whole-video scan runs on the GPU worker; this only starts it, polls it and cancels it."""

    def __init__(self, base_url: str, token: str | None = None, client_factory=httpx.Client):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = lambda **kw: client_factory(base_url=base_url.rstrip("/"), headers=headers, timeout=30.0, **kw)

    def _call(self, method: str, path: str, **kw):
        try:
            with self._client() as c:
                r = c.request(method, path, **kw)
        except httpx.TransportError as e:
            raise TrackerUnavailable(f"SAM worker unreachable: {type(e).__name__}") from e
        if r.status_code == 404:
            raise UpstreamError("the worker no longer knows this scan (it was restarted)")
        if r.status_code != 200:
            raise UpstreamError(f"SAM worker returned {r.status_code}: {r.text[:160]}")
        return r.json()

    def start(self, spec: dict) -> str:
        return self._call("POST", "/scans", json=spec)["scan_id"]

    def poll(self, remote_id: str, since: int) -> dict:
        return self._call("GET", f"/scans/{remote_id}", params={"since": since})

    def cancel(self, remote_id: str) -> None:
        try:
            self._call("DELETE", f"/scans/{remote_id}")
        except Exception:  # noqa: BLE001 - best effort
            pass
