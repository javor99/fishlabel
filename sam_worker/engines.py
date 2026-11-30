"""Tracking engines. An engine turns (clip of frames, a click) into a stream of per-frame boxes."""
from __future__ import annotations

import contextlib
import inspect
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Iterator

from .decode import decode_object, pick_object_at

_END = object()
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
        p, out = self.p, {}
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
            finally:
                with self._amp():
                    p.handle_request(dict(type="close_session", session_id=sid))
        return out

    def track(self, clip_dir, n_frames, x, y, width, height, prompts=None, box=None):
        p = self.p
        names = [t.strip() for t in (prompts or []) if t and t.strip()] or [self.DEFAULT_PROMPT]
        with self._amp():
            sid = p.handle_request(dict(type="start_session", resource_path=str(clip_dir)))["session_id"]
        try:
            outputs = obj_id = None
            for i, (label, kwargs, rough) in enumerate(self._attempts(names, box, x, y, width, height)):
                yield {"note": f"trying {label}"}
                if i:
                    with self._amp():                        # forget the previous (failed) prompt, keep frames loaded
                        p.handle_request(dict(type="reset_session", session_id=sid))
                with self._amp():
                    r = p.handle_request(dict(type="add_prompt", session_id=sid, frame_index=0, **kwargs))
                outputs = r.get("outputs")
                obj_id = pick_object_at(outputs, x, y, width, height)
                if obj_id is not None:
                    yield {"note": f"found with {label}" + (" — rough outline, please check it" if rough else "")}
                    break
            if obj_id is None:
                return                                       # nothing at all under the click
            first = decode_object(outputs, obj_id, width, height)
            if first:
                yield {"frame": 0, **first}                  # pops out immediately, before tracking runs
            stream = p.handle_stream_request(dict(type="propagate_in_video", session_id=sid))
            yield from _follow(self._stepwise(stream), obj_id, first, width, height, n_frames)
        finally:
            with self._amp():
                p.handle_request(dict(type="close_session", session_id=sid))


def _follow(stream, obj_id: int, first: dict | None, width: int, height: int, n_frames: int) -> Iterator[dict]:
    """Emit tracked frames 1..n_frames of one object; mark the last box `end` if it is lost for MAX_MISSES frames."""
    pending, misses = None, 0
    for resp in stream:
        f = resp["frame_index"]
        if f <= 0 or f > n_frames:                             # frame 0 was already emitted; ignore backward pass
            continue
        d = decode_object(resp.get("outputs"), obj_id, width, height)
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
