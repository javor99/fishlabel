# FishLabel

Web platform for marine biologists: upload underwater video, then draw and label fish boxes frame by frame.

*This commit is the backend (REST API); the browser UI is added in the next one.*

    ./run.sh            # http://localhost:8000   (PORT=9000 ./run.sh to change)

## What is saved (and where)

Everything lives in `data/` (SQLite + the processed videos) and survives restarts:
- **Videos** and their thumbnails, **every box/track** (autosaved a moment after each edit), and the species list.
- **Where you left off** in each video (last frame + last opened), stored on the server, so the library's
  "Continue where you left off" works from any browser.
- **A permanent history** (uploads, annotation bursts, exports, renames, deletions) shown in the
  library's History panel - it outlives deleted videos.
Back it up by copying `data/`.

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
```

SOLID in practice: services get repositories/processors injected as abstractions (DIP); new export
format = one new `Exporter` class + one line in `container.py` (OCP); each class has one reason to change (SRP).

## Tests

    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest      # backend unit + API integration (needs ffmpeg)
