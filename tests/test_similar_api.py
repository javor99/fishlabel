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


def test_listing_and_delete(tmp_path, sample_video):
    """A search is listed with its places and can be deleted.
    How: Runs a search, checks the list row and History entry, then deletes it and expects 404.
    """
    with make(tmp_path, FakeSearcher([cand(1.0, .9)])) as c:
        vid = seed(c, sample_video)
        sid = c.post(f"/api/videos/{vid}/similar", json={"track": 7, "interval_s": .5}).json()["id"]
        wait_done(c, sid)
        [row] = c.get(f"/api/videos/{vid}/similar").json()
        assert (row["label"], row["state"], row["scenes"], row["screen_time_s"]) == ("Lobster", "done", 1, 0.5)
        assert "similar_search" in [e["kind"] for e in c.get("/api/activity").json()]
        assert c.delete(f"/api/similar/{sid}").json() == {"ok": True} and c.get(f"/api/similar/{sid}").status_code == 404
