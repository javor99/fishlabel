"""Application settings (single place that knows about the environment)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    static_dir: Path
    max_gap_seconds: float = 6.0

    @property
    def db_path(self) -> Path:
        return self.data_dir / "fishlabel.db"

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parent.parent
        return cls(data_dir=Path(os.getenv("FISHLABEL_DATA", root / "data")), static_dir=root / "static")
