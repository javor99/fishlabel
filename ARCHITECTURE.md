# FishLabel architecture

## Big picture
```mermaid
flowchart LR
  B[Browser<br/>static/js] -- REST + NDJSON --> A[FastAPI app<br/>app/]
  A -- SQLite + files --> D[(data/)]
  A -- HTTP + token<br/>via SSH tunnel --> W[GPU worker<br/>sam_worker/]
  A -- frame + click --> O[OpenAI vision<br/>optional AI naming]
  W --> M[SAM 3.1 · DINOv2 · BioCLIP]
```
The app runs anywhere (it only needs ffmpeg). The worker needs a CUDA GPU; without it the app works as a plain labeller.

## Backend layers (dependencies point inward)
```
api/routes.py ──► services/* ──► domain/ports.py (interfaces) ◄── infrastructure/* (SQLite, ffmpeg, filesystem, HTTP)
                       │                ▲
                       └─ domain/models ┘            container.py wires concrete classes (composition root)
```
| Area | Files |
|---|---|
| Entities | `domain/models.py` (Video, Box, Label, SimilarScan, ...) |
| Interfaces | `domain/ports.py` (repositories, MediaStorage, VideoProcessor, Exporter, ObjectTracker, ObjectDescriber, SimilaritySearcher) |
| Upload & processing | `services/video_service.py`, `infrastructure/ffmpeg.py` (CFR H.264 remux/transcode, thumbnail, 1280px proxy) |
| Annotations & species | `services/annotation_service.py` (also label usage/rename/delete cascades), `activity_service.py` (permanent History) |
| Export | `services/exporters.py` (CSV, COCO, YOLO, frames), `export_service.py` |
| SAM click | `services/assist_service.py`, `track_smoother.py`, `infrastructure/sam_remote.py`, `openai_describer.py` |
| Find similar | `services/similar_service.py`, `scenes.py`, `infrastructure/sam_remote.py` (searcher), `infrastructure/sqlite.py` (scans) |

Data: SQLite tables `videos`, `labels`, `annotations` (one JSON blob per video), `activity`, `scans`; files under
`data/videos/<id>/` (`video.mp4`, `thumb.jpg`, `proxy.mp4`).

## Flow 1 — clicking an animal (SAM)
```mermaid
sequenceDiagram
  participant UI as SamAssist.js
  participant S as AssistService
  participant O as OpenAI (optional)
  participant W as sam_worker
  UI->>S: POST /assist/track {frame, x, y, prompt?}
  S-->>UI: {"stage":"starting"} (stream starts at once)
  par background
    S->>W: upload 1280px proxy (once per video, cached)
  and
    S->>O: marked frame -> names + box
  end
  S->>W: POST /track {prompts, box}
  W->>W: SAM tries names -> generic words -> name+box -> box -> click area
  W-->>S: notes + boxes (NDJSON)
  S->>S: TrackSmoother (no impossible jumps)
  S-->>UI: first box, then one per frame (max 10 s)
  UI->>UI: AnnotationStore.appendAuto (one undo step; species from the AI name)
```
Failures arrive as `{"error", "kind"}` lines so the connection never hangs silently.

## Flow 2 — find similar (whole video)
`SimilarService.start` picks <=12 reference boxes of the selected track, prepares the proxy on the worker and starts
`POST /scans`. `sam_worker/similar.py:ScanRunner` samples frames every N s in chunks, SAM proposes candidates (generic prompts),
DINOv2 + BioCLIP score each crop against the reference prototype, the threshold is calibrated from the track vs random patches.
The app polls, stores raw hits in `scans`, and derives scenes (`services/scenes.py`, merged hits -> start/end/duration)
on demand, so the strictness presets and slider are instant. Verdicts (accept/reject) are stored per scene.

## Accounts and login (stage 7)
Password-only sign in: each account has its own unique password, so the password identifies the account.
- `AuthService` (services) owns accounts, scrypt-hashed passwords, and server-side sessions (cookie = random token; only its
  SHA-256 is stored). `LoginThrottle` limits wrong guesses per address and globally. Ports: `PasswordHasher`,
  `UserRepository`, `SessionRepository`; adapters in `infrastructure/security.py` and `sqlite.py`.
