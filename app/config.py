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
    sam_token: str | None = None
    openai_api_key: str | None = None   # enables AI naming of the clicked object (frames are sent to OpenAI)
    describe_model: str = "gpt-6-astra"
    sam_url: str | None = None          # base URL of a running sam_worker (GPU machine)
    assist_max_seconds: float = 10.0    # how long a click is tracked at most

    @property
    def db_path(self) -> Path:
        return self.data_dir / "fishlabel.db"

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parent.parent
        return cls(data_dir=Path(os.getenv("FISHLABEL_DATA", root / "data")), static_dir=root / "static",
                   sam_url=os.getenv("FISHLABEL_SAM_URL") or _default_sam_url(), sam_token=_sam_token(),
                   assist_max_seconds=float(os.getenv("FISHLABEL_ASSIST_SECONDS", "10")),
                   openai_api_key=_openai_key(), describe_model=os.getenv("FISHLABEL_DESCRIBE_MODEL", "gpt-6-astra"))


def _openai_key() -> str | None:
    """Env var first, then a private key file (never stored in the repo or the data dir)."""
    key = os.getenv("FISHLABEL_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
    if key:
        return key.strip()
    path = Path(os.getenv("FISHLABEL_OPENAI_KEY_FILE", Path.home() / ".config" / "fishlabel" / "openai_key"))
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


SAM_TOKEN_FILE = Path.home() / ".config" / "fishlabel" / "sam_worker_token"


def _sam_token() -> str | None:
    """Worker token: env var first, else the private file that connect_pod.sh uses (so a plain ./run.sh just works)."""
    t = os.getenv("FISHLABEL_SAM_TOKEN")
    if t:
        return t.strip()
    try:
        return SAM_TOKEN_FILE.read_text().strip() or None
    except OSError:
        return None


def _default_sam_url() -> str | None:
    """If a worker token is saved, assume the usual SSH tunnel (localhost:9000). If the tunnel is down the app simply
    reports 'SAM worker unreachable' and works normally without SAM."""
    return "http://localhost:9000" if _sam_token() else None
