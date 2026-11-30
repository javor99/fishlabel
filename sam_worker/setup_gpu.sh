#!/usr/bin/env bash
# One-shot setup on a fresh GPU box (RunPod etc.). Run from the directory that CONTAINS sam_worker/ :
#   export HF_TOKEN=hf_xxx            # token of an account that was approved for facebook/sam3.1
#   export SAM_WORKER_TOKEN=$(openssl rand -hex 16); echo "token: $SAM_WORKER_TOKEN"
#   bash sam_worker/setup_gpu.sh
set -euo pipefail
: "${HF_TOKEN:?set HF_TOKEN (needs access to facebook/sam3.1)}"
: "${SAM_WORKER_TOKEN:?set SAM_WORKER_TOKEN (shared secret for FishLabel)}"
command -v ffmpeg >/dev/null || (apt-get update -qq && apt-get install -y -qq ffmpeg git)
pip install -q --break-system-packages uv 2>/dev/null || pip install -q uv
[ -d .venv-sam ] || uv venv --python 3.12 .venv-sam
source .venv-sam/bin/activate
uv pip install torch==2.10.0 torchvision --index-url https://download.pytorch.org/whl/cu128
[ -d sam3_repo ] || git clone -q https://github.com/facebookresearch/sam3.git sam3_repo   # not ./sam3: it would shadow the package
uv pip install -e ./sam3_repo fastapi "uvicorn[standard]" numpy pydantic "huggingface_hub[cli]" einops ninja pycocotools psutil transformers pillow open_clip_torch   # last three: "find similar" (DINOv2 + BioCLIP)
hf auth login --token "$HF_TOKEN"
python -c "import torch;print('CUDA:',torch.cuda.is_available(), torch.cuda.get_device_name(0))"
echo "starting worker on :9000 (first start downloads ~3.5 GB)"
exec python -m sam_worker --engine sam3 --port 9000 --token "$SAM_WORKER_TOKEN"
