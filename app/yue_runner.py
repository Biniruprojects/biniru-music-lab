"""Runs INSIDE YuE2's own environment (<yue_home>\\venv), started by app/cover.py. Never imported by the studio.

  python yue_runner.py --request req.json [--abc score.abc] --out dir --seeds 1,2 --cache <yue_home>\\hf

With --abc: a cover (the score fixes the melody). Without: a new song, YuE2 writes the score itself (cot "full").

Settings measured on the RX 9070 (6 Dec): torch-eager (AMD: public SDPA), budget 16 GiB (YuE keeps a 2 GiB reserve,
so ~13.9 GiB usable), VAE in blocks of 512. A 4:48 cover took 238 s and 8.4 GiB.
Prints "[runner] done {json}" per version for the studio.
"""
import argparse
import json
import time
from pathlib import Path

import huggingface_hub.file_download as _hf_fd
import soundfile as sf
import torch

from yue2 import YuE2Pipeline

# Windows without developer mode cannot make symlinks; huggingface_hub 0.36 decides that per folder AFTER already
# answering "yes" to its download threads (6 Dec, WinError 1314). Always copy.
_hf_fd.are_symlinks_supported = lambda *a, **k: False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    ap.add_argument("--abc", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--cache", required=True)
    a = ap.parse_args()
    request = json.loads(Path(a.request).read_text(encoding="utf-8"))
    score = {"abc": Path(a.abc).read_text(encoding="utf-8")} if a.abc else {}  # none = YuE2 writes its own
    seeds = [int(s) for s in a.seeds.split(",") if s.strip()]
    with YuE2Pipeline.from_pretrained("m-a-p/YuE2-3B", cache_dir=a.cache, local_files_only=True, device="cuda",
                                      memory_budget_gib=16, backend="torch-eager", vae_core_frames=512) as pipe:
        for i, seed in enumerate(seeds, 1):
            print(f"[runner] version {i} of {len(seeds)}", flush=True)
            t0 = time.time()
            torch.cuda.reset_peak_memory_stats()
            song = pipe(style=request["style"], lyrics=request["lyrics"], cot=request["cot"], seed=seed, **score)
            folder = Path(a.out) / f"v{i}"
            song.save_artifacts(str(folder))
            audio = folder / "audio.flac"
            print("[runner] done " + json.dumps({
                "path": str(audio), "seed": seed, "seconds": round(time.time() - t0, 1),
                "duration": round(sf.info(str(audio)).duration, 2),
                "vram_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)}), flush=True)


if __name__ == "__main__":
    main()
