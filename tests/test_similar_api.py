import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.ports import SimilaritySearcher
from app.main import create_app

from .conftest import FakeTracker, upload_and_wait


class FakeSearcher(SimilaritySearcher):
    """Pretends to be the GPU worker: two polls of progress, then done."""
    def __init__(self, candidates):
        self.candidates, self.specs, self.polls, self.cancelled = candidates, [], 0, []

    def start(self, spec):
        self.specs.append(spec)
        return "remote1"

    def poll(self, remote_id, since):
        self.polls += 1
        th = {"t_pos": .8, "t_neg": .4, "default": .6, "floor": .5, "low_confidence": False}
        if self.polls == 1:
            return {"state": "running", "error": None, "progress": {"done_s": 1.0, "total_s": 2.0, "pct": 50.0, "eta_s": 1},
                    "thresholds": th, "candidates": self.candidates[:2], "next": 2}
        return {"state": "done", "error": None, "progress": {"done_s": 2.0, "total_s": 2.0, "pct": 100.0, "eta_s": 0},
                "thresholds": th, "candidates": self.candidates[since:], "next": len(self.candidates)}

    def cancel(self, remote_id):
        self.cancelled.append(remote_id)


def cand(t, score): return {"t": t, "score": score, "prob": .9, "box": [10, 10, 40, 30], "thumb": "AAAA"}


def make(tmp_path, searcher):
    return TestClient(create_app(Settings(data_dir=tmp_path / "d", static_dir=tmp_path, auth_enabled=False, scrypt_n=16), tracker=FakeTracker(), searcher=searcher))


def seed(c, sample_video):
    v = upload_and_wait(c, sample_video)
    boxes = [{"id": i, "frame": i, "track": 7, "label": "Lobster", "x": 5, "y": 5, "w": 40, "h": 30} for i in range(6)]
    c.put(f"/api/videos/{v['id']}/annotations", json=boxes)
    return v["id"]


def wait_done(c, sid):
    for _ in range(200):
        r = c.get(f"/api/similar/{sid}").json()
        if r["scan"]["state"] in ("done", "error", "cancelled"):
            return r
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def test_whole_scan_lifecycle_reports_scenes_in_seconds_not_frames(tmp_path, sample_video):
    """The whole similar-search flow: start, wait, and see scenes with times in seconds.
    How: A fake worker returns candidates. Checks the spec sent to the worker (interval, size, fps, references), progress, the merged scene (start, end, duration, jump frame, thumbnail), screen times with and without the reference, and a lower threshold gives more time.
    """
    s = FakeSearcher([cand(.1, .9), cand(1.5, .8), cand(1.75, .85), cand(.6, .55)])
    with make(tmp_path, s) as c:
        vid = seed(c, sample_video)
        sid = c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5}).json()["id"]
        r = wait_done(c, sid)
        spec = s.specs[0]
        assert spec["interval_s"] == .5 and (spec["width"], spec["height"], spec["fps"]) == (320, 180, 25.0)
        assert len(spec["references"]) == 6 and spec["references"][0] == {"frame": 0, "box": [5, 5, 40, 30]}
        assert r["scan"]["state"] == "done" and r["scan"]["progress"]["pct"] == 100.0 and r["scan"]["label"] == "Lobster"
        assert r["threshold"] == .6 and r["thresholds"]["default"] == .6
        [scene] = r["scenes"]                                                    # reference scene hidden; the .55 hit is below .6
        assert (scene["start"], scene["end"], scene["duration"]) == (1.25, 2.0, .75) and scene["frame"] == 44   # seconds + a jump target
        assert scene["best"]["thumb"] == "AAAA" and r["screen_time_s"] == .75 and r["video_duration_s"] == 2.0
        assert r["reference_screen_time_s"] == .35                                  # the track you started from is reported separately
        assert "frames" not in str(r["scan"]["progress"])                          # progress is in seconds

        everything = c.get(f"/api/similar/{sid}?include_reference=true").json()
        assert len(everything["scenes"]) == 2 and everything["scenes"][0]["is_reference"] and everything["screen_time_s"] == 1.1
        low = c.get(f"/api/similar/{sid}?threshold=0.5&include_reference=true").json()   # sensitivity slider: lower threshold -> more time
        assert low["threshold"] == .5 and low["scenes"][0]["duration"] > everything["scenes"][0]["duration"]


