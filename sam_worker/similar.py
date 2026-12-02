"""Find more of what you tracked: scan a whole video for objects that look like a reference.

Pipeline (per chunk of sampled frames):  SAM 3.1 proposes candidate objects (generic prompts)  ->  crop each  ->
DINOv2 + BioCLIP embeddings  ->  mean cosine to the reference prototype  ->  keep what scores above the noise floor.
The app turns hits into scenes. Measured on real underwater footage: DINOv2+BioCLIP separated the tracked animal from
other animals and seabed with AUC 0.993-0.999 (DINOv2 alone 0.93 on a tiny fish, BioCLIP alone 0.94 on a lobster)."""
from __future__ import annotations

import base64
import io
import random
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MARGIN = 0.12            # context around a box when cropping (the setting the bake-off was measured with)
MIN_SIDE_PX = 14         # candidates smaller than this (in the sampled frame) are noise
MAX_AREA_FRAC = 0.85     # ...and boxes covering almost the whole frame are background
THUMB_PX, MAX_THUMBS = 112, 800
MAX_SIDE = 1008          # sampled frames are scaled to this (SAM's native resolution)


@dataclass
class ScanParams:
    video_id: str
    width: int
    height: int
    fps: float
    duration: float
    references: list                                   # [{"frame": int, "box": [x, y, w, h]}] in source pixels
    prompts: list = field(default_factory=lambda: ["sea creature"])
    interval_s: float = 2.0
    start_s: float = 0.0
    end_s: float | None = None
    chunk_frames: int = 96


# ------------------------------------------------------------------ pure helpers (unit-tested)
def calibrate(ref_loo_scores, neg_scores) -> dict:
    """Pick the match threshold from the data itself: halfway between 'weakest true matches' (10th percentile of the
    reference crops scored leave-one-out) and 'strongest non-matches' (95th percentile of random seabed/water patches)."""
    t_neg = float(np.percentile(neg_scores, 95)) if len(neg_scores) else 0.5
    t_pos = float(np.percentile(ref_loo_scores, 10)) if len(ref_loo_scores) >= 3 else None
    low = t_pos is None or t_pos <= t_neg
    default = (t_neg + 0.03) if t_pos is None else (t_neg + 0.03 if low else (t_pos + t_neg) / 2)
    return {"t_pos": t_pos, "t_neg": round(t_neg, 4), "default": round(default, 4),
            "floor": round(min(t_neg - 0.1, default - 0.15), 4), "low_confidence": bool(low)}


def normalize(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def prototypes(ref_emb: dict) -> dict:
    return {m: normalize(e.mean(0)) for m, e in ref_emb.items()}


def score(emb: dict, protos: dict) -> np.ndarray:
    """Mean over models of the cosine similarity to that model's reference prototype."""
    return np.mean([emb[m] @ protos[m] for m in protos], axis=0)


def loo_scores(ref_emb: dict) -> np.ndarray:
    n = len(next(iter(ref_emb.values())))
    out = []
    for i in range(n):
        keep = [j for j in range(n) if j != i]
        out.append(float(score({m: e[i:i + 1] for m, e in ref_emb.items()}, prototypes({m: e[keep] for m, e in ref_emb.items()}))[0]))
    return np.array(out)


def trim_references(ref_emb: dict, min_keep: int = 3) -> tuple[dict, int]:
    """Drop reference crops that do not look like the others (a track that drifted onto the background, a blurred frame):
    a prototype averaged with those matches seabed and 'hard to see' things instead of the animal. Crops whose leave-one-out
    score is far below the typical one go, but at least half (and `min_keep`) stay. Returns (embeddings, how many dropped)."""
    n = len(next(iter(ref_emb.values())))
    if n < 2 * min_keep:
        return ref_emb, 0
    loo = loo_scores(ref_emb)
    med = float(np.median(loo)); mad = float(np.median(np.abs(loo - med)))
    keep = [i for i in range(n) if loo[i] >= med - 2.5 * max(mad, 0.02)]
    if len(keep) < max(min_keep, (n + 1) // 2):
        keep = sorted(np.argsort(-loo)[:max(min_keep, (n + 1) // 2)].tolist())
    return {m: e[keep] for m, e in ref_emb.items()}, n - len(keep)


def crop(img, box, margin=MARGIN):
    x, y, w, h = box
    mx, my = w * margin, h * margin
    return img.crop((max(0, x - mx), max(0, y - my), min(img.width, x + w + mx), min(img.height, y + h + my)))


def iou(a, b) -> float:
    ix, iy = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])), max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    i = ix * iy
    return i / max(1e-9, a[2] * a[3] + b[2] * b[3] - i)


def dedupe(objs, thr=0.7):
    keep = []
    for o in sorted(objs, key=lambda o: -o["prob"]):
        if all(iou(o["box"], k["box"]) < thr for k in keep):
            keep.append(o)
    return keep


def thumb_b64(img) -> str:
    im = img.copy()
    im.thumbnail((THUMB_PX, THUMB_PX))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=72)
    return base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------ real components
class FfmpegFrameSource:
    """Frames from a video file on this machine. Chunks are decoded ahead while the GPU works on the previous one."""

    def __init__(self, path: Path, fps: float):
        self.path, self.fps = Path(path), fps

    def extract_chunk(self, t0: float, n: int, interval: float, out_dir: Path) -> list[Path]:
        scale = f"scale='if(gt(iw,ih),{MAX_SIDE},-2)':'if(gt(iw,ih),-2,{MAX_SIDE})'"
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t0:.3f}", "-i", str(self.path), "-vf", f"fps=1/{interval},{scale}",
                            "-frames:v", str(n), "-q:v", "3", "-start_number", "0", str(out_dir / "%06d.jpg")], capture_output=True, text=True)
        files = sorted(out_dir.glob("*.jpg"))
        if not files and p.returncode != 0:
            raise RuntimeError(f"frame extraction failed: {p.stderr[-200:]}")
        return files

    def image_at(self, t: float):
        from PIL import Image
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(self.path), "-frames:v", "1",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        if not p.stdout:
            raise RuntimeError(f"no frame at {t:.1f}s")
        return Image.open(io.BytesIO(p.stdout)).convert("RGB")


