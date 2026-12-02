"""Tracking engines. An engine turns (clip of frames, a click) into a stream of per-frame boxes."""
from __future__ import annotations

import contextlib
import inspect
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Iterator

from .decode import decode_object, pick_object_at

_END = object()
MAX_RETRIES = 2                                 # other names tried after the first track was lost early
MIN_GAIN_FRAMES = 5                             # a retry must beat the first track by this many frames to replace it
MAX_MISSES = 5                                  # consecutive frames without the object before the track is ended
GENERIC_NAMES = ("sea creature", "animal")     # tried after the AI's names; the click picks which animal
CLICK_BOX_FRACTION = 0.085                      # last resort: square of this fraction of the frame width around the click


class Engine(ABC):
    name: str
    device: str

    @abstractmethod
    def track(self, clip_dir: Path, n_frames: int, x: float, y: float, width: int, height: int,
              prompts: list[str] | None = None, box: list[float] | None = None) -> Iterator[dict]:
        """Frame 0 of the clip is the clicked frame. Yield {"frame": i, "x","y","w","h","score"[, "end": True]}.
        Yield frame 0 as soon as it is known. Yield nothing if no object is found at the click."""

    def detect(self, clip_dir: Path, n_frames: int, prompts: list[str]) -> dict:
        """Every object matching `prompts` on every frame of the clip: {frame_idx: [{"box": [x,y,w,h] normalised, "prob": p}]}.
        Used by the whole-video similarity scan. Engines that cannot do it raise."""
        raise NotImplementedError


def _arr(v):
    import numpy as np
    if v is None:
        return np.zeros(0)
    return np.asarray(v.detach().cpu().numpy() if hasattr(v, "detach") else v)


def _fa3_usable(torch) -> bool:
    """sam3 defaults to FlashAttention-3, which only runs on Hopper (compute capability >= 9, e.g. H100)
    and needs the optional `flash_attn_interface` package. On A100/4090/etc. use the standard kernels."""
    try:
        if torch.cuda.get_device_capability()[0] < 9:
            return False
        import flash_attn_interface  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _tolerate_unknown_init_kwargs(predictor):
    """Upstream sam3 quirk (checked on repo commit 8e451d5): Sam3BasePredictor.start_session always passes
    `offload_state_to_cpu`, but the multiplex model's init_state() does not accept it -> TypeError.
    Drop kwargs the model does not declare instead of patching the library."""
    model = getattr(predictor, "model", None)
    init = getattr(model, "init_state", None)
    if init is None:
        return predictor
    params = list(inspect.signature(init).parameters.values())
    if any(p.kind is p.VAR_KEYWORD for p in params):
        return predictor
    accepted = {p.name for p in params}

    def init_state(*args, **kwargs):
        return init(*args, **{k: v for k, v in kwargs.items() if k in accepted})
    model.init_state = init_state
    return predictor


