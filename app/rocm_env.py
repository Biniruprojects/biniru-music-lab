"""Prepare the ROCm-on-Windows environment BEFORE anything imports torch or acestep.

Import this module first. It does four things:
1. the environment variables that made ACE-Step work on the RX 9070 (Aug-Oct 2026);
2. a stub for torch.distributed.nn, which AMD's Windows wheel does not ship (the same stub that made a
   ComfyUI test workflow run);
3. the parts of torch.distributed that AMD's Windows wheel leaves out (is_initialized, get_rank, ...), each saying
   "one GPU, no distributed run". The test PC had this in a file inside its own ACE-Step install (11 Aug); an
   ACE-Step that the installer puts down is the plain one, so the studio brings it itself (19 Dec);
4. puts the existing ACE-Step install on sys.path. We never modify that folder.
"""
import os
import sys
import types

from .settings import SETTINGS  # plain json, no torch: safe before torch

ACE_ROOT = SETTINGS["ace_root"]  # settings.json or MUSICLAB_ACE_ROOT (M3)

os.environ.setdefault("ACESTEP_LM_BACKEND", "pt")
os.environ.setdefault("ACESTEP_ROCM_DTYPE", "bfloat16")  # float32 decode took 9.5 min, bfloat16 4.7 s (11 Aug)
os.environ.setdefault("TORCH_COMPILE_BACKEND", "eager")
os.environ.setdefault("MIOPEN_FIND_MODE", "FAST")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
# ACE-Step stops a render after 600 s. A full-song remix on XL best measured 463 s per version (5 Dec) and went over
# 600 s on the test PC, so give it an hour; the page shows the real estimate.
os.environ.setdefault("ACESTEP_GENERATION_TIMEOUT", "3600")

import torch.distributed  # noqa: E402

try:
    import torch.distributed.nn  # noqa: F401
except ImportError:
    for _m in [m for m in sys.modules if m.startswith("torch.distributed.nn")]:
        del sys.modules[_m]
    _stub = types.ModuleType("torch.distributed.nn")

    def _refuse(*_a, **_k):
        raise RuntimeError("torch.distributed is not available in the ROCm Windows build")

    _stub.all_reduce = _refuse
    sys.modules["torch.distributed.nn"] = _stub
    torch.distributed.nn = _stub

# What a single-GPU run answers. Only added where the wheel has nothing: a full torch keeps its own.
SINGLE_GPU = {
    "is_available": lambda: False,
    "is_initialized": lambda: False,
    "get_world_size": lambda *a, **k: 1,
    "get_rank": lambda *a, **k: 0,
    "barrier": lambda *a, **k: None,
    "destroy_process_group": lambda *a, **k: None,
}


def fill_distributed(dist) -> list:
    """Add the SINGLE_GPU answers that `dist` lacks; returns their names."""
    added = [name for name in SINGLE_GPU if not hasattr(dist, name)]
    for name in added:
        setattr(dist, name, SINGLE_GPU[name])
    return added


fill_distributed(torch.distributed)

# Never a network folder first in the import path (final review A2): its code would run here, and Windows would send
# the user's login to that server. The Settings page refuses one; this also covers a settings.json edited by hand.
if ACE_ROOT.startswith(("\\\\", "//")):
    raise SystemExit(f"The ACE-Step 1.5 folder may not be a network folder: {ACE_ROOT}. Install ACE-Step on this PC.")
if ACE_ROOT not in sys.path:
    sys.path.insert(0, ACE_ROOT)
