import shutil
import threading
import time

import pytest

from app.domain.models import VideoStatus

from .test_auth import Clock, browser, login, make_app


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def upload(c, sample_video, name="clip.avi"):
    vid = c.post(f"/api/videos?name={name}", content=sample_video.read_bytes()).json()["id"]
    for _ in range(100):
        if c.get(f"/api/videos/{vid}").json()["status"] != "processing":
            break
        time.sleep(0.1)
    return vid


def lock(c, vid, tab="t1"):
    r = c.post(f"/api/videos/{vid}/lock", json={"tab": tab})
    return r, ({"X-Lock-Token": r.json()["token"]} if r.status_code == 200 else None)


BOX = [{"id": 1, "frame": 0, "track": 1, "label": "Fish", "x": 5, "y": 5, "w": 40, "h": 30}]


# ------------------------------------------------------------------ one editor at a time
def test_only_one_editor_and_everyone_else_is_read_only(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video)
    ra, ha = lock(a, vid)
    assert ra.status_code == 200 and ra.json()["heartbeat_s"] == 15
    rb, _ = lock(b, vid)
    assert rb.status_code == 423 and rb.json()["holder"] == "Anemo 1"
    assert b.put(f"/api/videos/{vid}/annotations", json=BOX).status_code == 423                       # no token
    assert b.put(f"/api/videos/{vid}/annotations", json=BOX, headers={"X-Lock-Token": "guess"}).status_code == 423   # wrong token
    assert b.get(f"/api/videos/{vid}/annotations").status_code == 200                                  # reading is always fine
    assert b.get(f"/media/{vid}/video.mp4").status_code == 200
    assert a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha).status_code == 200


def test_two_browsers_on_the_same_account_are_kept_apart(app, sample_video):
    a1, _ = login(app, "anemo1"); a2, _ = login(app, "anemo1")                                        # same password, two people
    vid = upload(a1, sample_video)
    assert lock(a1, vid)[0].status_code == 200
    assert lock(a2, vid)[0].status_code == 423


def test_two_tabs_of_one_login_are_kept_apart_but_a_reload_is_not(app, sample_video):
    a, _ = login(app, "anemo1")
    vid = upload(a, sample_video)
    r1, h1 = lock(a, vid, "tab-1")
    assert lock(a, vid, "tab-2")[0].status_code == 423
    r1b, h1b = lock(a, vid, "tab-1")                                                                   # reload of the same tab
    assert r1b.status_code == 200 and h1b == h1


def test_release_lets_the_next_person_in(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    assert a.delete(f"/api/videos/{vid}/lock", headers={"X-Lock-Token": "wrong"}).status_code == 200  # wrong token: ignored
    assert lock(b, vid)[0].status_code == 423
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    assert lock(b, vid)[0].status_code == 200


def test_abandoned_lock_expires_and_the_old_editor_cannot_overwrite(app, sample_video):
    clock = Clock(); app.state.container.lock_service.clock = clock
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    clock.t += 30; assert a.put(f"/api/videos/{vid}/lock", headers=ha).status_code == 200            # heartbeat keeps it
    clock.t += 30; assert lock(b, vid)[0].status_code == 423                                           # 30 s after heartbeat: still held
    clock.t += 30                                                                                      # 60 s of silence: abandoned
    rb, hb = lock(b, vid)
    assert rb.status_code == 200
    assert b.put(f"/api/videos/{vid}/annotations", json=BOX, headers=hb).status_code == 200
    stale = a.put(f"/api/videos/{vid}/annotations", json=[], headers=ha)                               # A wakes up with old data
    assert stale.status_code == 423 and stale.json()["holder"] == "Anemo 2"
    assert len(b.get(f"/api/videos/{vid}/annotations").json()) == 1                                    # B's work survived
    assert a.put(f"/api/videos/{vid}/lock", headers=ha).status_code == 423                             # A's editor learns it lost the lock


def test_a_sleeping_tab_that_nobody_replaced_can_still_save(app, sample_video):
    clock = Clock(); app.state.container.lock_service.clock = clock
    a, _ = login(app, "anemo1")
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    clock.t += 600                                                                                     # hidden tab: timers were throttled
    assert a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha).status_code == 200


