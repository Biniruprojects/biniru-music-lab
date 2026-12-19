"""One model download in its own process, so Stop can end it at once (bouwplan M3). Started by app/downloads.py:

  <python> -m app.download_worker <catalog key>      (from the studio folder)

HuggingFace only, public repos, no account. Half-finished files stay in .cache/huggingface/download, so a next
download of the same model continues where this one stopped.
"""
import os
import sys

import huggingface_hub.file_download as _hf_fd
from huggingface_hub import snapshot_download

from .models import CHECKPOINTS, ITEMS

# Windows without developer mode cannot make symlinks; huggingface_hub decides that per folder AFTER already answering
# "yes" to its download threads (6 Dec, WinError 1314, same fix as yue_runner.py). Always copy.
_hf_fd.are_symlinks_supported = lambda *a, **k: False


def main():
    item = ITEMS[sys.argv[1]]
    target = os.path.join(CHECKPOINTS, item.local) if item.local else CHECKPOINTS
    os.makedirs(target, exist_ok=True)
    snapshot_download(repo_id=item.repo, revision=item.revision or None, local_dir=target,
                      allow_patterns=item.patterns)  # the pinned version (models.REVISIONS)
    print("[download] done", flush=True)


if __name__ == "__main__":
    main()