class DinoBioEmbedder:
    """DINOv2-base (shape/texture) + BioCLIP (animal body plans). Loaded once, on first use."""

    def __init__(self, device="cuda"):
        self.device, self._ready, self._lock = device, False, threading.Lock()

    def _load(self):
        with self._lock:
            if self._ready:
                return
            import open_clip
            import torch
            from transformers import AutoImageProcessor, AutoModel
            self.torch = torch
            self.dproc = AutoImageProcessor.from_pretrained("facebook/dinov2-base")
            self.dino = AutoModel.from_pretrained("facebook/dinov2-base").to(self.device).half().eval()
            self.bio, _, self.bproc = open_clip.create_model_and_transforms("hf-hub:imageomics/bioclip")
            self.bio = self.bio.to(self.device).half().eval()
            self._ready = True

    def embed(self, images: list) -> dict:
        self._load()
        torch, d, out = self.torch, self.device, {"dino": [], "bio": []}
        with torch.no_grad():
            for i in range(0, len(images), 32):
                b = images[i:i + 32]
                x = self.dproc(images=b, return_tensors="pt")["pixel_values"].to(d).half()
                out["dino"].append(self.dino(pixel_values=x).last_hidden_state[:, 0].float().cpu())
                out["bio"].append(self.bio.encode_image(torch.stack([self.bproc(im) for im in b]).to(d).half()).float().cpu())
        return {m: normalize(torch.cat(v).numpy()) for m, v in out.items()}


