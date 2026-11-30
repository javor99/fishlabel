import json
import threading
import time
from contextlib import contextmanager

import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.domain.errors import NothingFound, TrackerUnavailable
from app.domain.models import TrackRequest
from app.infrastructure.sam_remote import RemoteSamTracker
from sam_worker.decode import decode_object, pick_object_at
from sam_worker.engines import MAX_MISSES, FakeEngine, Sam3Engine, _follow
from sam_worker.server import create_worker_app


def outputs(box=(0.25, 0.5, 0.5, 0.25), present=True, mask_hw=(10, 20)):
    m = np.zeros((1, *mask_hw), bool)
    if present:
        m[0, 2:6, 4:10] = True
    return {"out_obj_ids": np.array([1]), "out_probs": np.array([0.8]),
            "out_boxes_xywh": np.array([box]), "out_binary_masks": m}


def test_decode_uses_normalised_box_and_scales_to_pixels():
    d = decode_object(outputs(), 1, 200, 100)
    assert (d["x"], d["y"], d["w"], d["h"]) == (50, 50, 100, 25) and d["score"] == pytest.approx(0.8)


def test_decode_falls_back_to_mask_extent_and_detects_loss():
    o = outputs(); o["out_boxes_xywh"] = np.zeros((1, 4))
    d = decode_object(o, 1, 200, 100)
    assert (d["x"], d["y"], d["w"], d["h"]) == (40, 20, 60, 40)          # mask cols 4..9 of 20, rows 2..5 of 10
    assert decode_object(outputs(present=False), 1, 200, 100) is None
    assert decode_object({"out_obj_ids": np.array([7])}, 1, 200, 100) is None
    assert decode_object(None, 1, 200, 100) is None


def frames(*present):
    return [{"frame_index": i, "outputs": outputs(present=p)} for i, p in enumerate(present)]


def test_follow_skips_first_frame_and_ends_track_after_repeated_loss():
    first = decode_object(outputs(), 1, 200, 100)
    out = list(_follow(iter(frames(True, True, True, *[False] * MAX_MISSES, True)), 1, first, 200, 100, 50))
    assert [o["frame"] for o in out] == [1, 2] and out[-1].get("end") is True


def test_follow_tolerates_short_gaps_and_respects_frame_limit():
    first = decode_object(outputs(), 1, 200, 100)
    out = list(_follow(iter(frames(True, True, False, False, True)), 1, first, 200, 100, 50))
    assert [o["frame"] for o in out] == [1, 4] and not any(o.get("end") for o in out)
    out = list(_follow(iter(frames(True, True, True, True, True)), 1, first, 200, 100, 2))
    assert [o["frame"] for o in out] == [1, 2]


def test_pick_object_under_click_prefers_smallest_and_ignores_misses():
    big = np.zeros((2, 10, 20), bool); big[0, :, :] = True; big[1, 2:6, 4:10] = True     # obj 7 covers all, obj 9 is small
    o = {"out_obj_ids": np.array([7, 9]), "out_binary_masks": big, "out_boxes_xywh": np.array([[0, 0, 1, 1], [.2, .2, .3, .4]])}
    assert pick_object_at(o, 60, 40, 200, 100) == 9          # inside both -> smallest
    assert pick_object_at(o, 190, 90, 200, 100) == 7         # only inside the big one
    only_small = {**o, "out_obj_ids": np.array([9]), "out_binary_masks": big[1:], "out_boxes_xywh": np.array([[.2, .2, .3, .4]])}
    assert pick_object_at(only_small, 190, 90, 200, 100) is None
    assert pick_object_at({"out_obj_ids": np.array([])}, 5, 5, 200, 100) is None


