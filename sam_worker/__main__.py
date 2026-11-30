"""python -m sam_worker [--engine sam3|fake] [--port 9000] [--host 0.0.0.0]"""
import argparse
import os
from pathlib import Path

import uvicorn

from .server import create_worker_app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=["sam3", "fake"], default="sam3")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9000)
    ap.add_argument("--cache", default="sam_cache")
    ap.add_argument("--token", default=os.getenv("SAM_WORKER_TOKEN"), help="require this bearer token (or env SAM_WORKER_TOKEN)")
    a = ap.parse_args()
    if a.engine == "fake":
        from .engines import FakeEngine
        engine = FakeEngine()
        print("!! FAKE engine: boxes are NOT produced by SAM (UI development only)")
    else:
        from .engines import Sam3Engine
        engine = Sam3Engine()        # loads the checkpoint (needs CUDA + HF access to facebook/sam3.1)
    if not a.token:
        print("!! no --token set: anyone who can reach this port can use the GPU")
    uvicorn.run(create_worker_app(engine, Path(a.cache), token=a.token), host=a.host, port=a.port)


main()