def test_admin_can_force_unlock_and_members_cannot(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2"); admin, _ = login(app, "ivor")
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    assert b.post(f"/api/videos/{vid}/lock/force").status_code == 403
    assert admin.post(f"/api/videos/{vid}/lock/force").status_code == 200
    assert a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha).status_code == 423
    assert lock(b, vid)[0].status_code == 200


def test_library_shows_who_is_editing(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video); lock(a, vid)
    row = lambda c: next(v for v in c.get("/api/videos").json() if v["id"] == vid)
    assert row(a)["editing_by"] == "Anemo 1" and row(a)["editing_me"] is True
    assert row(b)["editing_by"] == "Anemo 1" and row(b)["editing_me"] is False
    assert b.get(f"/api/videos/{vid}/lock").json() == {"holder": "Anemo 1", "mine": False}


def test_bulk_changes_wait_for_editors(app, sample_video):
    a, _ = login(app, "anemo1"); admin, _ = login(app, "ivor")
    vid = upload(a, sample_video); _, ha = lock(a, vid)
    assert admin.post("/api/labels/rename", json={"old": "Fish", "new": "Fishy"}).status_code == 423
    assert admin.post("/api/labels/delete", json={"name": "Fish"}).status_code == 423
    assert admin.delete(f"/api/videos/{vid}").status_code == 423                                       # can't delete under an editor
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    assert admin.post("/api/labels/rename", json={"old": "Fish", "new": "Fishy"}).status_code == 200
    assert admin.delete(f"/api/videos/{vid}").status_code == 200


# ------------------------------------------------------------------ per-user state and attribution
def test_everyone_has_their_own_continue_where_you_left_off(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video)
    a.patch(f"/api/videos/{vid}/progress", json={"frame": 20}); b.patch(f"/api/videos/{vid}/progress", json={"frame": 45})
    assert a.get(f"/api/videos/{vid}").json()["last_frame"] == 20 and b.get(f"/api/videos/{vid}").json()["last_frame"] == 45
    row = lambda c: next(v for v in c.get("/api/videos").json() if v["id"] == vid)
    assert row(a)["last_frame"] == 20 and row(b)["last_frame"] == 45
    c3, _ = login(app, "ivor"); assert row(c3)["last_frame"] == 0 and row(c3)["last_opened"] is None   # never opened it


def test_boxes_and_history_say_who_did_what(app, sample_video):
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2")
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha)
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    _, hb = lock(b, vid)
    two = BOX + [{"id": 2, "frame": 5, "track": 2, "label": "Fish", "x": 9, "y": 9, "w": 20, "h": 20}]
    b.put(f"/api/videos/{vid}/annotations", json=two, headers=hb)                                      # echoes no "by" for box 1
    boxes = {x["id"]: x.get("by") for x in b.get(f"/api/videos/{vid}/annotations").json()}
    assert boxes == {1: "Anemo 1", 2: "Anemo 2"}                                                       # first author is kept
    events = [(e["kind"], e["actor"]) for e in a.get("/api/activity").json() if e["kind"] == "annotated"]
    assert ("annotated", "Anemo 1") in events and ("annotated", "Anemo 2") in events                   # separate rows per person
    assert ("uploaded", "Anemo 1") in [(e["kind"], e["actor"]) for e in a.get("/api/activity").json()]


# ------------------------------------------------------------------ uploads and background jobs
def test_oversized_uploads_are_refused_and_leave_nothing_behind(tmp_path, sample_video):
    app = make_app(tmp_path, max_upload_bytes=1000)
    a, _ = login(app, "anemo1")
    r = a.post("/api/videos?name=big.avi", content=sample_video.read_bytes())
    assert r.status_code == 413
    assert a.get("/api/videos").json() == []
    assert not any((tmp_path / "d" / "videos").iterdir())


