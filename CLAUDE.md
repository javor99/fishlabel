# FishLabel — notes for Claude Code (and humans)

Web app for marine biologists: upload underwater video, draw/label fish boxes, click an animal to have SAM 3.1 outline and
track it, and search a whole video for more of the same. Read `ARCHITECTURE.md` for how the pieces fit.

## Run and test
```
./run.sh                                   # http://localhost:8000  (PORT=... to change)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest      # backend (needs ffmpeg). The env var avoids broken ROS pytest plugins
node --test tests/js                       # front-end domain logic (no build step, plain ES modules)
CHROME_PATH=<headless chrome> .venv/bin/python tests/e2e.py http://localhost:PORT tests/<video>.mp4   # browser smoke test
./connect_pod.sh <ip> <port>               # (re)connect the GPU pod: worker + SSH tunnel + app
```
**Run the e2e smoke test after any UI change** (use a scratch server with `FISHLABEL_DATA=<tmp> PORT=<free>`): unit tests do
not catch a deleted panel or a broken template. Never point tests at the real `data/` directory.

## Login
`auth_enabled` defaults to **True**: tests build `Settings(..., auth_enabled=False, scrypt_n=16)`. e2e needs
`FISHLABEL_E2E_PASSWORD` and a server started with `FISHLABEL_ADMIN_PASSWORD`. Never put real passwords in git or tests.

## Multi-user rules
- **Ownership:** members reach only their own videos. The guard is `own_video` on the router; new per-video routes must use a
  `{vid}`/`{sid}` path parameter so they are covered automatically. Never return another person's data from a list endpoint
  (filter with `can_access`).
- Saving annotations needs the edit lock (`X-Lock-Token`); never add a write path that bypasses `LockService`.
- Per-user state (progress) goes through `current_actor()` (`services/context.py`); `auth_enabled=False` means no actor.
- Heavy background work goes through `JobQueue`, not raw threads or `BackgroundTasks`.

## Layout (details in ARCHITECTURE.md)
- `app/domain` models + ports (interfaces) · `app/services` logic · `app/infrastructure` SQLite/ffmpeg/HTTP adapters ·
  `app/api/routes.py` thin HTTP · `app/container.py` the ONLY place concrete classes are wired.
- `sam_worker/` runs on the GPU machine (SAM 3.1, similarity scan). Separate process, talks HTTP; has its own venv there.
- `static/js` browser app (ES modules, classes: `domain/` pure logic, `annotator/` canvas tools, `views/` screens).

## Rules that matter
- **SOLID/ports**: services depend on `app/domain/ports.py` abstractions; add an adapter, don't reach into infrastructure.
  New export format = one `Exporter` class + one line in `container.py`.
- **Screen time, not counts**: user-facing numbers are seconds on screen (`fmtSpan` in `static/js/ui/format.js`), never
  frame or box counts. Distinct frames / fps; two animals in one frame are one moment.
- **Labels belong to the animal (track)**: relabel changes the whole track. Species lists are per account; deleting/renaming a
  species cascades only over the videos that account owns (`/api/labels/delete|rename`).
- **Secrets never go in git**: OpenAI key `~/.config/fishlabel/openai_key`, worker token `~/.config/fishlabel/sam_worker_token`
  (also on the pod in `/workspace/.sam_env`). `data/`, `.venv/`, `sam_cache/` are git-ignored.
- Don't wipe or rewrite a user's `data/` annotations to "clean up" after tests; check the History panel first.
- Keep commits small and each one green (tests pass, app runs).

## SAM 3.1 facts learned the hard way (see `sam_worker/engines.py`)
- A point prompt alone cannot start tracking (needs text/box); we use text (AI-named, with generic fallbacks) then pick the
  object under the click.
- Extra args to `propagate_in_video` crash the tracker; cut the clip instead. `use_fa3` only on Hopper GPUs.
- Its text detector misses tiny/camouflaged animals (measured 0-8% recall on murky footage); a click + generic words/box works.
- Raw masks glitch to 5-300x size for a few frames: `TrackSmoother` (app/services) filters this. Keep it in the pipeline.

## Known gaps / ideas
Review queue for SAM boxes (approved/rejected state + reviewed-only export), ecology report (MaxN, time per species),
using accept/reject verdicts to re-rank "find similar", registering videos that already live on the pod.
