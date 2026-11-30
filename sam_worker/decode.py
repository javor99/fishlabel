"""Turn SAM video-predictor outputs into one pixel-space box for one object. No torch needed."""
from __future__ import annotations

import numpy as np


def _np(v):
    if v is None:
        return np.zeros(0)
    if hasattr(v, "detach"):          # torch tensor
        v = v.detach().cpu().numpy()
    return np.asarray(v)


def decode_object(outputs: dict | None, obj_id: int, width: int, height: int) -> dict | None:
    """outputs: {"out_obj_ids": (N,), "out_boxes_xywh": (N,4) normalised, "out_binary_masks": (N,h,w), "out_probs": (N,)}
    Returns {"x","y","w","h","score"} in source pixels, or None if the object is absent/empty."""
    if not outputs:
        return None
    ids = _np(outputs.get("out_obj_ids")).astype(int).ravel()
    hit = np.flatnonzero(ids == obj_id)
    if hit.size == 0:
        return None
    i = int(hit[0])
    masks = _np(outputs.get("out_binary_masks"))
    box = None
    if masks.ndim == 3 and len(masks) > i:
        m = masks[i] > 0.5
        if not m.any():
            return None                                   # tracker lost the object on this frame
        ys, xs = np.where(m)
        mh, mw = m.shape
        box = (xs.min() / mw * width, ys.min() / mh * height,
               (xs.max() + 1 - xs.min()) / mw * width, (ys.max() + 1 - ys.min()) / mh * height)
    boxes = _np(outputs.get("out_boxes_xywh"))
    if boxes.ndim == 2 and len(boxes) > i and boxes[i][2] > 0 and boxes[i][3] > 0:
        bx, by, bw, bh = boxes[i]
        box = (bx * width, by * height, bw * width, bh * height)   # model box preferred over mask extent
    if box is None:
        return None
    x, y, w, h = box
    x0, y0 = max(0.0, x), max(0.0, y)
    x1, y1 = min(float(width), x + w), min(float(height), y + h)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    probs = _np(outputs.get("out_probs")).ravel()
    return {"x": float(x0), "y": float(y0), "w": float(x1 - x0), "h": float(y1 - y0),
            "score": float(probs[i]) if probs.size > i else None}


def pick_object_at(outputs: dict | None, x: float, y: float, width: int, height: int) -> int | None:
    """Which detected object is under the click? Prefer a mask hit, else a box hit; smallest wins
    (a fish in front of a bigger one). Returns its obj_id or None."""
    if not outputs:
        return None
    ids = _np(outputs.get("out_obj_ids")).astype(int).ravel()
    masks, boxes = _np(outputs.get("out_binary_masks")), _np(outputs.get("out_boxes_xywh"))
    mask_hits, box_hits = [], []
    for i, oid in enumerate(ids):
        if masks.ndim == 3 and len(masks) > i:
            mh, mw = masks[i].shape
            px, py = min(mw - 1, int(x / width * mw)), min(mh - 1, int(y / height * mh))
            if masks[i][py, px] > 0.5:
                mask_hits.append((int((masks[i] > 0.5).sum()), int(oid)))
        if boxes.ndim == 2 and len(boxes) > i:
            bx, by, bw, bh = boxes[i]
            if bx * width <= x <= (bx + bw) * width and by * height <= y <= (by + bh) * height:
                box_hits.append((float(bw * bh), int(oid)))
    for hits in (mask_hits, box_hits):
        if hits:
            return min(hits)[1]
    return None
