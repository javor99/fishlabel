#!/usr/bin/env bash
# (Re)start the FishLabel SAM worker on a RunPod pod. Idempotent: run it after every pod start.
#   bash /workspace/sam_worker/start_worker.sh            # start if not already running
#   bash /workspace/sam_worker/start_worker.sh --restart  # force a restart (e.g. after updating the code)
# Everything it needs lives on /workspace (persistent): the venv, the model cache (HF_HOME) and the tokens (.sam_env).
set -u
cd /workspace
ENVF=/workspace/.sam_env
[ -f "$ENVF" ] || { echo "missing $ENVF - it must contain HF_TOKEN=... and SAM_WORKER_TOKEN=..."; exit 1; }
set -a; . "$ENVF"; set +a
export HF_HOME="${HF_HOME:-/workspace/hf_cache}"
health() { curl -fs -m 3 -H "Authorization: Bearer $SAM_WORKER_TOKEN" localhost:9000/health 2>/dev/null; }

# tools that live outside /workspace and are normally preinstalled (reinstalled if the image lacks them)
for t in ffmpeg tmux curl; do command -v $t >/dev/null || NEED=1; done
[ "${NEED:-0}" = 1 ] && { apt-get update -qq && apt-get install -y -qq ffmpeg tmux curl git; }

if [ "${1:-}" != "--restart" ] && health >/dev/null; then echo "worker already running: $(health)"; exit 0; fi
tmux kill-session -t sam 2>/dev/null
: > /workspace/sam_run.log
tmux new -d -s sam "cd /workspace && set -a && . $ENVF && set +a && export HF_HOME=$HF_HOME && source .venv-sam/bin/activate && python -m sam_worker --engine sam3 --port 9000 --token \"\$SAM_WORKER_TOKEN\" 2>&1 | tee -a /workspace/sam_run.log"
echo -n "loading SAM 3.1 (about 45 s) "
for i in $(seq 1 150); do
  if health >/dev/null; then echo; echo "worker ready: $(health)"; exit 0; fi
  echo -n "."; sleep 2
done
echo; echo "worker did not become ready - last log lines:"; tail -8 /workspace/sam_run.log; exit 1
