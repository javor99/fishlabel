import json

from .conftest import FakeTracker, make_client, upload_and_wait


def lines(r):
    """Box lines only (the stream starts with a {"prompt": ...} info line)."""
    return [d for d in (json.loads(l) for l in r.text.splitlines() if l.strip()) if "frame" in d]


def test_streams_first_box_then_tracks_within_limit(tmp_path, sample_video):
    t = FakeTracker()
    with make_client(tmp_path, t, max_seconds=1.0) as c:           # 25 fps video, 50 frames
        v = upload_and_wait(c, sample_video)
        r = c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 5, "x": 100, "y": 80})
        out = lines(r)
        assert r.headers["content-type"].startswith("application/x-ndjson")
        assert out[0]["frame"] == 5 and len(out) == 26           # clicked frame + 1 s (25 frames)
        assert [o["frame"] for o in out] == list(range(5, 31))
        assert t.requests[0].max_frames == 25 and t.closed


def test_tracking_stops_at_end_of_video(tmp_path, sample_video):
    with make_client(tmp_path, FakeTracker(), max_seconds=10) as c:
        v = upload_and_wait(c, sample_video)
        out = lines(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 45, "x": 50, "y": 50}))
        assert out[-1]["frame"] == 49 and len(out) == 5


def test_service_enforces_limit_even_if_tracker_overshoots(tmp_path, sample_video):
    class Greedy(FakeTracker):
        def track(self, req):
            from app.domain.models import TrackedBox
            for i in range(1000):
                yield TrackedBox(req.frame + i, 0, 0, 5, 5)
    with make_client(tmp_path, Greedy(), max_seconds=1.0) as c:
        v = upload_and_wait(c, sample_video)
        assert len(lines(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 5, "y": 5}))) == 26


def test_errors(tmp_path, sample_video):
    with make_client(tmp_path, FakeTracker(nothing=True)) as c:
        v = upload_and_wait(c, sample_video); url = f"/api/videos/{v['id']}/assist/track"
        r = c.post(url, json={"frame": 0, "x": 10, "y": 10})                              # nothing found: stream already open
        assert r.status_code == 200 and events(r)[-1]["kind"] == "nothing_found" and "No " in events(r)[-1]["error"]
        assert c.post(url, json={"frame": 0, "x": 9999, "y": 10}).status_code == 422     # outside video
        assert c.post(url, json={"frame": 999, "x": 10, "y": 10}).status_code == 422     # bad frame
        assert c.post("/api/videos/nope/assist/track", json={"frame": 0, "x": 1, "y": 1}).status_code == 404
    with make_client(tmp_path / "x") as c:                                                # no worker configured
        assert c.get("/api/assist/status").json()["available"] is False
        v = upload_and_wait(c, sample_video)
        assert c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 1, "y": 1}).status_code == 503


def test_status(tmp_path):
    with make_client(tmp_path, FakeTracker()) as c:
        assert c.get("/api/assist/status").json() == {"available": True, "model": "fake", "device": "cpu", "detail": None, "max_seconds": 1.0,
                                                       "describer": {"enabled": False, "model": None}}


def test_prompt_is_forwarded_and_trimmed(tmp_path, sample_video):
    t = FakeTracker()
    with make_client(tmp_path, t) as c:
        v = upload_and_wait(c, sample_video)
        c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 20, "y": 20, "prompt": "  shark "})
        c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 20, "y": 20})
        assert [r.prompt for r in t.requests] == ["shark", None]


class FakeDescriber:
    available = True

    def __init__(self, answer=("clownfish",), fail=None, box=None):
        self.answer, self.fail, self.calls, self.box = answer, fail, [], box

    def status(self):
        return {"enabled": True, "model": "fake-vlm"}

    def describe(self, image, x, y, w, h):
        self.calls.append((image[:2], x, y, w, h))
        if self.fail:
            raise self.fail
        from app.domain.models import Description
        return Description(list(self.answer), self.box)


def events(r):
    return [json.loads(l) for l in r.text.splitlines() if l.strip()]


def info_line(r):
    return next(e for e in events(r) if "prompt" in e)


def test_click_without_typed_prompt_is_described_by_the_vlm_and_used_as_sam_prompt(tmp_path, sample_video):
    t, d = FakeTracker(), FakeDescriber(("brain coral", "coral"))
    with make_client(tmp_path, t, describer=d) as c:
        v = upload_and_wait(c, sample_video)
        r = c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 3, "x": 100, "y": 60})
        assert info_line(r) == {"prompt": "brain coral", "prompts": ["brain coral", "coral"], "described": True, "box": None}
        assert t.requests[0].prompts == ["brain coral", "coral"] and t.requests[0].prompt == "brain coral"
        assert d.calls[0][0] == b"\xff\xd8" and d.calls[0][1:] == (100, 60, 320, 180)      # real JPEG, click + size passed
        assert c.get("/api/assist/status").json()["describer"] == {"enabled": True, "model": "fake-vlm"}


def test_typed_prompt_skips_the_vlm_so_no_frame_leaves_the_machine(tmp_path, sample_video):
    t, d = FakeTracker(), FakeDescriber()
    with make_client(tmp_path, t, describer=d) as c:
        v = upload_and_wait(c, sample_video)
        r = c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 20, "y": 20, "prompt": "shark"})
        assert info_line(r) == {"prompt": "shark", "prompts": ["shark"], "described": False, "box": None} and d.calls == []