def test_feedback_listing_and_delete(tmp_path, sample_video):
    """Accept/reject feedback is saved, listed and deleted correctly.
    How: Sets a verdict, clears it, rejects an invalid verdict (422), checks the search list row and History entry, then deletes and expects 404.
    """
    with make(tmp_path, FakeSearcher([cand(1.0, .9)])) as c:
        vid = seed(c, sample_video)
        sid = c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5}).json()["id"]
        scene = wait_done(c, sid)["proposals"][0]
        assert scene["verdict"] is None
        c.post(f"/api/similar/{sid}/feedback", json={"start": scene["start"], "verdict": "accept"})
        assert c.get(f"/api/similar/{sid}").json()["proposals"][0]["verdict"] == "accept"
        c.post(f"/api/similar/{sid}/feedback", json={"start": scene["start"], "verdict": None})
        assert c.get(f"/api/similar/{sid}").json()["proposals"][0]["verdict"] is None
        assert c.post(f"/api/similar/{sid}/feedback", json={"start": 1, "verdict": "maybe"}).status_code == 422
        [row] = c.get(f"/api/videos/{vid}/similar").json()
        assert (row["label"], row["state"], row["scenes"], row["screen_time_s"]) == ("Lobster", "done", 1, 0.5)
        assert "similar_search" in [e["kind"] for e in c.get("/api/activity").json()]
        assert c.delete(f"/api/similar/{sid}").json() == {"ok": True} and c.get(f"/api/similar/{sid}").status_code == 404


def test_bad_requests(tmp_path, sample_video):
    """Invalid search requests are rejected.
    How: An unknown track and a too small interval give 422, an unknown video 404, and an app with no worker gives 503.
    """
    with make(tmp_path, FakeSearcher([])) as c:
        vid = seed(c, sample_video)
        assert c.post(f"/api/videos/{vid}/similar", json={"track": 99}).status_code == 422          # no such track
        assert c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": 0.1}).status_code == 422
        assert c.post("/api/videos/nope/similar", json={"track": 7}).status_code == 404
    with TestClient(create_app(Settings(data_dir=tmp_path / "off", static_dir=tmp_path, auth_enabled=False, scrypt_n=16), tracker=FakeTracker())) as c:   # no worker
        vid = seed(c, sample_video)
        assert c.post(f"/api/videos/{vid}/similar", json={"track": 7}).status_code == 503


def test_a_worker_failure_becomes_a_readable_error(tmp_path, sample_video):
    """A worker error shows up as a readable error on the search.
    How: The fake worker returns an error state and the API must show the message and no scenes.
    """
    class Failing(FakeSearcher):
        def poll(self, remote_id, since):
            return {"state": "error", "error": "RuntimeError: CUDA out of memory", "progress": {"done_s": 0, "total_s": 2, "pct": 0, "eta_s": None},
                    "thresholds": None, "candidates": [], "next": 0}
    with make(tmp_path, Failing([])) as c:
        vid = seed(c, sample_video)
        r = wait_done(c, c.post(f"/api/videos/{vid}/similar", json={"track": 7}).json()["id"])
        assert r["scan"]["state"] == "error" and "CUDA out of memory" in r["scan"]["error"] and r["scenes"] == []


def test_restart_resumes_running_scans_and_fails_the_ones_that_never_started(tmp_path, sample_video):
    """After a restart, running searches resume and ones that never started are failed.
    How: Saves two scans directly in the repository, calls resume() and checks one is polled again and the other is an error mentioning 'restart'.
    """
    from app.domain.models import SimilarScan
    from app.container import build_container
    cfg = Settings(data_dir=tmp_path / "d", static_dir=tmp_path, auth_enabled=False, scrypt_n=16)
    s = FakeSearcher([cand(1.0, .9)])
    cont = build_container(cfg, tracker=FakeTracker(), searcher=s)
    cont.similar_service.repo.save(SimilarScan(id="run1", video_id="v", track=1, label="X", state="running", remote_id="remote1", created=1.0))
    cont.similar_service.repo.save(SimilarScan(id="prep1", video_id="v", track=1, label="X", state="preparing", created=2.0))
    cont.similar_service.resume()
    time.sleep(0.4)
    assert cont.similar_service.repo.get("prep1").state == "error" and "restart" in cont.similar_service.repo.get("prep1").error
    assert cont.similar_service.repo.get("run1").state in ("running", "done") and s.polls >= 1