def test_interrupted_conversions_are_resumed_after_a_restart(app, sample_video):
    c = app.state.container; vs = c.video_service
    a, _ = login(app, "anemo1")
    vid = upload(a, sample_video)
    other = upload(a, sample_video, "gone.avi")
    for v, keep in ((vid, True), (other, False)):                                                      # pretend the server died mid-conversion
        video = vs.get(v); video.status = VideoStatus.PROCESSING; vs.videos.save(video)
    shutil.copy(sample_video, c.video_service.storage.video_file(vid).parent / "original.avi")
    assert vs.resume_processing(c.jobs.submit) == 1
    for _ in range(100):
        if vs.get(vid).status != VideoStatus.PROCESSING: break
        time.sleep(0.1)
    assert vs.get(vid).status == VideoStatus.READY
    assert vs.get(other).status == VideoStatus.ERROR and "restart" in vs.get(other).error


def test_job_queue_never_runs_more_than_the_limit(tmp_path):
    from app.services.jobs import JobQueue
    q, running, peak, lk = JobQueue(2), [0], [0], threading.Lock()

    def job():
        with lk: running[0] += 1; peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lk: running[0] -= 1
    for f in [q.submit(job) for _ in range(8)]: f.result()
    assert peak[0] == 2


def test_failing_job_does_not_kill_the_queue():
    from app.services.jobs import JobQueue
    q = JobQueue(1); q.submit(lambda: 1 / 0).result()
    assert q.submit(lambda: None).result() is None


# ------------------------------------------------------------------ five people at once
def test_five_people_saving_and_browsing_at_once(app, sample_video):
    owners = [login(app, pw)[0] for pw in ("ivor", "anemo1", "anemo1", "anemo2", "anemo2")]
    vids = [upload(c, sample_video, f"v{i}.avi") for i, c in enumerate(owners)]
    errors, lk = [], threading.Lock()

    def work(i):
        c, vid = owners[i], vids[i]
        try:
            _, h = lock(c, vid, f"tab{i}")
            for n in range(1, 8):
                boxes = [{"id": k, "frame": k, "track": 1, "label": "Fish", "x": 5, "y": 5, "w": 30, "h": 30} for k in range(1, n + 1)]
                assert c.put(f"/api/videos/{vid}/annotations", json=boxes, headers=h).status_code == 200
                assert c.patch(f"/api/videos/{vid}/progress", json={"frame": n}).status_code == 200
                assert c.get("/api/videos").status_code == 200 and c.get("/api/activity").status_code == 200
                assert c.put(f"/api/videos/{vid}/lock", headers=h).status_code == 200
        except Exception as e:  # noqa: BLE001
            with lk: errors.append(f"user {i}: {e!r}")
    ts = [threading.Thread(target=work, args=(i,)) for i in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errors == []
    for c, vid in zip(owners, vids):
        assert len(c.get(f"/api/videos/{vid}/annotations").json()) == 7                                # nobody's work was lost


# ------------------------------------------------------------------ live processing percentage
def test_processing_reports_a_rising_percentage(tmp_path, sample_video):
    from app.infrastructure.ffmpeg import FfmpegVideoProcessor
    seen = []
    FfmpegVideoProcessor().process(sample_video, tmp_path / "v.mp4", tmp_path / "t.jpg", seen.append)
    assert seen and seen == sorted(seen) and seen[-1] >= 98 and all(0 <= p <= 100 for p in seen)


def test_api_exposes_progress_while_processing_and_clears_it(app, sample_video):
    vs = app.state.container.video_service
    a, _ = login(app, "anemo1")
    vid = upload(a, sample_video)
    assert a.get(f"/api/videos/{vid}").json()["progress"] == 0                                         # finished: nothing in flight
    vs._progress[vid] = 42.46                                                                           # as a running conversion would
    assert a.get(f"/api/videos/{vid}").json()["progress"] == 42.5
    assert next(v for v in a.get("/api/videos").json() if v["id"] == vid)["progress"] == 42.5