def test_vlm_failure_is_reported_not_silently_replaced(tmp_path, sample_video):
    from app.domain.errors import UpstreamError
    with make_client(tmp_path, FakeTracker(), describer=FakeDescriber(fail=UpstreamError("OpenAI 401: bad key"))) as c:
        v = upload_and_wait(c, sample_video)
        r = c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 20, "y": 20})
        last = events(r)[-1]
        assert r.status_code == 200 and last["kind"] == "upstream" and "bad key" in last["error"]
        assert not lines(r)                                                   # and no boxes were produced


def test_stream_starts_immediately_and_reports_real_stages_in_order(tmp_path, sample_video):
    with make_client(tmp_path, FakeTracker(), describer=FakeDescriber(("shark",))) as c:
        v = upload_and_wait(c, sample_video)
        ev = events(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 2, "x": 50, "y": 50}))
        stages = [e["stage"] for e in ev if "stage" in e]
        assert ev[0] == {"stage": "starting"} and stages[:2] == ["starting", "describing"] and stages[-1] == "finding"
        order = [next(k for k in ("stage", "prompt", "frame") if k in e) + (":" + e["stage"] if "stage" in e else "") for e in ev]
        assert order.index("prompt") < order.index("stage:finding") < order.index("frame")


def test_prepare_runs_in_background_and_reports_progress(tmp_path, sample_video):
    import time

    class Slow(FakeTracker):
        def prepare(self, video_id, path, on_progress=None):
            self.prepared = path
            for p in (0.3, 0.7, 1.0):
                on_progress(p); time.sleep(0.05)

    t = Slow()
    with make_client(tmp_path, t) as c:
        v = upload_and_wait(c, sample_video)
        assert c.get(f"/api/videos/{v['id']}/assist/prepare").json()["state"] == "idle"
        assert c.post(f"/api/videos/{v['id']}/assist/prepare").json()["state"] in ("preparing", "ready")
        for _ in range(60):
            st = c.get(f"/api/videos/{v['id']}/assist/prepare").json()
            if st["state"] == "ready": break
            time.sleep(0.05)
        assert st == {"state": "ready", "pct": 1.0, "detail": ""} and t.prepared.endswith(".mp4")
        assert c.post(f"/api/videos/{v['id']}/assist/prepare").json()["state"] == "ready"       # idempotent
    with make_client(tmp_path / "off") as c:                                                    # no worker configured
        v = upload_and_wait(c, sample_video)
        assert c.post(f"/api/videos/{v['id']}/assist/prepare").status_code == 503


def test_upload_failure_is_an_error_event_not_a_hang(tmp_path, sample_video):
    from app.domain.errors import TrackerUnavailable

    class Broken(FakeTracker):
        def prepare(self, *a, **k): raise TrackerUnavailable("SAM worker unreachable: ConnectError")
    with make_client(tmp_path, Broken()) as c:
        v = upload_and_wait(c, sample_video)
        last = events(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 20, "y": 20, "prompt": "x"}))[-1]
        assert last["kind"] == "upstream" and "unreachable" in last["error"]


def test_big_videos_get_a_light_same_frames_proxy(tmp_path, sample_video):
    import subprocess
    with make_client(tmp_path, FakeTracker()) as c:
        svc = c.app.state.container.video_service
        v = upload_and_wait(c, sample_video)
        assert svc.ensure_proxy(v["id"]) == svc.media_path(v["id"], "video")       # small video: reused as is, no transcode
        svc.PROXY_MAX_SIDE = 160                                                    # pretend 320x180 is "too big"
        proxy = svc.ensure_proxy(v["id"])
        assert proxy.name == "proxy.mp4" and proxy.exists()
        info = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height,nb_read_frames", "-of", "csv=p=0", str(proxy)], capture_output=True, text=True).stdout.strip()
        assert info == "160,90,50"                                                  # same 50 frames, half size


def test_ai_box_reaches_the_tracker_and_tracker_notes_become_progress_events(tmp_path, sample_video):
    from app.domain.models import TrackNote, TrackedBox

    class Searching(FakeTracker):
        def track(self, req):
            self.requests.append(req)
            yield TrackNote("trying 'lobster'")
            yield TrackNote("found with 'sea creature'")
            yield TrackedBox(req.frame, 1, 1, 5, 5)
    t = Searching()
    with make_client(tmp_path, t, describer=FakeDescriber(("lobster",), box=(.1, .2, .3, .4))) as c:
        v = upload_and_wait(c, sample_video)
        ev = events(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 2, "x": 50, "y": 50}))
        assert t.requests[0].box == (.1, .2, .3, .4)
        details = [e["detail"] for e in ev if e.get("detail")]
        assert details[-2:] == ["trying 'lobster'", "found with 'sea creature'"] and len(lines(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 2, "x": 50, "y": 50}))) >= 1


def test_glitchy_tracker_output_is_smoothed_before_it_reaches_the_user(tmp_path, sample_video):
    from app.domain.models import TrackedBox

    class Glitchy(FakeTracker):
        def track(self, req):
            self.requests.append(req)
            for i in range(21):
                big = i in (5, 9, 10)                                                    # SAM briefly grabs a region 5x taller
                yield TrackedBox(req.frame + i, 100, 60 if not big else -40, 40, 30 if not big else 150)
    with make_client(tmp_path, Glitchy(), max_seconds=1) as c:
        v = upload_and_wait(c, sample_video)
        out = lines(c.post(f"/api/videos/{v['id']}/assist/track", json={"frame": 0, "x": 110, "y": 70, "prompt": "x"}))
        heights = [b["h"] for b in out]
        assert len(out) == 21 and max(heights) < 36 and min(heights) > 26             # no 5x spikes, no sudden steps
