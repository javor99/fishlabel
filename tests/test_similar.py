import io
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sam_worker.engines import FakeEngine, Sam3Engine
from sam_worker.server import create_worker_app
from sam_worker.similar import ScanParams, ScanRunner, calibrate, dedupe, iou, loo_scores, normalize, prototypes, score

RED, BLUE, GRAY = (220, 20, 20), (20, 20, 220), (120, 120, 120)


# ------------------------------------------------------------------ pure helpers
def test_calibrate_puts_the_threshold_between_true_matches_and_noise():
    """The calibrated threshold lies between the scores of real matches and noise.
    How: Gives well separated positive and negative scores and checks the ordering and that confidence is not low.
    """
    c = calibrate([.80, .82, .85, .78, .90], np.array([.30, .35, .40, .45, .50] * 12))
    assert c["t_neg"] < c["default"] < c["t_pos"] and not c["low_confidence"] and c["floor"] <= c["t_neg"]


def test_calibrate_flags_overlap_and_tiny_references():
    """Calibration warns when scores overlap or there is too little reference data.
    How: Overlapping scores give low confidence with a threshold above the noise level. No positive scores give no positive threshold and low confidence.
    """
    overlap = calibrate([.50, .55, .60, .65], [.60, .70, .75, .80] * 10)
    assert overlap["low_confidence"] and overlap["default"] > overlap["t_neg"]                  # stricter than the noise
    few = calibrate([], [.3, .4, .5])
    assert few["t_pos"] is None and few["low_confidence"]


def test_prototype_scoring_and_leave_one_out():
    """A candidate scores high when it looks like the references and low when it does not.
    How: Builds prototypes from two groups of vectors. Similar vectors score above 0.95 and unrelated ones below 0.2, and leave-one-out scores of the references are all high.
    """
    ref = {"a": normalize(np.array([[1, 0, 0], [1, .1, 0], [.9, 0, .1]])), "b": normalize(np.array([[0, 1, 0], [0, 1, .1], [.1, 1, 0]]))}
    protos = prototypes(ref)
    cand = {"a": normalize(np.array([[1, 0, 0], [0, 0, 1]])), "b": normalize(np.array([[0, 1, 0], [1, 0, 0]]))}
    s = score(cand, protos)
    assert s[0] > .95 and s[1] < .2                                                           # same-looking vs unrelated
    assert (loo_scores(ref) > .9).all()


def test_iou_and_dedupe_keep_the_more_confident_duplicate():
    """IoU (overlap) is computed correctly, and duplicate boxes keep the more confident one.
    How: Identical boxes give 1 and distant ones 0. Of two overlapping boxes the 0.9 one survives, plus the separate one.
    """
    assert iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1 and iou([0, 0, 10, 10], [20, 20, 5, 5]) == 0
    kept = dedupe([{"box": [0, 0, 10, 10], "prob": .6}, {"box": [.5, .5, 10, 10], "prob": .9}, {"box": [50, 50, 5, 5], "prob": .3}])
    assert [round(k["prob"], 1) for k in kept] == [.9, .3]


# ------------------------------------------------------------------ fakes for a whole scan
class FakeEmbedder:
    """Colour as embedding: red looks like the reference, blue and gray do not."""
    def embed(self, images):
        v = np.array([np.asarray(im.convert("RGB"), dtype=np.float32).reshape(-1, 3).mean(0) for im in images])
        return {"a": normalize(v), "b": normalize(v[:, [0, 0, 1]] + 1e-3)}


class FakeSource:
    def __init__(self, hits, interval=2.0):
        self.hits, self.interval, self.chunks = set(hits), interval, []

    def image_at(self, t):                                            # reference frames: a red animal at (40,30)-(80,60); gray elsewhere
        im = Image.new("RGB", (200, 100), GRAY)
        im.paste(Image.new("RGB", (40, 30), RED), (40, 30))
        return im

    def extract_chunk(self, t0, n, interval, out_dir: Path):
        self.chunks.append((t0, n))
        files = []
        for i in range(n):
            t = round(t0 + i * interval, 2)
            im = Image.new("RGB", (200, 100), GRAY)
            im.paste(Image.new("RGB", (40, 30), RED if t in self.hits else BLUE), (100, 40))      # an animal at (100,40) every sample
            f = out_dir / f"{i:06d}.jpg"; im.save(f, quality=95); files.append(f)
        return files


