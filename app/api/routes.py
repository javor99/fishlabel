from fastapi import APIRouter, BackgroundTasks, Depends, Request
import json
from dataclasses import asdict

from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ..container import Container
from ..domain.errors import Forbidden
from ..domain.models import Actor, Box, Label
from .deps import container, get_actor, require_admin

router = APIRouter(dependencies=[Depends(get_actor)])        # everything below needs a signed-in user


class ProgressBody(BaseModel):
    frame: int | None = Field(default=None, ge=0)


class RenameBody(BaseModel):
    name: str = Field(min_length=1)


# ---- videos
@router.post("/api/videos")
async def upload(request: Request, bg: BackgroundTasks, name: str = "video", actor: Actor = Depends(get_actor),
                 c: Container = Depends(container)):
    """Raw-body upload: the browser streams the File, so large videos never sit in memory."""
    video = await c.video_service.ingest(name, request.stream(), owner_id=actor.user_id)
    bg.add_task(c.video_service.process, video.id)
    return {"id": video.id}


@router.get("/api/videos")
def list_videos(c: Container = Depends(container)):
    return [s.to_dict() for s in c.video_service.list_summaries()]


@router.get("/api/videos/{vid}")
def get_video(vid: str, c: Container = Depends(container)):
    return c.video_service.get(vid).to_dict()


def _own_or_admin(c: Container, vid: str, actor: Actor) -> None:
    """Members may change only videos they uploaded; admins may change any (older videos without an owner: admin only)."""
    if not actor.is_admin and c.video_service.get(vid).created_by != actor.user_id:
        raise Forbidden("Only the person who uploaded this video (or an admin) can do that")


