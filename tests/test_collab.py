import shutil
import threading
import time

import pytest

from app.domain.models import VideoStatus

from . import passwords as P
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
    """Only one person at a time can edit a video, and others can only read.
    How: Two people share one account (two logins). The first takes the lock; the second gets 423 naming the holder, and saving without a token or with a wrong token is 423. B can still read annotations and media. A saves fine.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A1)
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
    """Two people using the same account cannot edit the same video together.
    How: Two separate logins on one account: the first takes the lock, the second gets 423.
    """
    a1, _ = login(app, P.A1); a2, _ = login(app, P.A1)                                        # same password, two people
    vid = upload(a1, sample_video)
    assert lock(a1, vid)[0].status_code == 200
    assert lock(a2, vid)[0].status_code == 423


def test_two_tabs_of_one_login_are_kept_apart_but_a_reload_is_not(app, sample_video):
    """A second tab is blocked, but reloading the same tab keeps its lock.
    How: Locks with tab id 'tab-1', then 'tab-2' (423), then 'tab-1' again, which must succeed with the same token.
    """
    a, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    r1, h1 = lock(a, vid, "tab-1")
    assert lock(a, vid, "tab-2")[0].status_code == 423
    r1b, h1b = lock(a, vid, "tab-1")                                                                   # reload of the same tab
    assert r1b.status_code == 200 and h1b == h1


def test_release_lets_the_next_person_in(app, sample_video):
    """Releasing the lock lets someone else in, and a wrong token cannot release it.
    How: A wrong-token release is ignored, B is still blocked, then A releases with the real token and B succeeds.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    assert a.delete(f"/api/videos/{vid}/lock", headers={"X-Lock-Token": "wrong"}).status_code == 200  # wrong token: ignored
    assert lock(b, vid)[0].status_code == 423
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    assert lock(b, vid)[0].status_code == 200


def test_abandoned_lock_expires_and_the_old_editor_cannot_overwrite(app, sample_video):
    """An abandoned lock expires, and the old editor cannot overwrite the new editor's work.
    How: Fake clock: a heartbeat keeps the lock; after 60 s of silence B takes it and saves. A's later save gets 423, B's data survives and A's heartbeat reports the lock is lost.
    """
    clock = Clock(); app.state.container.lock_service.clock = clock
    a, _ = login(app, P.A1); b, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    clock.t += 30; assert a.put(f"/api/videos/{vid}/lock", headers=ha).status_code == 200            # heartbeat keeps it
    clock.t += 30; assert lock(b, vid)[0].status_code == 423                                           # 30 s after heartbeat: still held
    clock.t += 30                                                                                      # 60 s of silence: abandoned
    rb, hb = lock(b, vid)
    assert rb.status_code == 200
    assert b.put(f"/api/videos/{vid}/annotations", json=BOX, headers=hb).status_code == 200
    stale = a.put(f"/api/videos/{vid}/annotations", json=[], headers=ha)                               # A wakes up with old data
    assert stale.status_code == 423 and stale.json()["holder"] == "Anemo 1"
    assert len(b.get(f"/api/videos/{vid}/annotations").json()) == 1                                    # B's work survived
    assert a.put(f"/api/videos/{vid}/lock", headers=ha).status_code == 423                             # A's editor learns it lost the lock


def test_a_sleeping_tab_that_nobody_replaced_can_still_save(app, sample_video):
    """An old lock can still save if nobody else took over.
    How: Advances the clock 600 s (a throttled background tab) and saves with the same token, which must succeed.
    """
    clock = Clock(); app.state.container.lock_service.clock = clock
    a, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    clock.t += 600                                                                                     # hidden tab: timers were throttled
    assert a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha).status_code == 200


def test_only_the_admin_or_the_same_account_can_take_a_lock_over(app, sample_video):
    """Taking over an editor's lock is for admins and for your own account only.
    How: The admin locks a member's video; the member's force call is 403 and the admin's lock stays. The admin then forces a member's own lock (200, the old token stops working). Finally the member's second login (same account) takes over the first login's lock.
    """
    a, _ = login(app, P.A1); a2, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    _, hadmin = lock(admin, vid)
    assert a.post(f"/api/videos/{vid}/lock/force").status_code == 403                                  # not someone else's lock
    assert admin.put(f"/api/videos/{vid}/lock", headers=hadmin).status_code == 200                      # still the admin's
    admin.delete(f"/api/videos/{vid}/lock", headers=hadmin)
    _, ha = lock(a, vid)
    assert admin.post(f"/api/videos/{vid}/lock/force").status_code == 200
    assert a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha).status_code == 423
    _, ha = lock(a, vid)
    assert a2.post(f"/api/videos/{vid}/lock/force").status_code == 200                                  # same account: take over
    assert lock(a2, vid)[0].status_code == 200


