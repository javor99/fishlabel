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
    # ---- accounts and login
    auth_enabled: bool = True           # secure by default; only tests / FISHLABEL_AUTH=0 turn it off
    cookie_secure: bool = False         # set FISHLABEL_COOKIE_SECURE=1 behind HTTPS (also enables HSTS)
    session_days: float = 14
    scrypt_n: int = 2 ** 14             # password hashing cost
    min_password: int = 4
    max_jobs: int = 2                   # video conversions running at once (ffmpeg is CPU heavy)
    max_upload_bytes: int = 20 * 1024 ** 3
    lock_ttl: float = 45.0              # seconds without a heartbeat before someone else may take over editing
    login_max_failures: int = 5         # wrong passwords per client per 10 minutes before a lock-out
    trust_proxy: bool = False           # read the client address from X-Forwarded-For (only behind your own proxy)
    allowed_origins: tuple = ()         # extra Origins allowed to make changing requests (same-origin is always allowed)
    bootstrap_admin_password: str | None = None   # first start only: create an "Admin" account if there are no users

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
                   auth_enabled=os.getenv("FISHLABEL_AUTH", "1") not in ("0", "false", "no"),
                   bootstrap_admin_password=os.getenv("FISHLABEL_ADMIN_PASSWORD") or None,
                   cookie_secure=os.getenv("FISHLABEL_COOKIE_SECURE", "0") in ("1", "true", "yes"),
                   session_days=float(os.getenv("FISHLABEL_SESSION_DAYS", "14")),
                   max_jobs=int(os.getenv("FISHLABEL_MAX_JOBS", "2")),
                   max_upload_bytes=int(float(os.getenv("FISHLABEL_MAX_UPLOAD_GB", "20")) * 1024 ** 3),
                   trust_proxy=os.getenv("FISHLABEL_TRUST_PROXY", "0") in ("1", "true", "yes"),
                   allowed_origins=tuple(o.strip() for o in os.getenv("FISHLABEL_ALLOWED_ORIGINS", "").split(",") if o.strip()),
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