class Sam3Engine(Engine):
    """SAM 3.1 (Object Multiplex) video predictor.

    Flow (verified on an A100 with facebookresearch/sam3 @ 8e451d5):
      1. text prompt (e.g. "fish") on the clicked frame -> SAM detects every matching object,
      2. keep the object under the click (mask/box hit),
      3. plain `propagate_in_video` tracks all objects through the clip; we emit only the chosen one.
    Why not a point prompt: SAM 3.1 starts tracking from text/box prompts; points only *refine* existing
    objects ("No prompts are received on any frames" otherwise). Passing start_frame_index /
    max_frame_num_to_track / direction crashed the tracker, so the clip itself is cut to the needed length."""
    name = "SAM 3.1"
    DEFAULT_PROMPT = "fish"

    def __init__(self, predictor=None, torch_module=None):
        torch = torch_module
        if torch is None:
            import torch                                       # lazy: only on the GPU box
        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        if predictor is None:
            from sam3.model_builder import build_sam3_multiplex_video_predictor
            predictor = build_sam3_multiplex_video_predictor(use_fa3=_fa3_usable(torch))
        self.p = _tolerate_unknown_init_kwargs(predictor)

    def _amp(self):
        """bf16 autocast, as in the official notebooks. Entered per call: autocast is thread-local and this
        generator may be advanced from different worker threads."""
        if self.device != "cuda" or not hasattr(self.torch, "autocast"):
            return contextlib.nullcontext()
        return self.torch.autocast("cuda", dtype=self.torch.bfloat16)

    def _stepwise(self, stream):
        it = iter(stream)
        while True:
            with self._amp():
                item = next(it, _END)
            if item is _END:
                return
            yield item

    def _attempts(self, names, box, x, y, width, height):
        """Ways to ask SAM, best first. Specific names can fail on camouflaged animals in murky water while a generic
        word or a box succeeds (measured: 'lobster' -> nothing, 'sea creature' -> the lobster, 'lobster'+box -> 0.98)."""
        for n in names:
            yield f"'{n}'", dict(text=n), False
        for n in GENERIC_NAMES:
            if n not in names:
                yield f"'{n}'", dict(text=n), False
        if box:
            b = [list(box)]
            yield f"'{names[0]}' + AI box", dict(text=names[0], bounding_boxes=b, bounding_box_labels=[1]), False
            yield "AI box", dict(bounding_boxes=b, bounding_box_labels=[1]), True
        cw = CLICK_BOX_FRACTION                                   # small square around the click (same pixel size both ways)
        ch = cw * width / height
        cb = [[min(max(x / width - cw / 2, 0), 1 - cw), min(max(y / height - ch / 2, 0), 1 - ch), cw, ch]]
        yield "area around your click", dict(bounding_boxes=cb, bounding_box_labels=[1]), True

    def detect(self, clip_dir, n_frames, prompts):
        """One SAM session per prompt: text prompt on frame 0, then a plain propagate runs the detector on every frame."""
        p, out, failed = self.p, {}, []
        for name in prompts:
            with self._amp():
                sid = p.handle_request(dict(type="start_session", resource_path=str(clip_dir)))["session_id"]
                p.handle_request(dict(type="add_prompt", session_id=sid, frame_index=0, text=name))
            try:
                stream = p.handle_stream_request(dict(type="propagate_in_video", session_id=sid))
                for resp in self._stepwise(stream):
                    o, f = resp["outputs"], resp["frame_index"]
                    ids, boxes, probs = (_arr(o.get(k)) for k in ("out_obj_ids", "out_boxes_xywh", "out_probs"))
                    for i in range(len(ids)):
                        out.setdefault(f, []).append({"box": [float(v) for v in boxes[i]], "prob": float(probs[i]) if len(probs) > i else 1.0})
            except RuntimeError as e:
                if "No points" not in str(e) and "prompt" not in str(e).lower():
                    raise
                failed.append(name)                       # SAM found nothing for this name on the first frame: the other names still run
            finally:
                with self._amp():
                    p.handle_request(dict(type="close_session", session_id=sid))
        if failed and len(failed) == len(prompts):
            raise RuntimeError(f"SAM found nothing for {', '.join(repr(n) for n in prompts)} on the first frame of a chunk")
        return {f: _merge_duplicates(d) for f, d in out.items()}

    def track(self, clip_dir, n_frames, x, y, width, height, prompts=None, box=None):
        """Follow the clicked object. The first name SAM accepts is tracked live. If that track is LOST early (the
        name matched, but SAM latched onto something else or dropped the animal: 'spiny lobster' 2 s, 'European
        lobster' 10 s), the other names are tried too and the longest track wins; a longer one replaces the first
        by a {"restart": True, "prompt": name} line followed by its boxes."""
        p = self.p
        names = [t.strip() for t in (prompts or []) if t and t.strip()] or [self.DEFAULT_PROMPT]
        with self._amp():
            sid = p.handle_request(dict(type="start_session", resource_path=str(clip_dir)))["session_id"]
        try:
            streaming, best, retries, used = False, 0, 0, 0
            for label, kwargs, rough in self._attempts(names, box, x, y, width, height):
                if streaming and retries >= MAX_RETRIES:
                    break
                yield {"note": f"trying {label}" if not streaming else f"track ended early, also trying {label}"}
                if used:
                    with self._amp():                        # forget the previous prompt, keep frames loaded
                        p.handle_request(dict(type="reset_session", session_id=sid))
                used += 1
                with self._amp():
                    r = p.handle_request(dict(type="add_prompt", session_id=sid, frame_index=0, **kwargs))
                outputs = r.get("outputs")
                obj_id = pick_object_at(outputs, x, y, width, height)
                if obj_id is None:
                    continue
                first = decode_object(outputs, obj_id, width, height)
                stream = p.handle_stream_request(dict(type="propagate_in_video", session_id=sid))
                follow = _follow(self._stepwise(stream), obj_id, first, width, height, n_frames)
                if not streaming:
                    streaming = True
                    yield {"note": f"found with {label}" + (" — rough outline, please check it" if rough else "")}
                    last = None
                    if first:
                        best, last = 1, {"frame": 0, **first}
                        yield last                           # pops out immediately, before tracking runs
                    for d in follow:                         # live
                        best, last = best + 1, d
                        yield d
                    if not (last and last.get("end")):
                        return                               # followed to the horizon: done
                    continue
                retries += 1
                got = ([{"frame": 0, **first}] if first else []) + list(follow)    # buffered: only shown if it is better
                if len(got) > best + MIN_GAIN_FRAMES:
                    best = len(got)
                    yield {"restart": True, "prompt": kwargs.get("text")}
                    yield from got
                    if not got[-1].get("end"):
                        return
        finally:
            with self._amp():
                p.handle_request(dict(type="close_session", session_id=sid))