def test_sam3_engine_text_prompt_then_plain_propagate_and_pick_by_click():
    class T:                                   # minimal stand-in for torch (real one only exists on the GPU box)
        class cuda:
            is_available = staticmethod(lambda: False)
    calls = []

    class P:
        def handle_request(self, request):
            calls.append(request["type"])
            if request["type"] == "start_session": return {"session_id": "s"}
            if request["type"] == "add_prompt":
                assert request["frame_index"] == 0 and "points" not in request and request.get("text", "shark") in ("shark", "fish", "sea creature", "animal")
                return {"frame_index": 0, "outputs": outputs()}
            return {}

        def handle_stream_request(self, request):
            calls.append(request["type"])
            assert set(request) == {"type", "session_id"}, "extra propagate args crash the SAM 3.1 tracker"
            yield from frames(True, True, True, True)

    out = boxes(Sam3Engine(P(), torch_module=T).track("clip", 2, 60, 40, 200, 100, ["shark"]))
    assert [o["frame"] for o in out] == [0, 1, 2]
    assert calls == ["start_session", "add_prompt", "propagate_in_video", "close_session"]
    calls.clear()                                                         # click outside the object -> nothing, no propagation
    assert boxes(Sam3Engine(P(), torch_module=T).track("clip", 2, 190, 90, 200, 100, ["shark"])) == []
    assert calls[0] == "start_session" and calls[-1] == "close_session" and "propagate_in_video" not in calls   # nothing found -> no tracking
    assert boxes(Sam3Engine(P(), torch_module=T).track("clip", 2, 60, 40, 200, 100))      # default prompt


@contextmanager
def fake_clip(video, start, n, fps):
    yield video.parent


def boxes(stream):
    """Only the box events (the engine also yields progress notes)."""
    return [o for o in stream if "frame" in o]


def worker_app(tmp_path, engine=None):
    return create_worker_app(engine or FakeEngine(), tmp_path / "cache", clip_factory=fake_clip)


def test_worker_http_roundtrip(tmp_path):
    c = TestClient(worker_app(tmp_path))
    assert c.get("/health").json()["model"].startswith("FAKE")
    assert c.head("/videos/abc").status_code == 404
    assert c.put("/videos/abc", content=b"data").status_code == 200 and c.head("/videos/abc").status_code == 200
    body = dict(video_id="abc", frame=7, x=100, y=60, width=320, height=180, fps=25, max_frames=3)
    out = [json.loads(l) for l in c.post("/track", json=body).text.splitlines()]
    assert [o["frame"] for o in out] == [7, 8, 9, 10]                      # offset by the clicked frame
    assert c.post("/track", json={**body, "video_id": "zzz"}).status_code == 404