@router.patch("/api/videos/{vid}")
def rename(vid: str, body: RenameBody, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    _own_or_admin(c, vid, actor)
    return c.video_service.rename(vid, body.name).to_dict()


@router.patch("/api/videos/{vid}/progress")
def progress(vid: str, body: ProgressBody, c: Container = Depends(container)):
    """Remember the last frame / open time so the user can continue from any browser."""
    v = c.video_service.touch_progress(vid, body.frame)
    return {"last_frame": v.last_frame, "last_opened": v.last_opened}


@router.get("/api/activity")
def activity(limit: int = 40, c: Container = Depends(container)):
    return c.activity.recent(max(1, min(limit, 200)))


@router.delete("/api/videos/{vid}")
def delete(vid: str, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    _own_or_admin(c, vid, actor)
    c.video_service.delete(vid)
    return {"ok": True}


@router.get("/media/{vid}/video.mp4")
def media_video(vid: str, c: Container = Depends(container)):
    return FileResponse(c.video_service.media_path(vid, "video"), media_type="video/mp4")  # Range supported


@router.get("/media/{vid}/thumb.jpg")
def media_thumb(vid: str, c: Container = Depends(container)):
    return FileResponse(c.video_service.media_path(vid, "thumb"), media_type="image/jpeg",
                        headers={"Cache-Control": "max-age=3600"})


# ---- annotations & labels
@router.get("/api/videos/{vid}/annotations")
def get_annotations(vid: str, c: Container = Depends(container)):
    return [b.model_dump(exclude_none=True) for b in c.annotation_service.get(vid)]


@router.put("/api/videos/{vid}/annotations")
def put_annotations(vid: str, boxes: list[Box], c: Container = Depends(container)):
    return {"ok": True, "n": c.annotation_service.replace(vid, boxes)}


@router.get("/api/labels")
def get_labels(c: Container = Depends(container)):
    return c.label_service.list()


class LabelNameBody(BaseModel):
    name: str = Field(min_length=1)


class LabelRenameBody(BaseModel):
    old: str = Field(min_length=1)
    new: str = Field(min_length=1)


@router.get("/api/labels/usage")
def labels_usage(c: Container = Depends(container)):
    """{species: {boxes, videos}} so the UI can say what deleting a species will remove."""
    return c.label_service.usage()


@router.post("/api/labels/delete")
def labels_delete(body: LabelNameBody, _: Actor = Depends(require_admin), c: Container = Depends(container)):
    """Delete a species and every box of that species in every video."""
    return c.label_service.delete(body.name)


@router.post("/api/labels/rename")
def labels_rename(body: LabelRenameBody, _: Actor = Depends(require_admin), c: Container = Depends(container)):
    return c.label_service.rename(body.old, body.new)


@router.put("/api/labels")
def put_labels(labels: list[Label], actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Anyone may add, recolour and reorder species; removing one (which orphans its boxes) is an admin action."""
    if not actor.is_admin:
        keep = {l.name for l in labels}
        if any(l.name not in keep for l in c.label_service.list()):
            raise Forbidden("Only an admin can remove species")
    return c.label_service.replace(labels)


# ---- export
@router.get("/api/videos/{vid}/export.{fmt}")
def export(vid: str, fmt: str, c: Container = Depends(container)):
    r = c.export_service.export(vid, fmt)
    return Response(r.content, media_type=r.media_type,
                    headers={"Content-Disposition": f'attachment; filename="{r.filename}"'})


# ---- assisted tracking (SAM)
class ClickBody(BaseModel):
    frame: int = Field(ge=0)
    x: float
    y: float
    prompt: str | None = Field(default=None, max_length=80)


@router.get("/api/assist/status")
def assist_status(c: Container = Depends(container)):
    return c.assist_service.status()


@router.post("/api/videos/{vid}/assist/prepare")
def assist_prepare(vid: str, c: Container = Depends(container)):
    """Start (idempotent) making + uploading the light copy of the video to the GPU worker."""
    return c.assist_service.prepare(vid)


@router.get("/api/videos/{vid}/assist/prepare")
def assist_prepare_status(vid: str, c: Container = Depends(container)):
    return c.assist_service.prepare_status(vid)


@router.post("/api/videos/{vid}/assist/track")
def assist_track(vid: str, body: ClickBody, c: Container = Depends(container)):
    """NDJSON event stream: {"stage":..}, {"prompt":..}, then one box per frame; failures as {"error":..}.
    Starts sending immediately so slow steps never leave the connection silent."""
    events = c.assist_service.track(vid, body.frame, body.x, body.y, body.prompt)   # bad requests raise before streaming

    def lines():
        try:
            for ev in events:
                yield json.dumps(ev) + "\n"
        finally:
            events.close()

    return StreamingResponse(lines(), media_type="application/x-ndjson")


# ---- find similar (whole-video search)
class SimilarBody(BaseModel):
    track: int
    interval_s: float = Field(default=2.0, ge=0.5, le=60)
    prompts: list[str] | None = None
    ref_from_s: float | None = Field(default=None, ge=0)
    ref_to_s: float | None = Field(default=None, ge=0)


class FeedbackBody(BaseModel):
    start: float
    verdict: str | None = None


@router.post("/api/videos/{vid}/similar")
def similar_start(vid: str, body: SimilarBody, c: Container = Depends(container)):
    s = c.similar_service.start(vid, body.track, body.interval_s, body.prompts, body.ref_from_s, body.ref_to_s)
    return {"id": s.id, "state": s.state}


@router.get("/api/videos/{vid}/similar")
def similar_list(vid: str, c: Container = Depends(container)):
    return c.similar_service.list(vid)


@router.get("/api/similar/{sid}")
def similar_results(sid: str, threshold: float | None = None, include_reference: bool = False, c: Container = Depends(container)):
    return c.similar_service.results(sid, threshold, include_reference)


@router.delete("/api/similar/{sid}")
def similar_delete(sid: str, c: Container = Depends(container)):
    c.similar_service.delete(sid)
    return {"ok": True}


@router.post("/api/similar/{sid}/feedback")
def similar_feedback(sid: str, body: FeedbackBody, c: Container = Depends(container)):
    c.similar_service.feedback(sid, body.start, body.verdict)
    return {"ok": True}