class FakeDetector:
    def detect(self, d, n, prompts):
        return {i: [{"box": [100 / 200, 40 / 100, 40 / 200, 30 / 100], "prob": .9}] for i in range(n)}


def params(**kw):
    base = dict(video_id="v", width=1920, height=1080, fps=10.0, duration=60.0, interval_s=2.0, chunk_frames=10,
                references=[{"frame": i, "box": [384, 324, 384, 324]} for i in (1, 2, 3, 4)])   # 1920x1080 coords of the 200x100 red rect
    return ScanParams(**{**base, **kw})


def run(hits, **kw):
    src = FakeSource(hits)
    r = ScanRunner(params(**kw), FakeDetector(), FakeEmbedder(), src)
    r.run()
    return r, src


def test_scan_finds_only_the_moments_that_look_like_the_reference_and_reports_time():
    """A whole scan finds only the matching moments and reports times in seconds.
    How: Fakes the video, detector and embedder (red looks like the reference, blue does not). Checks the done state, found times, score above threshold, thumbnails, and the chunks read.
    """
    r, src = run({10.0, 12.0, 14.0, 40.0})
    snap = r.snapshot()
    assert snap["state"] == "done" and snap["error"] is None and snap["progress"]["pct"] == 100.0
    assert [c["t"] for c in snap["candidates"]] == [10.0, 12.0, 14.0, 40.0]                  # absolute seconds, blue animals ignored
    assert all(c["score"] > snap["thresholds"]["default"] for c in snap["candidates"])
    assert all(c["thumb"] and len(c["box"]) == 4 for c in snap["candidates"])
    assert src.chunks == [(0.0, 10), (20.0, 10), (40.0, 10), (60.0, 1)]                      # the whole 60 s, in decoded chunks
    assert snap["thresholds"]["floor"] <= snap["thresholds"]["default"]


def test_boxes_come_back_in_source_pixels_and_candidates_stream_incrementally():
    """Boxes are in the source video's pixels and results can be fetched incrementally.
    How: Checks the box numbers against the original resolution and that asking since=1 returns nothing new.
    """
    r, _ = run({10.0})
    c = r.snapshot()["candidates"][0]
    assert c["box"] == [pytest.approx(960, abs=1), pytest.approx(432, abs=1), pytest.approx(384, abs=1), pytest.approx(324, abs=1)]
    assert r.snapshot(since=1)["candidates"] == [] and r.snapshot(since=0)["next"] == 1


def test_a_cancelled_scan_stops_and_a_failing_one_reports_the_error():
    """A cancelled scan stops, and a failure is reported with its message.
    How: Cancels before running (state cancelled, no results), then uses a detector that raises 'CUDA out of memory' and checks the error state and text.
    """
    r = ScanRunner(params(), FakeDetector(), FakeEmbedder(), FakeSource({10.0}))
    r.cancel(); r.run()
    assert r.snapshot()["state"] == "cancelled" and r.snapshot()["candidates"] == []

    class Boom(FakeDetector):
        def detect(self, *a): raise RuntimeError("CUDA out of memory")
    r2 = ScanRunner(params(), Boom(), FakeEmbedder(), FakeSource({10.0}))
    r2.run()
    assert r2.snapshot()["state"] == "error" and "CUDA out of memory" in r2.snapshot()["error"]


def test_scan_range_limits_the_part_of_the_video_that_is_read():
    """A scan can be limited to part of the video.
    How: Scans 30-50 s and checks the first chunk starts at 30 and about 11 samples were read.
    """
    _, src = run({10.0}, start_s=30.0, end_s=50.0)
    assert src.chunks[0][0] == 30.0 and sum(n for _, n in src.chunks) == 11                   # 20 s at one sample per 2 s (+1)