@pytest.fixture
def live_worker(tmp_path):
    cfg = uvicorn.Config(worker_app(tmp_path), host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(cfg); th = threading.Thread(target=server.run, daemon=True); th.start()
    while not server.started: time.sleep(0.02)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True; th.join(5)


def test_remote_tracker_over_real_http(live_worker, sample_video):
    t = RemoteSamTracker(live_worker)
    assert t.status().available and "FAKE" in t.status().model
    req = TrackRequest("vid1", str(sample_video), 3, 100, 60, 320, 180, 25, 4)
    boxes = list(t.track(req))
    assert [b.frame for b in boxes] == [3, 4, 5, 6, 7]                     # video uploaded once, then streamed
    assert list(t.track(req))                                              # second call reuses cached upload


def test_remote_tracker_unreachable():
    t = RemoteSamTracker("http://127.0.0.1:9")
    assert t.status().available is False
    with pytest.raises(TrackerUnavailable):
        list(t.track(TrackRequest("v", __file__, 0, 1, 1, 10, 10, 25, 1)))


def test_remote_tracker_maps_nothing_found(tmp_path, sample_video):
    class Empty(FakeEngine):
        def track(self, *a, **k): return iter(())
    cfg = uvicorn.Config(worker_app(tmp_path, Empty()), host="127.0.0.1", port=0, log_level="error")
    s = uvicorn.Server(cfg); th = threading.Thread(target=s.run, daemon=True); th.start()
    while not s.started: time.sleep(0.02)
    try:
        t = RemoteSamTracker(f"http://127.0.0.1:{s.servers[0].sockets[0].getsockname()[1]}")
        with pytest.raises(NothingFound):
            list(t.track(TrackRequest("v2", str(sample_video), 0, 5, 5, 320, 180, 25, 2)))
    finally:
        s.should_exit = True; th.join(5)


def test_worker_token_is_enforced_and_remote_tracker_sends_it(tmp_path, sample_video):
    app = create_worker_app(FakeEngine(), tmp_path / "c", clip_factory=fake_clip, token="s3cret")
    c = TestClient(app)
    assert c.get("/health").status_code == 401
    assert c.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/health", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    th = threading.Thread(target=s.run, daemon=True); th.start()
    while not s.started: time.sleep(0.02)
    try:
        url = f"http://127.0.0.1:{s.servers[0].sockets[0].getsockname()[1]}"
        assert RemoteSamTracker(url, "s3cret").status().available
        assert not RemoteSamTracker(url, "nope").status().available
        assert not RemoteSamTracker(url).status().available
    finally:
        s.should_exit = True; th.join(5)


def test_engine_drops_init_kwargs_the_model_does_not_declare():
    from sam_worker.engines import _tolerate_unknown_init_kwargs

    class Model:
        def init_state(self, resource_path, offload_video_to_cpu=False):
            return {"path": resource_path}

    class P:
        model = Model()

    p = _tolerate_unknown_init_kwargs(P())
    assert p.model.init_state(resource_path="x", offload_video_to_cpu=False, offload_state_to_cpu=False) == {"path": "x"}


def test_fa3_only_on_hopper_with_package_installed():
    from sam_worker.engines import _fa3_usable

    def fake(cap):
        class C:
            get_device_capability = staticmethod(lambda: cap)
        return type("T", (), {"cuda": C})
    assert _fa3_usable(fake((8, 0))) is False       # A100
    assert _fa3_usable(fake((8, 9))) is False       # 4090
    assert _fa3_usable(fake((9, 0))) is False       # H100 but flash_attn_interface not installed here


def test_engine_falls_back_to_broader_names_until_one_matches_the_click():
    class T:
        class cuda:
            is_available = staticmethod(lambda: False)
    log = []

    class P:
        def handle_request(self, request):
            t = request["type"]; log.append((t, request.get("text")))
            if t == "start_session": return {"session_id": "s"}
            if t == "add_prompt":
                return {"frame_index": 0, "outputs": outputs() if request.get("text") == "fish" else {"out_obj_ids": np.array([], int)}}
            return {}

        def handle_stream_request(self, request):
            yield from frames(True, True)

    out = boxes(Sam3Engine(P(), torch_module=T).track("clip", 1, 60, 40, 200, 100, ["orange clownfish", "clownfish", "fish"]))
    assert [o["frame"] for o in out] == [0, 1]
    assert log == [("start_session", None), ("add_prompt", "orange clownfish"), ("reset_session", None), ("add_prompt", "clownfish"),
                   ("reset_session", None), ("add_prompt", "fish"), ("close_session", None)]
    log.clear()
    assert boxes(Sam3Engine(P(), torch_module=T).track("clip", 1, 60, 40, 200, 100, ["a", "b"])) == []      # nothing matches
    assert log[-1] == ("close_session", None)


def test_remote_prepare_reports_progress_and_skips_upload_when_cached(live_worker, sample_video):
    t, seen = RemoteSamTracker(live_worker), []
    t.prepare("prep1", str(sample_video), seen.append)
    assert seen and seen[-1] == 1.0 and seen == sorted(seen)
    seen2 = []
    t.prepare("prep1", str(sample_video), seen2.append)                            # cached on the worker: HEAD only
    assert seen2 == [1.0]


def _fake_predictor(matches, log):
    """matches(kwargs) -> True if that add_prompt should detect the object under the click."""
    class P:
        def handle_request(self, request):
            t = request["type"]; log.append((t, {k: v for k, v in request.items() if k in ("text", "bounding_boxes")}))
            if t == "start_session": return {"session_id": "s"}
            if t == "add_prompt":
                return {"frame_index": 0, "outputs": outputs() if matches(request) else {"out_obj_ids": np.array([], int)}}
            return {}

        def handle_stream_request(self, request):
            yield from frames(True, True)
    return P()


class _T:
    class cuda:
        is_available = staticmethod(lambda: False)


def test_generic_names_rescue_a_specific_name_the_detector_rejects():
    """Measured on a real murky frame: 'lobster' found nothing, 'sea creature' found the lobster."""
    log = []
    eng = Sam3Engine(_fake_predictor(lambda r: r.get("text") == "sea creature", log), torch_module=_T)
    stream = list(eng.track("clip", 1, 60, 40, 200, 100, ["lobster", "crab"]))
    assert [o["frame"] for o in boxes(stream)] == [0, 1]
    tried = [c[1]["text"] for c in log if c[0] == "add_prompt" and "text" in c[1]]
    assert tried == ["lobster", "crab", "sea creature"]                                  # specific first, then generic
    notes = [o["note"] for o in stream if "note" in o]
    assert notes == ["trying 'lobster'", "trying 'crab'", "trying 'sea creature'", "found with 'sea creature'"]


def test_ai_box_and_click_area_are_last_resorts_and_flagged_rough():
    log = []
    box = (.2, .3, .5, .4)
    eng = Sam3Engine(_fake_predictor(lambda r: "text" not in r and r.get("bounding_boxes") == [list(box)], log), torch_module=_T)
    stream = list(eng.track("clip", 1, 60, 40, 200, 100, ["x"], box))
    assert [o["frame"] for o in boxes(stream)] == [0, 1]
    assert any(n["note"].startswith("found with AI box") and "rough" in n["note"] for n in stream if "note" in n)
    # box + best name is tried before the box alone (it was the most accurate combination: 0.98)
    adds = [c[1] for c in log if c[0] == "add_prompt"]
    assert adds[-2] == {"text": "x", "bounding_boxes": [list(box)]} and "text" not in adds[-1]
    log.clear()
    only_click = Sam3Engine(_fake_predictor(lambda r: "text" not in r and r.get("bounding_boxes") != [list(box)], log), torch_module=_T)
    s2 = list(only_click.track("clip", 1, 100, 50, 200, 100, ["x"]))                       # no AI box at all
    cb = [c[1]["bounding_boxes"][0] for c in log if c[0] == "add_prompt" and "bounding_boxes" in c[1]][-1]
    assert abs(cb[2] - 0.085) < 1e-9 and 0 <= cb[0] <= 1 - cb[2]                           # square around the click, inside the frame
    assert any("area around your click" in n["note"] for n in s2 if "note" in n)


def test_server_forwards_notes_and_box_without_frame_offsets(tmp_path):
    class Noisy(FakeEngine):
        def track(self, clip_dir, n_frames, x, y, w, h, prompts=None, box=None):
            self.seen = (prompts, box)
            yield {"note": "trying 'a'"}
            yield {"frame": 0, "x": 1, "y": 1, "w": 5, "h": 5}
    eng = Noisy(); c = TestClient(worker_app(tmp_path, eng)); c.put("/videos/abc", content=b"d")
    body = dict(video_id="abc", frame=7, x=1, y=1, width=100, height=100, fps=25, max_frames=3, prompts=["a"], box=[.1, .1, .2, .2])
    out = [json.loads(l) for l in c.post("/track", json=body).text.splitlines()]
    assert out[0] == {"note": "trying 'a'"} and out[1]["frame"] == 7 and eng.seen == (["a"], [.1, .1, .2, .2])
