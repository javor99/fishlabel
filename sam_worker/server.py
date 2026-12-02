"""HTTP front of the worker. One GPU => one tracking job at a time (others queue)."""
from __future__ import annotations

import hmac
import json
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from .clip import extract_clip
import uuid

from .engines import Engine
from .similar import DinoBioEmbedder, FfmpegFrameSource, ScanParams, ScanRunner


class TrackBody(BaseModel):
    video_id: str
    frame: int
    x: float
    y: float
    width: int
    height: int
    fps: float
    max_frames: int
    prompt: str | None = None
    prompts: list[str] | None = None
    box: list[float] | None = None


class ScanBody(BaseModel):
    video_id: str
    width: int
    height: int
    fps: float
    duration: float
    references: list[dict]
    prompts: list[str] | None = None
    interval_s: float = 2.0
    start_s: float = 0.0
    end_s: float | None = None


def create_worker_app(engine: Engine, cache_dir: Path, clip_factory=extract_clip, token: str | None = None,
                      scan_factory=None, embedder=None) -> FastAPI:
    cache_dir.mkdir(parents=True, exist_ok=True)
    app, gpu = FastAPI(title="FishLabel SAM worker"), threading.Lock()

    if token:                                           # shared secret: the proxy URL is otherwise public
        @app.middleware("http")
        async def require_token(request: Request, call_next):
            if not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {token}"):
                return Response("unauthorized", status_code=401)
            return await call_next(request)

    def video_path(vid: str) -> Path:
        if not vid.isalnum():
            raise HTTPException(400, "bad video id")
        return cache_dir / f"{vid}.mp4"

    @app.get("/health")
    def health():
        return {"ok": True, "model": engine.name, "device": engine.device}

    @app.head("/videos/{vid}")
    def has_video(vid: str):
        return Response(status_code=200 if video_path(vid).exists() else 404)

    @app.put("/videos/{vid}")
    async def put_video(vid: str, request: Request):
        dest = video_path(vid)
        tmp = dest.with_suffix(".part")
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
        tmp.replace(dest)
        return {"ok": True}

    @app.post("/track")
    def track(b: TrackBody):
        src = video_path(b.video_id)
        if not src.exists():
            raise HTTPException(404, "video not uploaded")

        def lines():
            with gpu:                                   # serialise GPU use
                try:
                    with clip_factory(src, b.frame, b.max_frames, b.fps) as clip:
                        any_box = False
                        for d in engine.track(clip, b.max_frames, b.x, b.y, b.width, b.height, b.prompts or ([b.prompt] if b.prompt else None), b.box):
                            if "note" in d or d.get("restart"):          # search progress / "replace the track so far", not a box
                                yield json.dumps(d) + "\n"
                                continue
                            any_box = True
                            yield json.dumps({**d, "frame": b.frame + d["frame"]}) + "\n"
                        if not any_box:
                            yield json.dumps({"error": f"No {' / '.join(repr(p) for p in (b.prompts or [b.prompt or 'object'])) } found at that point. Type another word in the Magic click box or draw the box by hand.", "kind": "nothing_found"}) + "\n"
                except Exception as e:  # noqa: BLE001
                    yield json.dumps({"error": f"{type(e).__name__}: {e}"}) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    # ---------------------------------------------------------------- whole-video similarity scans
    scans: dict[str, ScanRunner] = {}
    shared = {"embedder": embedder}

    def make_runner(params: ScanParams) -> ScanRunner:
        if scan_factory:
            return scan_factory(params)
        shared["embedder"] = shared["embedder"] or DinoBioEmbedder()
        return ScanRunner(params, engine, shared["embedder"], FfmpegFrameSource(video_path(params.video_id), params.fps), gpu)

    @app.post("/scans")
    def start_scan(b: ScanBody):
        if not video_path(b.video_id).exists():
            raise HTTPException(404, "video not on the worker")
        if not b.references or not 0.25 <= b.interval_s <= 120:
            raise HTTPException(422, "need at least one reference box and 0.25 <= interval_s <= 120")
        params = ScanParams(video_id=b.video_id, width=b.width, height=b.height, fps=b.fps, duration=b.duration, references=b.references,
                            prompts=b.prompts or ["sea creature"], interval_s=b.interval_s, start_s=b.start_s, end_s=b.end_s)
        sid = uuid.uuid4().hex[:10]
        scans[sid] = make_runner(params).start()
        return {"scan_id": sid}

    @app.get("/scans/{sid}")
    def scan_status(sid: str, since: int = 0):
        if sid not in scans:
            raise HTTPException(404, "unknown scan (the worker may have restarted)")
        return scans[sid].snapshot(since)

    @app.delete("/scans/{sid}")
    def cancel_scan(sid: str):
        if sid in scans:
            scans[sid].cancel()
        return {"ok": True}

    return app
