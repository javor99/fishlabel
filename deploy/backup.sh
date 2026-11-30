#!/bin/sh
# Consistent backup of the database (safe while the app runs) + videos.   Usage: deploy/backup.sh /path/to/backups
# Plain install: FISHLABEL_DATA=/path/to/data deploy/backup.sh /backups
# Docker volume: docker run --rm -v fishlabel_fishlabel-data:/data:ro -v "$PWD/backups:/out" -v "$PWD/deploy:/d" \
#                  python:3.12-slim sh -c 'FISHLABEL_DATA=/data sh /d/backup.sh /out'
set -e
DATA="${FISHLABEL_DATA:-./data}"; OUT="${1:?backup directory}"; STAMP=$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT/$STAMP"
python3 - "$DATA/fishlabel.db" "$OUT/$STAMP/fishlabel.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()
PY
cp -a "$DATA/videos" "$OUT/$STAMP/" 2>/dev/null || true
echo "backup written to $OUT/$STAMP"
