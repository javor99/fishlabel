import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data", static_dir=tmp_path, auth_enabled=False, scrypt_n=16))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def sample_video(tmp_path):
    p = tmp_path / "clip.avi"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
                    "-t", "2", "-c:v", "mpeg4", str(p)], check=True)
    return p


def upload_and_wait(client, path):
    r = client.post("/api/videos?name=clip.avi", content=path.read_bytes())
    vid = r.json()["id"]
    for _ in range(50):
        v = client.get(f"/api/videos/{vid}").json()
        if v["status"] != "processing":
            return v
        time.sleep(0.1)
    raise AssertionError("processing timeout")


from app.domain.models import TrackedBox, TrackerStatus  # noqa: E402
from app.domain.ports import ObjectTracker  # noqa: E402


class FakeTracker(ObjectTracker):
    """Yields `n` boxes (as many as the service allows) so we can assert the limits."""

    def __init__(self, nothing=False, n=10_000):
        self.nothing, self.n, self.requests, self.closed = nothing, n, [], False

    def status(self):
        return TrackerStatus(True, "fake", "cpu")

    def track(self, req):
        self.requests.append(req)
        if self.nothing:
            return
        try:
            for i in range(min(self.n, req.max_frames + 1)):
                yield TrackedBox(req.frame + i, req.x - 10, req.y - 10, 20, 20, 0.9)
        finally:
            self.closed = True


def make_client(tmp_path, tracker=None, max_seconds=1.0, describer=None):
    return TestClient(create_app(Settings(data_dir=tmp_path / "d", static_dir=tmp_path, assist_max_seconds=max_seconds, auth_enabled=False, scrypt_n=16),
                                 tracker=tracker, describer=describer))