def _iou(a: list[float], b: list[float]) -> float:
    ix, iy = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])), max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / (a[2] * a[3] + b[2] * b[3] - inter) if inter else 0.0


def _merge_duplicates(dets: list[dict], threshold: float = 0.6) -> list[dict]:
    """The same animal proposed under several names counts once: keep the most confident box of each overlapping group."""
    kept: list[dict] = []
    for d in sorted(dets, key=lambda d: -d["prob"]):
        if all(_iou(d["box"], k["box"]) < threshold for k in kept):
            kept.append(d)
    return kept


def _plausible_step(prev: dict, cur: dict, max_area_ratio: float = 4.0) -> bool:
    """One frame later the same animal has about the same size. A box that suddenly grows or shrinks a lot means SAM's mask
    latched onto the background or another animal (the box 'mutates'), so it is not trusted."""
    a, b = max(prev["w"] * prev["h"], 1.0), max(cur["w"] * cur["h"], 1.0)
    return 1 / max_area_ratio <= b / a <= max_area_ratio


def _reacquire(outputs, last: dict, width: int, height: int, skip: int | None = None, max_jump: float = 0.8):
    """Among every object SAM sees on this frame, the one to continue the track with: close to the previous box (within
    `max_jump` box sizes), about the same size, and, between equals, the SMALLER one (a flock merges fish into big boxes).
    Returns (obj_id, box dict) or None."""
    if not outputs:
        return None
    from .decode import _np
    ref = max(last["w"], last["h"], 1.0)
    cx, cy, area = last["x"] + last["w"] / 2, last["y"] + last["h"] / 2, max(last["w"] * last["h"], 1.0)
    best = None
    for oid in _np(outputs.get("out_obj_ids")).astype(int).ravel():
        if int(oid) == skip:
            continue
        d = decode_object(outputs, int(oid), width, height)
        if not d or not _plausible_step(last, d, 1.6):           # a replacement must be about the same size
            continue
        dist = ((d["x"] + d["w"] / 2 - cx) ** 2 + (d["y"] + d["h"] / 2 - cy) ** 2) ** 0.5 / ref
        if dist > max_jump:
            continue
        key = dist + 0.3 * max(0.0, d["w"] * d["h"] / area - 1)      # nearest first; bigger-than-before is penalised
        if best is None or key < best[0]:
            best = (key, int(oid), d)
    return (best[1], best[2]) if best else None


def _follow(stream, obj_id: int, first: dict | None, width: int, height: int, n_frames: int) -> Iterator[dict]:
    """Emit tracked frames 1..n_frames of one object; mark the last box `end` if it is lost for MAX_MISSES frames."""
    pending, misses = None, 0
    for resp in stream:
        f = resp["frame_index"]
        if f <= 0 or f > n_frames:                             # frame 0 was already emitted; ignore backward pass
            continue
        d = decode_object(resp.get("outputs"), obj_id, width, height)
        last = pending or first
        if last and (d is None or not _plausible_step(last, d)):
            # lost, or the mask jumped / merged onto something else (a flock): re-acquire the fish that is closest to
            # where this one was a frame ago, preferring the smaller box, instead of giving up or following a giant one
            alt = _reacquire(resp.get("outputs"), last, width, height, skip=obj_id)
            if alt:
                obj_id, d = alt
            elif d is not None:
                d = None                                       # implausible and nothing better: count it as lost
        if d is None:
            misses += 1
            if misses >= MAX_MISSES:
                if pending:
                    pending["end"] = True
                break
            continue
        misses = 0
        if pending:
            yield pending
        pending = {"frame": f, **d}
    if pending:
        yield pending


class FakeEngine(Engine):
    """STUB for UI development without a GPU. NOT SAM: returns a fixed-size box drifting right."""
    name = "FAKE (no model - dev stub)"
    device = "none"

    def detect(self, clip_dir, n_frames, prompts):
        return {i: [{"box": [0.4, 0.4, 0.2, 0.2], "prob": 0.9}] for i in range(n_frames)}

    def track(self, clip_dir, n_frames, x, y, width, height, prompts=None, box=None):
        import time
        w, h = min(160, width // 3), min(100, height // 3)
        for i in range(n_frames + 1):
            bx = min(max(0, x - w / 2 + 2 * i), width - w)
            yield {"frame": i, "x": bx, "y": min(max(0, y - h / 2), height - h), "w": w, "h": h, "score": 0.9}
            time.sleep(0.005)
