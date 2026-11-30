import time

import pytest

from . import passwords as P
from .test_auth import login, make_app
from .test_collab import BOX, lock, upload


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def per_video_requests(vid):
    """Every route that is about one video, with a call that would work for its owner."""
    return [("GET", f"/api/videos/{vid}", None), ("PATCH", f"/api/videos/{vid}", {"name": "x"}),
            ("PATCH", f"/api/videos/{vid}/progress", {"frame": 3}), ("DELETE", f"/api/videos/{vid}", None),
            ("GET", f"/media/{vid}/video.mp4", None), ("GET", f"/media/{vid}/thumb.jpg", None),
            ("GET", f"/api/videos/{vid}/annotations", None), ("PUT", f"/api/videos/{vid}/annotations", []),
            ("POST", f"/api/videos/{vid}/lock", {"tab": "t"}), ("PUT", f"/api/videos/{vid}/lock", None),
            ("GET", f"/api/videos/{vid}/lock", None), ("POST", f"/api/videos/{vid}/lock/force", None),
            ("GET", f"/api/videos/{vid}/export.csv", None), ("GET", f"/api/videos/{vid}/export.json", None),
            ("POST", f"/api/videos/{vid}/assist/prepare", None), ("GET", f"/api/videos/{vid}/assist/prepare", None),
            ("POST", f"/api/videos/{vid}/assist/track", {"frame": 0, "x": 1, "y": 1}),
            ("POST", f"/api/videos/{vid}/similar", {"track": 1}), ("GET", f"/api/videos/{vid}/similar", None)]


def test_each_person_sees_only_their_own_videos(app, sample_video):
    """The library lists only your own uploads.
    How: Two members and the admin each upload a clip. Each member's list holds exactly their own video, and the admin's holds all three with the owner's name.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2); admin, _ = login(app, P.IVOR)
    ids = {n: upload(c, sample_video, f"{n}.avi") for n, c in (("a", a), ("b", b), ("admin", admin))}
    assert [v["id"] for v in a.get("/api/videos").json()] == [ids["a"]]
    assert [v["id"] for v in b.get("/api/videos").json()] == [ids["b"]]
    rows = {v["id"]: v for v in admin.get("/api/videos").json()}
    assert set(rows) == set(ids.values()) and rows[ids["a"]]["owner"] == "Anemo 1" and rows[ids["b"]]["owner"] == "Anemo 2"
    assert "owner" not in a.get("/api/videos").json()[0]                                               # members are not shown owner names


def test_nobody_can_reach_someone_elses_video_by_any_route(app, sample_video):
    """No route leaks or changes another person's video.
    How: Anemo 1 uploads and saves a box. Anemo 2 calls every per-video route (read, write, media, export, lock, SAM, similar search) and must get 404 each time, never even a 403 or 422. The owner's video and box are unchanged afterwards.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2)
    vid = upload(a, sample_video)
    _, ha = lock(a, vid)
    a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=ha)
    for method, url, body in per_video_requests(vid):
        r = b.request(method, url, json=body)
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}"
    assert a.get(f"/api/videos/{vid}").json()["name"] == "clip"                                          # not renamed
    assert len(a.get(f"/api/videos/{vid}/annotations").json()) == 1                                    # not wiped
    assert a.put(f"/api/videos/{vid}/lock", headers=ha).status_code == 200                              # lock untouched