def test_reference_can_be_limited_to_part_of_the_track_and_unsure_calibration_shows_best_guesses(tmp_path, sample_video):
    """The reference can be a part of the track, and unsure calibration still shows the best guesses.
    How: Passes a time range and checks only those frames are sent. With low-confidence calibration the scenes are automatic and not empty, but an explicit threshold is respected.
    """
    class Unsure(FakeSearcher):
        def poll(self, remote_id, since):
            d = super().poll(remote_id, since)
            d["thresholds"] = {"t_pos": .5, "t_neg": .7, "default": .73, "floor": .45, "low_confidence": True}
            return d
    s = Unsure([cand(1.5, .6), cand(1.75, .55)])                        # both below the "default" .73
    with make(tmp_path, s) as c:
        vid = seed(c, sample_video)
        sid = c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5, "ref_from_s": 0.08, "ref_to_s": 0.2}).json()["id"]
        r = wait_done(c, sid)
        assert [x["frame"] for x in s.specs[0]["references"]] == [2, 3, 4]          # only the chosen part of the track (0.08-0.2 s at 25 fps)
        assert r["auto_threshold"] is True and len(r["scenes"]) == 1 and r["screen_time_s"] > 0   # best guesses, not an empty list
        assert c.get(f"/api/similar/{sid}?threshold=0.9").json()["scenes"] == []                  # an explicit threshold is honoured


def test_scenes_carry_a_box_for_every_matching_moment_and_strictness_presets_say_how_many_results_each_gives(tmp_path, sample_video):
    """Each scene includes a light box for every matching moment, and the strictness presets are calculated.
    How: Checks moments have times and boxes but no pictures, the three preset thresholds and scene counts, and that a stricter threshold gives fewer moments.
    """
    s = FakeSearcher([cand(1.0, .95), cand(1.5, .75), cand(1.75, .65)])          # th: default .6, floor .5
    with make(tmp_path, s) as c:
        vid = seed(c, sample_video)
        r = wait_done(c, c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5}).json()["id"])
        [scene] = r["scenes"]
        assert [m["t"] for m in scene["moments"]] == [1.0, 1.5, 1.75] and scene["moments"][0]["box"] == [10, 10, 40, 30]
        assert "thumb" not in scene["moments"][0]                                  # light: boxes only, no pictures
        p = r["presets"]
        assert p["balanced"]["threshold"] == .6 and p["strict"]["threshold"] == .68 and p["loose"]["threshold"] == .52
        assert (p["strict"]["scenes"], p["balanced"]["scenes"], p["loose"]["scenes"]) == (1, 1, 1)     # one merged scene at every strictness here
        tight = c.get(f"/api/similar/{r['scan']['id']}?threshold={p['strict']['threshold']}").json()
        assert tight["scenes"][0]["moments"] == scene["moments"][:1] or len(tight["scenes"][0]["moments"]) < 3        # stricter: fewer moments


def test_proposals_are_single_objects_in_video_order_each_with_its_own_verdict(tmp_path, sample_video):
    """Find-similar proposes OBJECTS (time + box), not tracks or stretches: accepting one does not decide another.
    How: Three matching moments in one stretch (1 s, 1.5 s, 2 s) become three proposals in time order; accepting the 1.5 s one leaves the others undecided.
    """
    with make(tmp_path, FakeSearcher([cand(1.0, .9), cand(1.5, .8), cand(2.0, .85)])) as c:
        vid = seed(c, sample_video)
        sid = c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5}).json()["id"]
        d = wait_done(c, sid)
        assert [p["t"] for p in d["proposals"]] == [1.0, 1.5, 2.0]
        c.post(f"/api/similar/{sid}/feedback", json={"start": 1.5, "verdict": "accept"})
        assert [p["verdict"] for p in c.get(f"/api/similar/{sid}").json()["proposals"]] == [None, "accept", None]
