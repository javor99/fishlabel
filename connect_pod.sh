#!/usr/bin/env bash
# Reconnect FishLabel to a (re)started RunPod pod in one command.
#   ./connect_pod.sh <ip> <port>        e.g. ./connect_pod.sh 195.26.233.30 19430
# Use the "SSH over exposed TCP" address from the pod's Connect tab (ip and port change on every pod start).
set -euo pipefail
HOST="${1:?usage: ./connect_pod.sh <ip> <ssh-port>}"; PORT="${2:?usage: ./connect_pod.sh <ip> <ssh-port>}"
KEY="${KEY:-$HOME/.ssh/id_ed25519}"; TOKEN_FILE="$HOME/.config/fishlabel/sam_worker_token"
[ -f "$TOKEN_FILE" ] || { echo "missing $TOKEN_FILE (the SAM worker token)"; exit 1; }
TOKEN="$(cat "$TOKEN_FILE")"; HERE="$(cd "$(dirname "$0")" && pwd)"
SSHOPTS=(-i "$KEY" -p "$PORT" -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=15)

echo "1/3  starting the SAM worker on the pod (loads the model, ~45 s the first time)"
ssh "${SSHOPTS[@]}" root@"$HOST" 'bash /workspace/sam_worker/start_worker.sh'

echo "2/3  opening the tunnel  localhost:9000  ->  pod"
fuser -k 9000/tcp >/dev/null 2>&1 || true; sleep 1
ssh -f -N -L 9000:localhost:9000 "${SSHOPTS[@]}" -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 root@"$HOST"
for i in $(seq 1 20); do
  H="$(curl -fs -m 3 -H "Authorization: Bearer $TOKEN" localhost:9000/health 2>/dev/null || true)"; [ -n "$H" ] && break; sleep 1
done
[ -n "${H:-}" ] && echo "     worker reachable: $H" || { echo "     could not reach the worker through the tunnel"; exit 1; }

echo "3/3  FishLabel"
if curl -fs -m 3 -o /dev/null localhost:8000/; then echo "     already running at http://localhost:8000 (it reconnects by itself)"
else cd "$HERE" && (nohup ./run.sh > /tmp/fishlabel.log 2>&1 &) ; sleep 3; echo "     started at http://localhost:8000"; fi
echo "done."