def test_similar_scans_belong_to_the_videos_owner(app, sample_video):
    """A search result can be read only by the video's owner.
    How: A scan id is registered for Anemo 1's video. Anemo 2 gets the guard's 404 on results, delete and feedback; the owner gets past the guard (whatever the handler then says).
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2)
    vid = upload(a, sample_video)
    sim = app.state.container.similar_service
    from app.domain.models import SimilarScan
    mk = lambda: sim.repo.save(SimilarScan(id="scan123456", video_id=vid, track=1, label="Fish", created=time.time(), reference=[], reference_range=(0, 1), params={}))
    for method, url, body in (("GET", "/api/similar/scan123456", None), ("DELETE", "/api/similar/scan123456", None),
                              ("POST", "/api/similar/scan123456/feedback", {"start": 0, "verdict": "accept"})):
        mk()                                                                                           # the owner's DELETE removes it, so re-create each round
        rb = b.request(method, url, json=body)                                                         # the guard's message, exactly
        assert rb.status_code == 404 and rb.json()["detail"] == f"video {vid} not found", url
        assert a.request(method, url, json=body).json().get("detail") != f"video {vid} not found", url   # owner gets past the guard


def test_an_unknown_video_and_someone_elses_look_identical(app, sample_video):
    """Another person's video cannot be told apart from one that does not exist.
    How: Compares the 404 status and message for a made-up id and for Anemo 1's real video, requested by Anemo 2; apart from the id echoed back they must be identical.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2)
    vid = upload(a, sample_video)
    real, fake = b.get(f"/api/videos/{vid}"), b.get("/api/videos/doesnotexist")
    assert real.status_code == fake.status_code == 404
    assert real.json()["detail"].replace(vid, "ID") == fake.json()["detail"].replace("doesnotexist", "ID")   # only the echoed id differs


def test_history_and_species_stats_are_personal(app, sample_video):
    """History and species usage only cover your own work.
    How: Anemo 1 and Anemo 2 each upload and save a box. Each sees only their own upload in History and a species count of 1; the admin's History shows both, while the admin's species counts cover only the admin's own videos (none).
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2); admin, _ = login(app, P.IVOR)
    for c in (a, b):
        vid = upload(c, sample_video); _, h = lock(c, vid)
        c.put(f"/api/videos/{vid}/annotations", json=BOX, headers=h)
    for c, name in ((a, "Anemo 1"), (b, "Anemo 2")):
        assert {e["actor"] for e in c.get("/api/activity").json()} == {name}
        assert c.get("/api/labels/usage").json()["Fish"]["videos"] == 1
    assert {e["actor"] for e in admin.get("/api/activity").json()} >= {"Anemo 1", "Anemo 2"}
    assert admin.get("/api/labels/usage").json() == {}                                                 # the admin owns no videos here


def test_videos_without_an_owner_are_admin_only(app, sample_video):
    """Videos that existed before accounts (no owner) are visible to admins only.
    How: Uploads a clip, clears its owner in the database, and checks members get 404 and an empty list while the admin still sees it.
    """
    a, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    vs = app.state.container.video_service
    v = vs.get(vid); v.created_by = None; vs.videos.save(v)
    assert a.get("/api/videos").json() == [] and a.get(f"/api/videos/{vid}").status_code == 404
    assert [x["id"] for x in admin.get("/api/videos").json()] == [vid] and admin.get(f"/api/videos/{vid}").status_code == 200


def test_the_admin_can_open_edit_and_lock_anyones_video(app, sample_video):
    """The admin keeps full access to every video, for support.
    How: Anemo 1 uploads. The admin locks it, saves a box, and the owner is then blocked from editing until the admin releases.
    """
    a, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    r, h = lock(admin, vid)
    assert r.status_code == 200 and admin.put(f"/api/videos/{vid}/annotations", json=BOX, headers=h).status_code == 200
    assert lock(a, vid)[0].status_code == 423


def test_members_cannot_use_the_shared_species_list_to_peek(app, sample_video):
    """The species list is shared, but its counts are not.
    How: Anemo 2 has no videos, so their species usage is empty even though Anemo 1 has labelled Fish.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2)
    vid = upload(a, sample_video); _, h = lock(a, vid)
    a.put(f"/api/videos/{vid}/annotations", json=BOX, headers=h)
    assert b.get("/api/labels/usage").json() == {}