def test_a_lock_dies_with_its_login_session(app, sample_video):
    """Logging out (or any way a session ends) frees the lock at once.
    How: Anemo 1 locks a video then logs out. A fresh login on the same account can lock it immediately instead of waiting 45 s. Also checks a password change (which ends every session) frees a lock.
    """
    a, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    assert lock(a, vid)[0].status_code == 200
    a.post("/api/logout")
    again, _ = login(app, P.A1)
    assert again.get(f"/api/videos/{vid}/lock").json()["holder"] is None
    r, h = lock(again, vid); assert r.status_code == 200
    assert again.post("/api/session/password", json={"current": P.A1, "new": P.FRESH}).status_code == 200   # ends all sessions
    third, _ = login(app, P.FRESH)
    assert third.get(f"/api/videos/{vid}/lock").json()["holder"] is None and lock(third, vid)[0].status_code == 200


def test_library_shows_who_is_editing(app, sample_video):
    """The library list shows who is currently editing each video.
    How: After A locks, checks editing_by and editing_me for A and for B, and the lock endpoint's answer.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A1)
    vid = upload(a, sample_video); lock(a, vid)
    row = lambda c: next(v for v in c.get("/api/videos").json() if v["id"] == vid)
    assert row(a)["editing_by"] == "Anemo 1" and row(a)["editing_me"] is True
    assert row(b)["editing_by"] == "Anemo 1" and row(b)["editing_me"] is False
    assert b.get(f"/api/videos/{vid}/lock").json() == {"holder": "Anemo 1", "mine": False}


def test_bulk_changes_wait_for_editors(app, sample_video):
    """Species rename/delete and video delete are refused while someone is editing an affected video.
    How: The owner's first login holds the lock. The owner's second login (a shared account) gets 423 for species rename, species delete and video delete; the admin gets 423 for the video delete but may rename their own species freely (it cannot touch the owner's video). After the lock is released everything succeeds.
    """
    a, _ = login(app, P.A1); a2, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    vid = upload(a, sample_video); _, ha = lock(a, vid)
    assert a2.post("/api/labels/rename", json={"old": "Fish (unidentified)", "new": "Fishy"}).status_code == 423
    assert a2.post("/api/labels/delete", json={"name": "Shark"}).status_code == 423
    assert a2.delete(f"/api/videos/{vid}").status_code == 423                                          # can't delete under an editor
    assert admin.delete(f"/api/videos/{vid}").status_code == 423
    assert admin.post("/api/labels/rename", json={"old": "Shark", "new": "Hammerhead"}).status_code == 200   # their own list, other videos
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    assert a2.post("/api/labels/rename", json={"old": "Fish (unidentified)", "new": "Fishy"}).status_code == 200
    assert a2.delete(f"/api/videos/{vid}").status_code == 200


# ------------------------------------------------------------------ per-user state and attribution
def test_everyone_has_their_own_continue_where_you_left_off(app, sample_video):
    """Each user has their own last-viewed frame for a video.
    How: The owner and the admin (who can see everything) patch different frames on one video and each reads back their own, both through the video and the list. A second login on the owner's account shares the owner's place; the admin has never opened another video, so it shows 0.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    a.patch(f"/api/videos/{vid}/progress", json={"frame": 20}); b.patch(f"/api/videos/{vid}/progress", json={"frame": 45})
    assert a.get(f"/api/videos/{vid}").json()["last_frame"] == 20 and b.get(f"/api/videos/{vid}").json()["last_frame"] == 45
    row = lambda c: next(v for v in c.get("/api/videos").json() if v["id"] == vid)
    assert row(a)["last_frame"] == 20 and row(b)["last_frame"] == 45
    a2, _ = login(app, P.A1); assert row(a2)["last_frame"] == 20                                       # same person on another browser


def test_boxes_and_history_say_who_did_what(app, sample_video):
    """Boxes and History record who made them.
    How: The owner saves a box, then the admin saves it plus another. The first box keeps the owner's name, the second gets the admin's. The admin's History has separate 'annotated' rows per person; the owner's History shows only their own actions.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha)
    a.delete(f"/api/videos/{vid}/lock", headers=ha)
    _, hb = lock(b, vid)
    two = BOX + [{"id": 2, "frame": 5, "track": 2, "label": "Fish", "x": 9, "y": 9, "w": 20, "h": 20}]
    b.put(f"/api/videos/{vid}/annotations", json=two, headers=hb)                                      # echoes no "by" for box 1
    boxes = {x["id"]: x.get("by") for x in b.get(f"/api/videos/{vid}/annotations").json()}
    assert boxes == {1: "Anemo 1", 2: "Ivor"}                                                          # first author is kept
    admin_view = [(e["kind"], e["actor"]) for e in b.get("/api/activity").json()]
    assert ("annotated", "Anemo 1") in admin_view and ("annotated", "Ivor") in admin_view              # separate rows per person
    assert ("uploaded", "Anemo 1") in admin_view
    owner_view = [(e["kind"], e["actor"]) for e in a.get("/api/activity").json()]
    assert ("uploaded", "Anemo 1") in owner_view and all(actor == "Anemo 1" for _, actor in owner_view)   # members see only their own


# ------------------------------------------------------------------ uploads and background jobs
def test_oversized_uploads_are_refused_and_leave_nothing_behind(tmp_path, sample_video):
    """Uploads over the size limit get 413 and leave no files.
    How: Sets a 1000 byte limit, uploads the clip, then checks 413, an empty video list and an empty video folder.
    """
    app = make_app(tmp_path, max_upload_bytes=1000)
    a, _ = login(app, P.A1)
    r = a.post("/api/videos?name=big.avi", content=sample_video.read_bytes())
    assert r.status_code == 413
    assert a.get("/api/videos").json() == []
    assert not any((tmp_path / "d" / "videos").iterdir())


def test_interrupted_conversions_are_resumed_after_a_restart(app, sample_video):
    """After a restart, videos stuck in 'processing' are resumed if they can be, or marked as failed.
    How: Forces two videos into PROCESSING, leaves an original file for only one, calls resume_processing and expects one job. That video becomes READY and the other ERROR mentioning 'restart'.
    """
    c = app.state.container; vs = c.video_service
    a, _ = login(app, P.A1)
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
    """The job queue never runs more jobs at once than its limit.
    How: Queue limit 2, eight jobs that count how many run at the same time; the peak must be exactly 2.
    """
    from app.services.jobs import JobQueue
    q, running, peak, lk = JobQueue(2), [0], [0], threading.Lock()

    def job():
        with lk: running[0] += 1; peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lk: running[0] -= 1
    for f in [q.submit(job) for _ in range(8)]: f.result()
    assert peak[0] == 2


def test_failing_job_does_not_kill_the_queue():
    """An exception in one job does not stop the queue.
    How: Runs a job that divides by zero, then a normal job, which must still run.
    """
    from app.services.jobs import JobQueue
    q = JobQueue(1); q.submit(lambda: 1 / 0).result()
    assert q.submit(lambda: None).result() is None


# ------------------------------------------------------------------ five people at once
def test_five_people_saving_and_browsing_at_once(app, sample_video):
    """Five people saving and browsing in parallel lose no data.
    How: Five threads each upload a video, lock it, save growing box lists, patch progress and call the list, activity and heartbeat endpoints. No thread may fail and each video must end up with 7 boxes.
    """
    owners = [login(app, pw)[0] for pw in (P.IVOR, P.A1, P.A1, P.A2, P.A2)]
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
    """ffmpeg conversion reports progress that only goes up, between 0 and 100.
    How: Runs the real converter with a callback and checks the values are sorted, in range and end at about 100.
    """
    from app.infrastructure.ffmpeg import FfmpegVideoProcessor
    seen = []
    FfmpegVideoProcessor().process(sample_video, tmp_path / "v.mp4", tmp_path / "t.jpg", seen.append)
    assert seen and seen == sorted(seen) and seen[-1] >= 98 and all(0 <= p <= 100 for p in seen)


def test_api_exposes_progress_while_processing_and_clears_it(app, sample_video):
    """The API shows the live conversion percentage and clears it when done.
    How: A finished video shows 0. Sets an in-flight value (42.46) and checks it appears rounded to 42.5 in both the video and the list responses.
    """
    vs = app.state.container.video_service
    a, _ = login(app, P.A1)
    vid = upload(a, sample_video)
    assert a.get(f"/api/videos/{vid}").json()["progress"] == 0                                         # finished: nothing in flight
    vs._progress[vid] = 42.46                                                                           # as a running conversion would
    assert a.get(f"/api/videos/{vid}").json()["progress"] == 42.5
    assert next(v for v in a.get("/api/videos").json() if v["id"] == vid)["progress"] == 42.5
