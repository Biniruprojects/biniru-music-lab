"""Writing small state files safely on Windows.

os.replace onto a file that another process (or thread) has open fails there with "Access is denied" (WinError 5).
Seen 16 Dec: the queue file could not be updated while it was being read, the write was skipped, and the file kept an
old line-up; after a restart finished jobs would have run again. A virus scanner or indexer can hold a file open the
same way. So: try again for a moment (the same idea as Library.delete).
"""
import json
import os
import time


def replace(tmp: str, dst: str, tries: int = 40, wait: float = 0.05) -> None:
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def write_json(path: str, data, indent: int = 1) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    replace(tmp, path)
