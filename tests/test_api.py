from .conftest import upload_and_wait


def test_full_flow(client, sample_video):
    """The whole happy path: upload, annotate, list, export, stream and delete a video.
    How: Uploads a generated 2 s clip, waits for processing, saves one box and reads it back, then hits all four export URLs checking status and content type. A Range request must return 206 and a delete must make the video 404.
    """
    v = upload_and_wait(client, sample_video)
    assert v["status"] == "ready" and v["frames"] == 50 and (v["width"], v["height"]) == (320, 180)

    boxes = [{"id": 1, "frame": 2, "track": 1, "label": "Ray", "x": 5, "y": 5, "w": 40, "h": 30, "note": "n"}]
    assert client.put(f"/api/videos/{v['id']}/annotations", json=boxes).json()["n"] == 1
    assert client.get(f"/api/videos/{v['id']}/annotations").json() == boxes
    assert client.get("/api/videos").json()[0]["n_boxes"] == 1

    for fmt, ctype in [("csv", "text/csv"), ("coco", "application/json"), ("yolo", "application/zip"), ("frames", "application/zip")]:
        r = client.get(f"/api/videos/{v['id']}/export.{fmt}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(ctype)

    assert client.get(f"/media/{v['id']}/video.mp4", headers={"Range": "bytes=0-9"}).status_code == 206
    assert client.delete(f"/api/videos/{v['id']}").status_code == 200
    assert client.get(f"/api/videos/{v['id']}").status_code == 404


def test_validation_and_errors(client, sample_video):
    """Unknown videos give 404 and invalid annotation bodies give 422.
    How: Calls the API with a made-up video id (get and export) and with a negative frame number, and checks the status codes.
    """
    assert client.get("/api/videos/nope").status_code == 404
    assert client.get("/api/videos/nope/export.csv").status_code == 404
    assert client.put("/api/videos/nope/annotations", json=[]).status_code == 404                  # unknown video: 404 first
    vid = upload_and_wait(client, sample_video)["id"]
    assert client.put(f"/api/videos/{vid}/annotations", json=[{"frame": -1}]).status_code == 422


def test_labels_roundtrip(client):
    """The species list can be read and replaced.
    How: Reads the default list (at least one entry), PUTs a one-item list and checks that exactly that list comes back.
    """
    assert len(client.get("/api/labels").json()) >= 1
    r = client.put("/api/labels", json=[{"name": "Tuna", "color": "#123456"}])
    assert r.json() == [{"name": "Tuna", "color": "#123456"}]


def test_progress_activity_and_summary(client, sample_video):
    """Library summaries use seconds on screen, progress is clamped, and the History log is correct.
    How: Patches the last-viewed frame (a too-large frame is clamped to the last one). Saves boxes twice in a burst, so the two saves are merged into one 'annotated' event, then exports. Checks the per-video summary (tracks, auto seconds, per-species seconds = frames / 25 fps) and the activity rows. After deleting the video, its history must still exist.
    """
    v = upload_and_wait(client, sample_video)
    vid = v["id"]
    assert client.patch(f"/api/videos/{vid}/progress", json={"frame": 33}).json()["last_frame"] == 33
    assert client.patch(f"/api/videos/{vid}/progress", json={"frame": 9999}).json()["last_frame"] == 49   # clamped
    b = lambda i, label, auto=None: {"id": i, "frame": i, "track": 1, "label": label, "x": 1, "y": 1, "w": 5, "h": 5, **({"auto": True} if auto else {})}  # noqa: E731
    client.put(f"/api/videos/{vid}/annotations", json=[b(1, "Ray"), b(2, "Ray", True)])
    client.put(f"/api/videos/{vid}/annotations", json=[b(1, "Ray"), b(2, "Ray", True), b(3, "Shark")])   # same burst -> coalesced
    client.get(f"/api/videos/{vid}/export.csv")
    s = client.get("/api/videos").json()[0]
    assert (s["last_frame"], s["n_boxes"], s["n_tracks"], s["n_auto"], s["labels"]) == (49, 3, 1, 1, {"Ray": 2, "Shark": 1})
    assert (s["labelled_seconds"], s["auto_seconds"], s["label_seconds"]) == (0.12, 0.04, {"Ray": 0.08, "Shark": 0.04})   # seconds on screen
    assert s["last_opened"]
    ev = client.get("/api/activity").json()
    kinds = [e["kind"] for e in ev]
    assert kinds.count("annotated") == 1 and "uploaded" in kinds and "exported" in kinds
    ann = next(e for e in ev if e["kind"] == "annotated")
    assert ann["detail"] == {"added": 3, "removed": 0, "edited": 0, "auto": 1, "seconds": 0.12, "removed_seconds": 0.0, "auto_seconds": 0.04}
    assert ann["video_exists"] and ann["video_name"] == "clip"
    client.delete(f"/api/videos/{vid}")
    ev = client.get("/api/activity").json()
    assert ev[0]["kind"] == "deleted" and not ev[0]["video_exists"] and any(e["kind"] == "annotated" for e in ev)   # history survives


def _box(i, frame, track, label):
    return {"id": i, "frame": frame, "track": track, "label": label, "x": 1, "y": 1, "w": 9, "h": 9}


def test_deleting_a_species_removes_its_boxes_from_every_video(client, sample_video):
    """Deleting a species cascades to every video on the server.
    How: Uploads two videos with Shark and Ray boxes, checks /labels/usage totals, deletes Shark and verifies it is gone from both videos, the label list and the usage totals. Checks the removal shows up in History and that deleting again removes 0 boxes (idempotent).
    """
    a, b = upload_and_wait(client, sample_video)["id"], upload_and_wait(client, sample_video)["id"]
    client.put("/api/labels", json=[{"name": "Shark", "color": "#f00"}, {"name": "Ray", "color": "#00f"}])
    client.put(f"/api/videos/{a}/annotations", json=[_box(1, 0, 1, "Shark"), _box(2, 1, 1, "Shark"), _box(3, 2, 2, "Ray")])
    client.put(f"/api/videos/{b}/annotations", json=[_box(1, 0, 1, "Shark"), _box(2, 5, 2, "Ray")])
    assert client.get("/api/labels/usage").json() == {"Shark": {"boxes": 3, "videos": 2, "seconds": 0.12}, "Ray": {"boxes": 2, "videos": 2, "seconds": 0.08}}   # screen time: 3 frames / 25 fps

    r = client.post("/api/labels/delete", json={"name": "Shark"}).json()
    assert (r["removed_boxes"], r["videos"], r["removed_seconds"]) == (3, 2, 0.12) and [l["name"] for l in r["labels"]] == ["Ray"]
    assert [x["label"] for x in client.get(f"/api/videos/{a}/annotations").json()] == ["Ray"]          # gone from video A...
    assert [x["label"] for x in client.get(f"/api/videos/{b}/annotations").json()] == ["Ray"]          # ...and from video B
    assert [l["name"] for l in client.get("/api/labels").json()] == ["Ray"]
    assert client.get("/api/labels/usage").json() == {"Ray": {"boxes": 2, "videos": 2, "seconds": 0.08}}
    ev = [e for e in client.get("/api/activity").json() if e["kind"] == "annotated"]
    assert any(e["detail"].get("removed") for e in ev)                                                # shows up in History
    assert client.post("/api/labels/delete", json={"name": "Shark"}).json()["removed_boxes"] == 0    # idempotent


def test_renaming_a_species_updates_every_video_and_can_merge(client, sample_video):
    """Renaming a species updates all videos, keeps its list position and colour, and renaming into an existing name merges the two.
    How: Renames Lobster to 'Spiny lobster' and checks both videos' boxes. Then renames Crab into 'Spiny lobster' (a merge) and checks the list shrinks. A blank new name must give 422.
    """
    a, b = upload_and_wait(client, sample_video)["id"], upload_and_wait(client, sample_video)["id"]
    client.put("/api/labels", json=[{"name": "Fish", "color": "#ff0"}, {"name": "Lobster", "color": "#f60"}, {"name": "Crab", "color": "#c00"}])
    client.put(f"/api/videos/{a}/annotations", json=[_box(1, 0, 1, "Lobster"), _box(2, 1, 2, "Crab")])
    client.put(f"/api/videos/{b}/annotations", json=[_box(1, 0, 1, "Lobster")])
    r = client.post("/api/labels/rename", json={"old": "Lobster", "new": "Spiny lobster"}).json()
    assert r["renamed_boxes"] == 2 and [l["name"] for l in r["labels"]] == ["Fish", "Spiny lobster", "Crab"]   # position + colour kept
    assert r["labels"][1]["color"] == "#f60"
    assert {x["label"] for x in client.get(f"/api/videos/{b}/annotations").json()} == {"Spiny lobster"}
    m = client.post("/api/labels/rename", json={"old": "Crab", "new": "Spiny lobster"}).json()                  # merge into existing
    assert [l["name"] for l in m["labels"]] == ["Fish", "Spiny lobster"]
    assert {x["label"] for x in client.get(f"/api/videos/{a}/annotations").json()} == {"Spiny lobster"}
    assert client.post("/api/labels/rename", json={"old": "Fish", "new": "  "}).status_code == 422


def test_sam_settings_come_from_env_then_the_saved_token_file(tmp_path, monkeypatch):
    """SAM worker settings are read from env vars first, then from the saved token file, otherwise the feature is off.
    How: Clears the env vars and points the token-file path at a temp location. With nothing set both values are None. After writing a token file the URL defaults to the localhost tunnel. Setting env vars must override the file.
    """
    from app import config
    for k in ("FISHLABEL_SAM_URL", "FISHLABEL_SAM_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "SAM_TOKEN_FILE", tmp_path / "missing")
    s = config.Settings.from_env()
    assert s.sam_url is None and s.sam_token is None                                   # nothing configured -> feature off
    tok = tmp_path / "tok"; tok.write_text("abc123\n")
    monkeypatch.setattr(config, "SAM_TOKEN_FILE", tok)
    s = config.Settings.from_env()
    assert (s.sam_url, s.sam_token) == ("http://localhost:9000", "abc123")             # saved token -> the usual tunnel URL
    monkeypatch.setenv("FISHLABEL_SAM_URL", "http://gpu:9000"); monkeypatch.setenv("FISHLABEL_SAM_TOKEN", "env-wins")
    s = config.Settings.from_env()
    assert (s.sam_url, s.sam_token) == ("http://gpu:9000", "env-wins")                  # explicit env always wins
