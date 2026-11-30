# FishLabel

Web platform for marine biologists: upload underwater video, then draw and label fish boxes frame by frame.

    ./run.sh            # http://localhost:8000   (PORT=9000 ./run.sh to change)

## What is saved (and where)

Everything lives in `data/` (SQLite + the processed videos) and survives restarts:
- **Videos** and their thumbnails, **every box/track** (autosaved a moment after each edit), and the species list.
- **Where you left off** in each video (last frame + last opened), stored on the server, so the library's
  "Continue where you left off" works from any browser.
- **A permanent history** (uploads, annotation bursts, SAM tracks, exports, renames, deletions) shown in the
  library's History panel - it outlives deleted videos.
Back it up by copying `data/`.

## Accounts and login
Everything is behind a password-only login (the password picks the account). Create the first accounts from the command
line, then manage them in the app (avatar menu → *Team*, admins only):
```
FISHLABEL_ADMIN_PASSWORD=... ./run.sh                      # first start with no users: creates admin "Admin"
python -m app.manage create-user "Ivor" --role admin       # asks for the password (or --password-env VAR)
python -m app.manage list | set-password NAME | deactivate NAME | delete NAME
```
Passwords must be unique and at least 4 characters. Set `FISHLABEL_COOKIE_SECURE=1` behind HTTPS.
Other settings: `FISHLABEL_AUTH=0` (disable login, local use only), `FISHLABEL_SESSION_DAYS`, `FISHLABEL_TRUST_PROXY=1`,
`FISHLABEL_ALLOWED_ORIGINS`.

## Deploying
See [DEPLOY.md](DEPLOY.md) (Docker + automatic HTTPS, systemd, backups, GPU worker connection).

## Separate libraries
Each account has its own library: you only see, open and edit videos you uploaded, and History and species counts cover only your
work. Several people may share one account (they share its library; the edit lock keeps them from overwriting each other).
Admins can see and open everything. Species lists are personal too: everyone can add, remove, rename and delete their own species
(a delete or rename touches only their own videos).

## Working together
Up to ~5 people can use it at once. Only one person edits a given video at a time; anyone else who opens it gets a read-only
view (with a banner saying who is editing) and it unlocks when the editor leaves. An abandoned lock frees itself after
45 s; admins can take over at once. Each person has their own "continue where you left off", and the history and each
box record who did it. Tunables: `FISHLABEL_MAX_JOBS`, `FISHLABEL_MAX_UPLOAD_GB`.

## Architecture

```
app/                         Python / FastAPI backend (layered, dependency-inverted)
  domain/      models.py     entities: Video, Box, Label, Export*   (no framework imports)
               ports.py      abstractions: *Repository, MediaStorage, VideoProcessor, Exporter
  services/    video / annotation / label / export services   (depend on ports only)
               exporters.py  CsvExporter, CocoExporter, YoloExporter, FramesExporter  (Strategy)
  infrastructure/            sqlite repos, filesystem storage, ffmpeg processor  (implement ports)
  api/routes.py              thin HTTP layer
  container.py               composition root - the only place concrete classes are wired
static/js/                   ES-module front-end, no build step
  domain/      AnnotationStore (aggregate), TrackIndex, Interpolator, UndoHistory, Selection, LabelCatalog
  annotator/   Player, Viewport, StageRenderer, Timeline, tools.js (Draw/Move/Resize/Pan strategies),
               InteractionController, Commands, KeyboardController (data-driven), AutoSaver, panels
  ui/          Ocean (animated backdrop), Toasts, format helpers
  views/       LibraryView, AnnotatorView (composition)      api.js = only HTTP code
```

SOLID in practice: services get repositories/processors injected as abstractions (DIP); new export
format = one new `Exporter` class + one line in `container.py` (OCP); new drag behaviour = new Tool
class; each class has one reason to change (SRP).

## SAM 3.1 click-to-box + tracking

