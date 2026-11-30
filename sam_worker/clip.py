import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def extract_clip(video: Path, start_frame: int, n_frames: int, fps: float):
    """Decode frames [start, start+n_frames] to <tmp>/000000.jpg… (what SAM's JPEG-folder session expects)."""
    tmp = Path(tempfile.mkdtemp(prefix="samclip_"))
    try:
        t = max(0.0, (start_frame - 0.5) / fps)      # first frame with pts >= t is exactly `start_frame`
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", str(video), "-frames:v", str(n_frames + 1),
                            "-q:v", "2", "-start_number", "0", str(tmp / "%06d.jpg")], capture_output=True, text=True)
        if p.returncode != 0 or not (tmp / "000000.jpg").exists():
            raise RuntimeError(f"could not extract frames: {p.stderr[-200:]}")
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
