import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data", static_dir=tmp_path))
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