# ------------------------------------------------------------------ everybody manages their own species
def test_every_account_has_its_own_species_list(app, sample_video):
    """Species lists are per account, and each person can change theirs freely.
    How: Anemo 1 adds Tuna, removes Ray and renames Shark. Anemo 2 and the admin still have the original list, untouched.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2); admin, _ = login(app, P.IVOR)
    names = lambda c: [l["name"] for l in c.get("/api/labels").json()]
    original = names(b)
    assert "Shark" in original and "Ray" in original
    mine = [{"name": n, "color": "#123456"} for n in original if n != "Ray"] + [{"name": "Tuna", "color": "#abcdef"}]
    assert a.put("/api/labels", json=mine).status_code == 200
    assert a.post("/api/labels/rename", json={"old": "Shark", "new": "Hammerhead"}).status_code == 200
    assert "Tuna" in names(a) and "Ray" not in names(a) and "Hammerhead" in names(a) and "Shark" not in names(a)
    assert names(b) == original and names(admin) == original


def test_deleting_a_species_only_removes_your_own_boxes(app, sample_video):
    """Deleting or renaming a species changes only your own videos.
    How: Anemo 1 and Anemo 2 each label a box "Fish". Anemo 1 renames it to 'Tuna' and then deletes 'Tuna'. Anemo 2's video, box and species list are unchanged.
    """
    a, _ = login(app, P.A1); b, _ = login(app, P.A2)
    va, vb = upload(a, sample_video, "a.avi"), upload(b, sample_video, "b.avi")
    for c, vid in ((a, va), (b, vb)):
        _, h = lock(c, vid); c.put(f"/api/videos/{vid}/annotations", json=BOX, headers=h); c.delete(f"/api/videos/{vid}/lock", headers=h)
    for c in (a, b):
        c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}])
    r = a.post("/api/labels/rename", json={"old": "Fish", "new": "Tuna"}).json()
    assert r["renamed_boxes"] == 1 and [l["name"] for l in r["labels"]] == ["Tuna"]
    assert [x["label"] for x in a.get(f"/api/videos/{va}/annotations").json()] == ["Tuna"]
    assert [x["label"] for x in b.get(f"/api/videos/{vb}/annotations").json()] == ["Fish"]             # untouched
    d = a.post("/api/labels/delete", json={"name": "Tuna"}).json()
    assert d["removed_boxes"] == 1 and d["videos"] == 1 and d["labels"] == []
    assert a.get(f"/api/videos/{va}/annotations").json() == []
    assert len(b.get(f"/api/videos/{vb}/annotations").json()) == 1 and [l["name"] for l in b.get("/api/labels").json()] == ["Fish"]


def test_an_emptied_species_list_stays_empty_and_new_accounts_start_from_the_defaults(app):
    """A list you emptied stays empty; a new account starts with the defaults.
    How: Anemo 1 saves an empty list and reads it back empty twice (it must not re-seed). A newly created account sees the default species.
    """
    a, _ = login(app, P.A1)
    assert a.put("/api/labels", json=[]).status_code == 200
    assert a.get("/api/labels").json() == [] and a.get("/api/labels").json() == []
    app.state.container.auth_service.create_user("Newbie", P.A3)
    n, _ = login(app, P.A3)
    assert len(n.get("/api/labels").json()) >= 5


def test_export_uses_the_owners_species_order(app, sample_video):
    """CSV/class lists in an export follow the video owner's species list.
    How: Anemo 1 moves 'Wrasse' to the top of their list and exports YOLO classes; the admin exports the same video and gets the same order.
    """
    a, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    vid = upload(a, sample_video)
    names = [l["name"] for l in a.get("/api/labels").json()]
    a.put("/api/labels", json=[{"name": n, "color": "#fff"} for n in ["Wrasse"] + [x for x in names if x != "Wrasse"]])
    ra, rb = a.get(f"/api/videos/{vid}/export.yolo"), admin.get(f"/api/videos/{vid}/export.yolo")
    assert ra.status_code == 200 and ra.content == rb.content
