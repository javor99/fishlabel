import shutil
from pathlib import Path
from typing import AsyncIterator

from ..domain.ports import MediaStorage


class FileSystemStorage(MediaStorage):
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _dir(self, video_id: str) -> Path:
        return self.root / video_id

    async def save_upload(self, video_id: str, filename: str, chunks: AsyncIterator[bytes]) -> Path:
        d = self._dir(video_id)
        d.mkdir(parents=True, exist_ok=True)
        dest = d / f"original{Path(filename).suffix.lower() or '.mp4'}"
        with open(dest, "wb") as f:
            async for chunk in chunks:
                f.write(chunk)
        return dest

    def original_file(self, video_id: str):
        return next(self._dir(video_id).glob("original.*"), None)

    def video_file(self, video_id: str) -> Path:
        return self._dir(video_id) / "video.mp4"

    def proxy_file(self, video_id: str) -> Path:
        return self._dir(video_id) / "proxy.mp4"

    def thumbnail_file(self, video_id: str) -> Path:
        return self._dir(video_id) / "thumb.jpg"

    def delete(self, video_id: str) -> None:
        shutil.rmtree(self._dir(video_id), ignore_errors=True)
