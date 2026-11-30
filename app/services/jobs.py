from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("fishlabel.jobs")


class JobQueue:
    """Runs heavy background work (video conversion) on a small fixed pool, so five people uploading at once queue up
    instead of starting five ffmpeg processes together. Jobs wait their turn in submission order."""

    def __init__(self, workers: int = 2):
        self.workers = max(1, workers)
        self._pool = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="job")

    def submit(self, fn, *args):
        return self._pool.submit(self._guard, fn, *args)

    @staticmethod
    def _guard(fn, *args):
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 - a failing job must never kill the worker thread
            log.exception("background job failed")