Click a fish -> box appears at once and is tracked forward up to 10 s (`FISHLABEL_ASSIST_SECONDS`).
Boxes are stored as normal boxes flagged `auto` (marked in the UI and exports) so a biologist reviews them;
one Ctrl+Z removes a whole auto-track. `S` toggles the mode, `Esc` stops tracking, dragging still draws manually.

**What gets tracked.** (The AI returns up to 3 names - specific first, broader after - and the worker tries them in order until one finds the clicked object; SAM's detector is word-sensitive.) SAM 3.1 starts tracking from a *text* prompt (points only refine), so a click works in two
steps: (1) a vision model names the clicked object (`gpt-6-astra` by default - it receives the frame with the click
marked, plus the click position), (2) SAM detects everything with that name, we keep the one under the click and
track it. Works for fish, coral, an octopus, anything. Type a word in the toolbar box to skip step 1 (then nothing
leaves the machine). Enable step 1 with `FISHLABEL_OPENAI_API_KEY` (or `~/.config/fishlabel/openai_key`, mode 600);
`FISHLABEL_DESCRIBE_MODEL` changes the model. Without a key the toolbar word (default "fish") is used.

**Fast and never silent.** Opening a video starts a background job that makes a light copy (max 1280 px, ~10x smaller;
SAM resizes to ~1000 px internally anyway) and uploads it to the GPU once, so the first click isn't slow. A click streams
real stage events (asking AI -> sending video -> finding -> boxes) instead of one long silent request, and the AI step
overlaps with that upload. Box coordinates stay in the original video's pixels.

SAM runs in `sam_worker/` on a CUDA machine (see `sam_worker/README.md`); the web app only needs
`FISHLABEL_SAM_URL=http://<gpu-host>:9000` and `FISHLABEL_SAM_TOKEN` (shared secret). Without it the feature is disabled. `app/domain/ports.py:ObjectTracker`
is the seam - another model is one new adapter class.

## Find similar (whole-video search)

Select a track, press **🔎 Find similar**: the GPU worker samples the video every 1-10 s, SAM 3.1 proposes candidate
objects, DINOv2 + BioCLIP embeddings score how much each looks like your track, and hits are merged into **scenes**
(time range + seconds on screen, thumbnail, % match) with a sensitivity slider, accept / reject, and one-click ✦ track.
Results persist (SQLite) and the scan keeps running if you close the page. Everything user-facing is screen time, never
frame counts.

Measured on the A100: ~8 sampled moments/s after a ~27 s warm-up -> 24 h sampled every 2 s ~ 1.5 h, every 5 s ~ 36 min.
Limits (measured, see git history of this README's author notes): works for animals you can actually see (held-out lobster
scene found, octopus: 0 false positives but only 2 of 5 s recalled); SAM's text detector sees almost none of the tiny murky
fish on windfarm-01 (0-8% recall), so scenes of such animals are missed. The video must be on the worker
(`<cache>/<video_id>.mp4`); FishLabel needs a video record with that id to show results.

## Stopping and restarting the GPU pod

Stopping a RunPod pod kills running processes and wipes the container disk, but keeps `/workspace`. Everything the worker
needs therefore lives there: venv (`.venv-sam`), `sam3_repo`, model cache (`HF_HOME=/workspace/hf_cache`), uploaded video
copies (`sam_cache`) and the tokens (`/workspace/.sam_env`, mode 600). After every pod start (ip/port change each time):

    ./connect_pod.sh <ip> <ssh-port>     # starts the worker (~1 min), reopens the tunnel, starts FishLabel if needed

FishLabel's own data (`data/`: videos, boxes, scans, history) is on this machine and is unaffected by the pod.
A brand-new pod (not a restart): run `sam_worker/setup_gpu.sh` once. Tokens: worker token also in `~/.config/fishlabel/sam_worker_token`.

## Tests

    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest      # backend unit + API integration (needs ffmpeg)
    node --test tests/js                                             # front-end domain logic
    CHROME_PATH=... .venv/bin/python tests/e2e.py URL video.mp4      # browser smoke test (Playwright)
