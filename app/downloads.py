"""Downloading models from the Models page (bouwplan M3): size and free space first, then one model at a time in its
own process (app/download_worker.py), with progress from the bytes on disk and a Stop that ends it at once.

While a download runs (or after one broke off) a marker file says so, and the model does not count as installed:
half a model must never reach ACE-Step, which would then try to download the missing parts itself.
"""
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional

from . import models
from .settings import STUDIO

MARGIN = 1.05          # free space needed = size x this, plus FREE_FLOOR
FREE_FLOOR = 2e9       # never fill the disk to the last 2 GB


def repo_files(item: models.Item) -> list:
    """[(path in repo, bytes)] from HuggingFace (metadata only, nothing is downloaded)."""
    from huggingface_hub import HfApi
    info = HfApi().model_info(item.repo, revision=item.revision or None, files_metadata=True)
    return [(s.rfilename, s.size or 0) for s in info.siblings
            if item.patterns is None or s.rfilename in item.patterns]


def _free_bytes(path: str) -> int:
    p = os.path.abspath(path)
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free


class Download:
    def __init__(self, key: str, files: list):
        self.key, self.files = key, files
        self.total = sum(b for _, b in files)
        item = models.ITEMS[key]
        self.target = os.path.join(models.CHECKPOINTS, item.local) if item.local else models.CHECKPOINTS
        self.state, self.error = "running", ""   # running, done, error, stopped
        self.started = time.time()
        self.proc: Optional[subprocess.Popen] = None
        self.stopping = False
        self._last = (self.started, self.bytes_done())

    def bytes_done(self) -> int:
        """Finished files of this repo, plus the half-finished ones in HuggingFace's download cache."""
        done = 0
        for name, size in self.files:
            p = os.path.join(self.target, name)
            if os.path.isfile(p):
                done += min(size or os.path.getsize(p), os.path.getsize(p))
        cache = os.path.join(self.target, ".cache", "huggingface", "download")
        for root, _dirs, names in os.walk(cache):
            done += sum(os.path.getsize(os.path.join(root, n)) for n in names if n.endswith(".incomplete"))
        return min(done, self.total)

    def public(self) -> dict:
        now, done = time.time(), self.bytes_done()
        t0, b0 = self._last
        speed = (done - b0) / (now - t0) if now - t0 > 0.5 else 0.0
        if now - t0 > 3:
            self._last = (now, done)
        left = (self.total - done) / speed if speed > 1e5 and self.state == "running" else None
        return {"state": self.state, "error": self.error, "done_gb": round(done / 1e9, 2),
                "total_gb": round(self.total / 1e9, 2), "progress": round(done / self.total, 3) if self.total else 0,
                "mb_s": round(speed / 1e6, 1), "eta": round(left) if left else None, "stopping": self.stopping}


class Downloads:
    def __init__(self, on_done=None):
        self.jobs: dict[str, Download] = {}
        self.on_done = on_done  # called after a model was installed (the page then offers it)
        self._lock = threading.Lock()

    def view(self) -> dict:
        return {k: d.public() for k, d in self.jobs.items()}

    def running(self) -> Optional[str]:
        return next((k for k, d in self.jobs.items() if d.state == "running"), None)

    def start(self, key: str, files: Optional[list] = None) -> dict:
        """files: the repo listing, read from HuggingFace when not given (the tests give their own)."""
        item = models.ITEMS.get(key)
        if item is None:
            raise KeyError(key)
        with self._lock:
            if models.installed(key):
                raise ValueError(f"{item.label} is already installed.")
            busy = self.running()
            if busy:
                raise ValueError(f"{models.ITEMS[busy].label} is still downloading. One at a time.")
            try:
                files = files if files is not None else repo_files(item)
            except Exception as e:
                raise ValueError(f"Could not reach HuggingFace to look up {item.label}: {e}")
            d = Download(key, files)
            missing = d.total - d.bytes_done()
            free = _free_bytes(d.target)
            if missing * MARGIN + FREE_FLOOR > free:
                raise ValueError(f"Not enough space: {item.label} needs {missing / 1e9:.1f} GB more, and there is "
                                 f"{free / 1e9:.1f} GB free on that drive. Free some space, or choose another models "
                                 f"folder in Settings.")
            os.makedirs(models.CHECKPOINTS, exist_ok=True)
            with open(models.downloading_marker(key), "w", encoding="utf-8") as f:
                f.write(item.repo)
            d.proc = subprocess.Popen([sys.executable, "-m", "app.download_worker", key], cwd=STUDIO,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      encoding="utf-8", errors="replace",
                                      env=dict(os.environ, PYTHONUTF8="1", HF_HUB_DISABLE_PROGRESS_BARS="1"))
            self.jobs[key] = d
        threading.Thread(target=self._wait, args=(d,), name=f"download-{key}", daemon=True).start()
        return d.public()

    def _wait(self, d: Download) -> None:
        out = d.proc.stdout.read() if d.proc.stdout else ""
        d.proc.wait()
        weights = all(models.has_weights(f) for f in models.ITEMS[d.key].folders)
        if d.stopping:
            d.state = "stopped"  # marker stays: the model is not complete; a next download continues
        elif d.proc.returncode == 0 and "[download] done" in out and weights:
            os.remove(models.downloading_marker(d.key))
            d.state = "done"
            if self.on_done:
                self.on_done(d.key)
        else:
            d.state = "error"
            last = [line for line in out.splitlines() if line.strip()][-3:]
            d.error = " ".join(last)[-400:] or f"the download stopped (exit code {d.proc.returncode})"
            print(f"[music-lab] download {d.key} failed:\n{out[-2000:]}", flush=True)

    def stop(self, key: str) -> dict:
        d = self.jobs.get(key)
        if d is None:
            raise KeyError(key)
        if d.state == "running" and d.proc is not None:
            d.stopping = True
            d.proc.kill()
        return d.public()