# ------------------------------------------------------------------ HTTP + SAM detector
def test_worker_scan_endpoints(tmp_path):
    """The worker's scan HTTP endpoints work: start, poll, incremental results, delete.
    How: Checks 404 before upload and 422 with no references, starts a scan and polls until done, checks results, the since parameter, an unknown id and delete.
    """
    from contextlib import contextmanager

    @contextmanager
    def clip(v, s, n, f): yield v.parent
    app = create_worker_app(FakeEngine(), tmp_path / "c", clip_factory=clip,
                            scan_factory=lambda p: ScanRunner(p, FakeDetector(), FakeEmbedder(), FakeSource({10.0, 12.0})))
    c = TestClient(app)
    body = dict(video_id="abc", width=1920, height=1080, fps=10, duration=60, references=params().references, interval_s=2.0)
    assert c.post("/scans", json=body).status_code == 404                                       # video not on the worker yet
    c.put("/videos/abc", content=b"x")
    assert c.post("/scans", json={**body, "references": []}).status_code == 422
    sid = c.post("/scans", json=body).json()["scan_id"]
    for _ in range(100):
        s = c.get(f"/scans/{sid}").json()
        if s["state"] in ("done", "error"): break
        time.sleep(0.05)
    assert s["state"] == "done" and [x["t"] for x in s["candidates"]] == [10.0, 12.0]
    assert c.get(f"/scans/{sid}?since=2").json()["candidates"] == []
    assert c.get("/scans/nope").status_code == 404 and c.delete(f"/scans/{sid}").json() == {"ok": True}


def test_sam_detect_runs_one_session_per_prompt_and_returns_normalised_boxes():
    """SAM detection runs once per prompt and returns normalised boxes for every frame with objects.
    How: Uses a fake predictor with 3 frames (one empty). Checks results for frames 0 and 2 only, the box values, the prompts used and that both sessions were closed.
    """
    class T:
        class cuda:
            is_available = staticmethod(lambda: False)
    log = []

    class P:
        def handle_request(self, r):
            log.append((r["type"], r.get("text")))
            return {"session_id": "s"} if r["type"] == "start_session" else {}

        def handle_stream_request(self, r):
            for f in range(3):
                yield {"frame_index": f, "outputs": {"out_obj_ids": np.array([1, 2]), "out_probs": np.array([.9, .4]),
                                                     "out_boxes_xywh": np.array([[.1, .1, .2, .2], [.5, .5, .1, .1]])}} if f != 1 else \
                      {"frame_index": f, "outputs": {"out_obj_ids": np.array([], int), "out_probs": np.array([]), "out_boxes_xywh": np.zeros((0, 4))}}
    out = Sam3Engine(P(), torch_module=T).detect("clip", 3, ["sea creature", "fish"])
    assert sorted(out) == [0, 2] and len(out[0]) == 2                                          # 2 objects found by both prompts count once each, on frames 0 and 2
    assert out[0][0] == {"box": [.1, .1, .2, .2], "prob": .9}
    assert [x for x in log if x[0] == "add_prompt"] == [("add_prompt", "sea creature"), ("add_prompt", "fish")]
    assert [x[0] for x in log].count("close_session") == 2


def test_references_that_do_not_look_like_the_others_are_dropped_from_the_prototype():
    """A track that drifted onto the background must not teach the search what to look for.
    How: Eight crops of 'the animal' (similar vectors) plus two unrelated ones. Expects the two to be dropped; with only a few references nothing is dropped.
    """
    from sam_worker.similar import trim_references
    rng = np.random.default_rng(0)
    base = normalize(rng.normal(size=(1, 16)))[0]
    good = normalize(base + 0.05 * rng.normal(size=(8, 16)))
    bad = normalize(rng.normal(size=(2, 16)))
    emb = {"dino": np.vstack([good, bad]), "bio": np.vstack([good, bad])}
    kept, dropped = trim_references(emb)
    assert dropped == 2 and len(kept["dino"]) == 8
    small = {"dino": good[:4], "bio": good[:4]}
    assert trim_references(small)[1] == 0
