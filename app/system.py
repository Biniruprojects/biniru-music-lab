"""System check for the Models page (bouwplan M3): what this PC has and what is missing, in plain words. Only what can
be read reliably; nothing is guessed (feature proposal: "show only measurements the backend can read reliably").
"""
import os
import shutil
import subprocess

import torch

from . import cover, models
from .settings import SETTINGS


def _row(name: str, ok, detail: str, fix: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": detail, "fix": fix}  # ok: True, False, or None = good to know


def _ace_version(root: str) -> str:
    try:
        out = subprocess.run(["git", "-C", root, "log", "-1", "--format=%h %cs"], capture_output=True, text=True,
                             timeout=5)
        if out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:  # the installer's ACE-Step is a zip, not a git folder: it notes the commit (install\install.py)
        with open(os.path.join(root, ".biniru-commit"), encoding="utf-8") as f:
            return f.read().strip()[:7]
    except OSError:
        return ""


def check() -> list:
    rows = []
    if torch.cuda.is_available():
        p = torch.cuda.get_device_properties(0)
        total = p.total_memory / 2**30
        backend = f"ROCm {torch.version.hip}" if getattr(torch.version, "hip", None) else f"CUDA {torch.version.cuda}"
        rows.append(_row("Graphics card", True, f"{p.name}, {total:.1f} GB video memory, {backend}"))
        if total < 15:
            rows.append(_row("Video memory", None, f"{total:.0f} GB: Standard fits; XL needs about 15 GB.",
                             "Use Standard, or the 0.6B songwriter if memory runs out."))
    else:
        rows.append(_row("Graphics card", False, "No graphics card found that PyTorch can use.",
                         "Without one, everything runs on the processor: very slowly."))
    rows.append(_row("PyTorch", True, torch.__version__))
    root = SETTINGS["ace_root"]
    if os.path.isdir(os.path.join(root, "acestep")):
        version = _ace_version(root)
        rows.append(_row("ACE-Step 1.5", True, root + (f" (version {version})" if version else "")))
    else:
        rows.append(_row("ACE-Step 1.5", False, f"Not found in {root}.", "Set the right folder under Paths."))
    if models.starter_ok():
        rows.append(_row("Starter pack", True, "Installed: ACE-Step can make music."))
    else:
        rows.append(_row("Starter pack", False, "Not installed yet: no ACE-Step model works without it.",
                         "Download the starter pack below (10.1 GB)."))
    if cover.available():
        rows.append(_row("YuE2 + SheetSage2", True, f"Found in {cover.YUE_HOME}: Create with YuE2 and Cover work."))
    else:
        rows.append(_row("YuE2 + SheetSage2", None, f"Not found in {cover.YUE_HOME}: YuE2 and Cover are off.",
                         "Install it under Models: YuE2, Install (15 GB). Or set the folder of your own under Paths."))
    if shutil.which("ffmpeg"):
        rows.append(_row("ffmpeg", True, "Found: MP3 downloads work."))
    else:
        rows.append(_row("ffmpeg", False, "Not found: MP3 downloads and some uploads (m4a) fail.",
                         "Install ffmpeg and make sure it is on the PATH."))
    try:
        free = shutil.disk_usage(models.MODELS_ROOT if os.path.isdir(models.MODELS_ROOT) else os.path.dirname(
            models.MODELS_ROOT)).free / 1e9
        rows.append(_row("Free space for models", True if free >= 25 else None,
                         f"{free:.0f} GB free on the drive of {models.MODELS_ROOT}.",
                         "" if free >= 25 else "One XL model takes 20 GB."))
    except OSError:
        pass
    return rows
