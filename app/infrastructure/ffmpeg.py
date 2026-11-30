import json
import subprocess
from fractions import Fraction
from pathlib import Path

from ..domain.models import VideoMeta
from ..domain.ports import VideoProcessor


class FfmpegVideoProcessor(VideoProcessor):
    """Normalises uploads to constant-frame-rate H.264 MP4 so frame index <-> time is exact."""
    BROWSER_REMUX = (".mp4", ".mov", ".m4v")

    @staticmethod
    def _run(cmd: list[str]) -> subprocess.CompletedProcess:
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr[-400:] or "ffmpeg failed")
        return p

    def _probe(self, path: Path, entries: str, extra: tuple = ()) -> dict:
        p = self._run(["ffprobe", "-v", "error", *extra, "-select_streams", "v:0",
                       "-show_entries", f"stream={entries}", "-of", "json", str(path)])
        return json.loads(p.stdout)["streams"][0]

    def _can_remux(self, src: Path, info: dict) -> bool:
        r, a = Fraction(info["r_frame_rate"]), Fraction(info["avg_frame_rate"] or 0)
        return (a == r and info["codec_name"] == "h264" and info["pix_fmt"] == "yuv420p"
                and src.suffix.lower() in self.BROWSER_REMUX)

    def _build_command(self, src: Path, out: Path, info: dict) -> list[str]:
        base = ["ffmpeg", "-y", "-i", str(src), "-map", "0:v:0"]
        if self._can_remux(src, info):
            return base + ["-c", "copy", "-movflags", "+faststart", str(out)]
        fps = float(Fraction(info["avg_frame_rate"] or info["r_frame_rate"])) or 25.0
        return base + ["-an", "-vf", f"fps={fps:.5f},pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                       "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]

    def process(self, source: Path, video_out: Path, thumb_out: Path) -> VideoMeta:
        info = self._probe(source, "codec_name,pix_fmt,width,height,r_frame_rate,avg_frame_rate")
        self._run(self._build_command(source, video_out, info))
        s = self._probe(video_out, "width,height,r_frame_rate,nb_read_frames", ("-count_frames",))
        meta = VideoMeta(fps=float(Fraction(s["r_frame_rate"])), width=int(s["width"]),
                         height=int(s["height"]), frames=int(s["nb_read_frames"]))
        for ss in ("1", "0"):  # 1s in looks nicer; fall back to first frame for very short clips
            subprocess.run(["ffmpeg", "-y", "-ss", ss, "-i", str(video_out), "-frames:v", "1",
                            "-vf", "scale=480:-2", str(thumb_out)], capture_output=True)
            if thumb_out.exists():
                break
        return meta

    def make_proxy(self, video: Path, out: Path, max_side: int = 1280) -> None:
        tmp = out.with_suffix(".part.mp4")
        scale = f"scale=w='if(gt(iw,ih),min({max_side},iw),-2)':h='if(gt(iw,ih),-2,min({max_side},ih))'"
        self._run(["ffmpeg", "-y", "-i", str(video), "-map", "0:v:0", "-an", "-vf", scale, "-c:v", "libx264",
                   "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)])
        tmp.replace(out)

    def extract_preview_jpeg(self, video: Path, time_s: float, mark=None, max_side: int = 1024) -> bytes:
        filters = []
        if mark:
            import math
            # square marker whose size follows the frame size; drawn in source pixels before downscaling
            info = self._probe(video, "width,height")
            r = max(10, int(min(int(info["width"]), int(info["height"])) * 0.025))
            filters.append(f"drawbox=x={int(mark[0]) - r}:y={int(mark[1]) - r}:w={2 * r}:h={2 * r}:color=red@1:t={max(3, r // 4)}")
        filters.append(f"scale={max_side}:{max_side}:force_original_aspect_ratio=decrease:force_divisible_by=2")
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{time_s:.4f}", "-i", str(video), "-frames:v", "1",
                            "-vf", ",".join(filters), "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                           capture_output=True)
        if not p.stdout:
            raise RuntimeError("could not extract preview frame")
        return p.stdout

    def extract_frame_jpeg(self, video: Path, time_s: float) -> bytes:
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{time_s:.4f}", "-i", str(video), "-frames:v", "1",
                            "-q:v", "2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True)
        return p.stdout