# ------------------------------------------------------------------ the scan
class ScanRunner:
    """One scan job. `detector.detect(dir, n, prompts)` -> {frame_idx: [{"box": [x,y,w,h] normalised, "prob": p}]}."""

    def __init__(self, params: ScanParams, detector, embedder, source, gpu_lock=None, seed=7):
        self.p, self.det, self.emb, self.src = params, detector, embedder, source
        self.gpu = gpu_lock or threading.Lock()
        self.state, self.error, self.thresholds = "queued", None, None
        self.progress = {"done_s": 0.0, "total_s": 0.0, "pct": 0.0, "eta_s": None}
        self._cands: list[dict] = []
        self._lock, self._cancel, self._thumbs, self._rnd = threading.Lock(), threading.Event(), 0, random.Random(seed)
        self.started = None

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def cancel(self):
        self._cancel.set()

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            return {"state": self.state, "error": self.error, "progress": dict(self.progress), "thresholds": self.thresholds,
                    "candidates": self._cands[since:], "next": len(self._cands)}

    # ---- steps
    def _reference_crops(self):
        p, out = self.p, []
        for r in p.references:
            img = self.src.image_at(r["frame"] / p.fps)
            sx, sy = img.width / p.width, img.height / p.height
            x, y, w, h = r["box"]
            out.append(crop(img, (x * sx, y * sy, w * sx, h * sy)))
        return out

    def _negative_patches(self, refs, n=60):
        p, end = self.p, (self.p.end_s or self.p.duration)
        ws = sorted(r.width for r in refs)[len(refs) // 2]
        hs = sorted(r.height for r in refs)[len(refs) // 2]
        out = []
        for _ in range(n):
            img = self.src.image_at(self._rnd.uniform(p.start_s, max(p.start_s, end - 0.1)))
            w, h = min(ws, img.width - 1), min(hs, img.height - 1)
            x, y = self._rnd.uniform(0, img.width - w), self._rnd.uniform(0, img.height - h)
            out.append(img.crop((x, y, x + w, y + h)))
        return out

    def run(self):
        p = self.p
        try:
            self.state, self.started = "running", time.time()
            refs = self._reference_crops()
            with self.gpu:
                ref_emb = self.emb.embed(refs)
                neg_emb = self.emb.embed(self._negative_patches(refs))
            ref_emb, dropped = trim_references(ref_emb)           # references that do not look like the rest are ignored
            protos = prototypes(ref_emb)
            self.thresholds = calibrate(loo_scores(ref_emb) if len(next(iter(ref_emb.values()))) >= 3 else [], score(neg_emb, protos))
            self.protos = protos

            end = p.end_s or p.duration
            total = max(0.0, end - p.start_s)
            n_total = int(total // p.interval_s) + 1
            chunks = [(k, min(p.chunk_frames, n_total - k)) for k in range(0, n_total, p.chunk_frames)]
            with self._lock:
                self.progress["total_s"] = round(total, 1)
            with ThreadPoolExecutor(2) as pool:
                futs = [None] * len(chunks)

                def submit(i):
                    if i < len(chunks) and futs[i] is None:
                        d = Path(tempfile.mkdtemp(prefix="scan_"))
                        k, n = chunks[i]
                        futs[i] = (d, pool.submit(self.src.extract_chunk, p.start_s + k * p.interval_s, n, p.interval_s, d))
                submit(0)
                for i, (k, n) in enumerate(chunks):
                    submit(i + 1)                                       # decode the next chunk while this one runs on the GPU
                    d, fut = futs[i]
                    try:
                        files = fut.result()
                        if self._cancel.is_set():
                            self._set_state("cancelled")
                            return
                        self._process_chunk(d, files, p.start_s + k * p.interval_s)
                    finally:
                        shutil.rmtree(d, ignore_errors=True)
                    self._progress(min(total, (k + n) * p.interval_s))
            self._set_state("done")
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self.state, self.error = "error", f"{type(e).__name__}: {e}"

    def _set_state(self, s):
        with self._lock:
            self.state = s
            if s == "done":
                self.progress.update(pct=100.0, eta_s=0.0)

    def _progress(self, done_s):
        with self._lock:
            tot = max(1e-9, self.progress["total_s"])
            el = time.time() - self.started
            self.progress.update(done_s=round(done_s, 1), pct=round(100 * done_s / tot, 1),
                                 eta_s=round(el * (tot - done_s) / done_s) if done_s > 0 else None)

    def _process_chunk(self, d: Path, files: list[Path], t0: float):
        from PIL import Image
        p = self.p
        if not files:
            return
        with self.gpu:
            dets = self.det.detect(d, len(files), p.prompts)
        crops, meta = [], []
        for fi, objs in dets.items():
            if fi >= len(files):
                continue
            img = Image.open(files[fi]).convert("RGB")
            for o in dedupe(objs):
                x, y, w, h = o["box"][0] * img.width, o["box"][1] * img.height, o["box"][2] * img.width, o["box"][3] * img.height
                if min(w, h) < MIN_SIDE_PX or w * h > MAX_AREA_FRAC * img.width * img.height:
                    continue
                crops.append(crop(img, (x, y, w, h)))
                meta.append((fi, o, img, (x, y, w, h)))
        if not crops:
            return
        with self.gpu:
            emb = self.emb.embed(crops)
        sc = score(emb, self.protos)
        new = []
        for (fi, o, img, (x, y, w, h)), s in zip(meta, sc):
            if s < self.thresholds["floor"]:
                continue
            c = {"t": round(t0 + fi * p.interval_s, 2), "score": round(float(s), 4), "prob": round(float(o["prob"]), 3),
                 "box": [round(o["box"][0] * p.width, 1), round(o["box"][1] * p.height, 1), round(o["box"][2] * p.width, 1), round(o["box"][3] * p.height, 1)],
                 "thumb": None}
            if self._thumbs < MAX_THUMBS:
                c["thumb"] = thumb_b64(crop(img, (x, y, w, h), 0.25)); self._thumbs += 1
            new.append(c)
        with self._lock:
            self._cands.extend(sorted(new, key=lambda c: c["t"]))
