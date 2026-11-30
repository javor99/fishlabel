from fastapi import APIRouter, Depends, Header, Request
import json
from dataclasses import asdict

from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ..container import Container
from ..domain.errors import Forbidden, Locked, TooLarge
from ..domain.models import Actor, Box, Label
from .deps import container, get_actor, own_video, require_admin

# everything below needs a signed-in user, and anything about one video needs that video's owner (or an admin)
router = APIRouter(dependencies=[Depends(get_actor), Depends(own_video)])


class ProgressBody(BaseModel):
    frame: int | None = Field(default=None, ge=0)


class RenameBody(BaseModel):
    name: str = Field(min_length=1)


# ---- videos
@router.post("/api/videos")
async def upload(request: Request, name: str = "video", actor: Actor = Depends(get_actor),
                 c: Container = Depends(container)):
    """Raw-body upload: the browser streams the File, so large videos never sit in memory."""
    if int(request.headers.get("content-length") or 0) > c.settings.max_upload_bytes:
        raise TooLarge(f"Upload is larger than the {c.settings.max_upload_bytes / 1024 ** 3:.0f} GB limit")
    video = await c.video_service.ingest(name, request.stream(), owner_id=actor.user_id)
    c.jobs.submit(c.video_service.process, video.id)             # bounded pool: at most FISHLABEL_MAX_JOBS conversions at once
    return {"id": video.id}


@router.get("/api/videos")
def list_videos(actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    locks = c.lock_service.active()
    owners = {u.id: u.name for u in c.auth_service.list_users()} if actor.is_admin else {}
    out = []
    for s in c.video_service.list_summaries(actor):
        d, lock = s.to_dict(), locks.get(s.video.id)
        if actor.is_admin:
            d["owner"] = owners.get(s.video.created_by)                 # admins see whose video it is
        d["editing_by"] = lock.user_name if lock else None             # who has it open for editing right now
        d["editing_me"] = c.lock_service.is_mine(lock, actor.session_id)
        out.append(d)
    return out


@router.get("/api/videos/{vid}")
def get_video(vid: str, c: Container = Depends(container)):
    return c.video_service.for_user(c.video_service.get(vid)).to_dict()


# ---- edit locks: one editor per video at a time; everyone else opens it read-only
class LockBody(BaseModel):
    tab: str = Field(default="", max_length=64)


@router.post("/api/videos/{vid}/lock")
def lock_acquire(vid: str, body: LockBody, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    c.video_service.get(vid)
    lock = c.lock_service.acquire(vid, actor, body.tab)
    return {"token": lock.token, "heartbeat_s": c.lock_service.ttl / 3, "ttl_s": c.lock_service.ttl}


@router.put("/api/videos/{vid}/lock")
def lock_heartbeat(vid: str, x_lock_token: str | None = Header(default=None), c: Container = Depends(container)):
    c.lock_service.heartbeat(vid, x_lock_token)
    return {"ok": True}


@router.delete("/api/videos/{vid}/lock")
def lock_release(vid: str, x_lock_token: str | None = Header(default=None), c: Container = Depends(container)):
    c.lock_service.release(vid, x_lock_token)
    return {"ok": True}


@router.get("/api/videos/{vid}/lock")
def lock_status(vid: str, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    lock = c.lock_service.holder(vid)
    return {"holder": lock.user_name if lock else None, "mine": c.lock_service.is_mine(lock, actor.session_id)}


@router.post("/api/videos/{vid}/lock/force")
def lock_force(vid: str, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Take the video over from whoever has it open: allowed for admins and for the same account (your own other tab,
    browser or device). Their next save is refused and their editor turns read-only."""
    holder = c.lock_service.holder(vid)
    if holder and not (actor.is_admin or holder.user_id == actor.user_id):
        raise Forbidden("Only an admin, or the person editing, can take this over")
    c.lock_service.force(vid)
    return {"ok": True}


def _block_if_others_editing(c: Container, actor: Actor, vid: str | None = None, scope: set | None = None) -> None:
    """Bulk changes (delete a video, rename/delete a species) must not pull the rug from under an editor of an affected video."""
    others = [l for l in c.lock_service.held_by_others(actor.session_id)
              if (vid is None or l.video_id == vid) and (scope is None or l.video_id in scope)]
    if others:
        raise Locked(f"{others[0].user_name} is editing right now - try again when they've finished", others[0].user_name)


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
def activity(limit: int = 40, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Your own history (admins see everyone's)."""
    return c.activity.recent(max(1, min(limit, 200)), None if actor.is_admin else actor.name)


@router.delete("/api/videos/{vid}")
def delete(vid: str, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    _own_or_admin(c, vid, actor)
    _block_if_others_editing(c, actor, vid)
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
def put_annotations(vid: str, boxes: list[Box], actor: Actor = Depends(get_actor), x_lock_token: str | None = Header(default=None),
                    c: Container = Depends(container)):
    """Whole-list replace, so only the current editor may do it (the lock token proves it). Auth-off (local) mode skips it."""
    if c.settings.auth_enabled:
        c.lock_service.require(vid, x_lock_token)
    return {"ok": True, "n": c.annotation_service.replace(vid, boxes)}


@router.get("/api/labels")
def get_labels(actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Your own species list."""
    return c.label_service.list(actor.user_id)


class LabelNameBody(BaseModel):
    name: str = Field(min_length=1)


class LabelRenameBody(BaseModel):
    old: str = Field(min_length=1)
    new: str = Field(min_length=1)


@router.get("/api/labels/usage")
def labels_usage(actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """{species: {boxes, videos, seconds}} over YOUR videos, so the UI can say what deleting a species will remove."""
    return c.label_service.usage(c.video_service.owned_ids(actor))


@router.post("/api/labels/delete")
def labels_delete(body: LabelNameBody, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Delete one of your species and every box of it in your own videos."""
    scope = c.video_service.owned_ids(actor)
    _block_if_others_editing(c, actor, scope=scope)
    return c.label_service.delete(body.name, actor.user_id, scope)


@router.post("/api/labels/rename")
def labels_rename(body: LabelRenameBody, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    scope = c.video_service.owned_ids(actor)
    _block_if_others_editing(c, actor, scope=scope)
    return c.label_service.rename(body.old, body.new, actor.user_id, scope)


@router.put("/api/labels")
def put_labels(labels: list[Label], actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    """Add, recolour, reorder or remove species in your own list."""
    return c.label_service.replace(labels, actor.user_id)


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
