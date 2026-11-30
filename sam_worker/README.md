# SAM worker (click-to-box + 10 s tracking)

Runs on a **CUDA GPU machine** (can be the same machine as FishLabel). FishLabel talks to it over HTTP.

## Real SAM 3.1 (GPU box)
```
# 1. Request access to the gated checkpoint on https://huggingface.co/facebook/sam3.1  then:  hf auth login
conda create -n sam3 python=3.12 && conda activate sam3
pip install torch==2.10.0 torchvision --index-url https://download.pytorch.org/whl/cu128
git clone https://github.com/facebookresearch/sam3.git && (cd sam3 && pip install -e .)
pip install fastapi "uvicorn[standard]" numpy pydantic        # + ffmpeg on PATH
python -m sam_worker --engine sam3 --port 9000                # run from the FishLabel directory
```
## FishLabel side
    FISHLABEL_SAM_URL=http://<gpu-host>:9000 ./run.sh          # optional: FISHLABEL_ASSIST_SECONDS=10

## UI development without a GPU
    python -m sam_worker --engine fake      # stub: NOT SAM, just a drifting box, to exercise the UI/pipeline