- `api/deps.py` `get_actor` is a router-level dependency: every `/api` route needs a session. It also sets the request's
  `Actor` in a ContextVar (`services/context.py`) so services can attribute work.
- `middleware.py`: `AuthGate` (no static file, not even the JS, is served without a session; only `/login`, `/healthz`),
  `OriginCheck` (CSRF), `SecurityHeaders` (CSP, nosniff, no framing, HSTS over HTTPS).
- Roles: **admin** (accounts, delete/rename species, delete anyone's video) and **member** (everything else; may change only
  their own uploads). `Settings.auth_enabled=False` (tests, `FISHLABEL_AUTH=0`) runs as a local admin.
- Accounts are managed in the UI (Team dialog) or `python -m app.manage`.

## Separate libraries (stage 11)
Not a team: every member has their own library. `api/deps.py::own_video` is a **router-wide** dependency: any route with a
`{vid}` (or `{sid}` scan id) is reachable only by that video's owner (`videos.created_by`) or an admin, otherwise the same
404 an unknown id gets (existence is not confirmed). Listing, history (`activity.actor`) and species usage are filtered the same
way. Admins see everything (with an owner name on cards); videos without an owner (pre-accounts) are admin-only. **Species lists are per account** (`species` table, seeded once from the original list); anyone may add, recolour, remove, rename
or delete their own, and rename/delete cascade only over the videos they own (`VideoService.owned_ids`).

## Several people at once (stage 8)
Designed for ~5 simultaneous users on a few accounts, one uvicorn process (in-memory state such as running SAM jobs lives there).
- **One editor per video.** `LockService` + `video_locks` table. The browser takes the lock when it opens a video, heartbeats
  every ttl/3 (15 s), and sends the lock token (`X-Lock-Token`) with every save; `PUT annotations` is refused without it
  (423). The lock belongs to a login session *and* a browser tab, so two people on one account are kept apart. TTL (45 s)
  only decides when someone else may take over; a sleeping tab nobody replaced can still save. Others open the video
  read-only (`AnnotationStore.readOnly` refuses every mutation in one place; the UI dims the tools). Admins can take over.
- Whole-list `PUT` plus the lock means no lost updates. Bulk operations (rename/delete species, delete a video) are refused
  while someone else is editing.
- **Per user:** "continue where you left off" (`progress` table). **Attribution:** boxes carry `by`, history events carry
  `actor` (coalesced per person).
- **Background work:** `JobQueue` (bounded pool, `FISHLABEL_MAX_JOBS`, default 2) runs video conversion; conversions a
  restart interrupted are re-queued at startup. SQLite is in WAL mode with a 30 s busy timeout. Uploads are capped
  (`FISHLABEL_MAX_UPLOAD_GB`, default 20) and half-written files are removed.

## Packaging (stage 9)
`Dockerfile` (python-slim + ffmpeg, non-root, single uvicorn process, `/healthz`), `docker-compose.yml` (app + Caddy for
automatic HTTPS, data volume), `deploy/` (Caddyfile, env.example, systemd unit, backup script). See DEPLOY.md.

## Front end (no build step)
- `domain/`: `AnnotationStore` (boxes, tracks, interpolation, undo, screen time), `TrackIndex`, `Interpolator`, `LabelCatalog`.
- `annotator/`: `Player` (frame-accurate video), `Viewport`, `StageRenderer` + `Timeline` (canvas), `tools.js` + `InteractionController`
  (draw/move/resize/pan strategies), `Commands` + `KeyboardController`, `AutoSaver`, `SamAssist`, `SimilarSearch`, `panels.js`.
- `views/`: `LibraryView`, `AnnotatorView` (composes everything). `api.js` is the only code that talks HTTP.

## GPU pod
`sam_worker/start_worker.sh` (idempotent, tmux session `sam`) and `connect_pod.sh` restore everything after a pod restart.
Persistent state lives in `/workspace` (venv, `hf_cache`, `sam_cache`, `.sam_env`); the container disk is ephemeral.
