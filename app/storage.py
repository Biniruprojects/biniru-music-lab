"""Bouwplan M9a: what the studio keeps on the disk, and cleaning up what is no longer needed.

- Leftovers: a job works in library/ace_job_*, reading a song in _scores/read_*. A finished job removes its own folder;
  a crash or a closed window leaves it behind (16 Dec: 2 + 2 of them, one of 39 MB). Removed at the start, but only by
  the studio that really starts (server.main checks the port first): a second start must never touch the folder of a
  job that is running in the first.
- Trash: Delete moves a song to _trash and nothing ever emptied it (16 Dec: "als je nooit je prullenbak
  leegmaakt dan is dat ook wel onnodige data"; 1.8 GB, 81 songs). Now: see it, put a song back, empty it.
- MP3 copies: Download MP3 leaves audio.mp3 next to the song (17 Dec: 5 of them, 56 MB); made again on the next download.
- Uploads: _sources keeps a copy of every song dropped in Remix or Cover (262 MB). A song that was made from one
  points to it (recipe, Compare with the original), so only uploads no song points to may go, and only while no job
  is waiting or running (a job in the line may be about to read one).
- Duplicates: two songs with the very same audio (a recipe made again gives the same song to the last sample, M5).
"""
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import time
from typing import Optional

from . import fileutil

DELETED_MARK = "_deleted"   # in a trash folder: when it was deleted (folders from before 17 Dec have none)
HASHES = "_hashes.json"     # id -> [size, mtime_ns, sha1] of audio.flac, so a file is only read again when it changed
_SOURCE_ID = re.compile(r"^([0-9a-f]{16})\.json$")
_SAFE = re.compile(r"^[\w.-]+\Z")  # \Z: "$" also lets a final line break through (SEC L3)


def folder_size(path: str) -> int:
    """Bytes in a folder and everything under it. Junctions are not followed (the XL models are linked that way:
    their files would count twice)."""
    total = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_junction() or e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        total += folder_size(e.path)
                    else:
                        total += e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def _rmtree(path: str) -> int:
    """Remove a folder for good. Returns the bytes it held (0 when it could not be removed)."""
    size = folder_size(path)
    for _ in range(3):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return size
        time.sleep(0.2)  # Windows: a file still open for a moment
    return 0


# ---------------------------------------------------------------- leftovers
def clean_leftovers(lib, scores_root: str) -> dict:
    """Remove the temporary folders of jobs that never finished. Call only from the one studio that starts."""
    gone, freed = 0, 0
    for root, prefix in ((lib.root, "ace_job_"), (scores_root, "read_")):
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            path = os.path.join(root, name)
            if name.startswith(prefix) and os.path.isdir(path):
                size = _rmtree(path)
                if not os.path.exists(path):
                    gone, freed = gone + 1, freed + size
    return {"folders": gone, "bytes": freed}


def clean_uploads(root: str) -> int:
    """Uploads of requests that never finished (the studio stopped in the middle of adding a look, a project or a
    song, SEC L9). Every upload is a temp file _upload_* in the library folder that its own request removes, so at the
    start none is in use. Call only from the one studio that starts. Returns how many were removed."""
    gone = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        path = os.path.join(root, name)
        if name.startswith("_upload_") and os.path.isfile(path):
            try:
                os.remove(path)
                gone += 1
            except OSError:
                pass  # held open by a virus scanner: the next start removes it
    return gone


# ---------------------------------------------------------------- trash
def mark_deleted(folder: str) -> None:
    try:
        with open(os.path.join(folder, DELETED_MARK), "w", encoding="utf-8") as f:
            f.write(_dt.datetime.now().isoformat(timespec="seconds"))
    except OSError:
        pass  # the song is in the trash either way; only the date is missing


def trash_items(lib) -> list:
    out = []
    try:
        names = os.listdir(lib.trash)
    except OSError:
        return out
    for name in names:
        folder = os.path.join(lib.trash, name)
        if not os.path.isdir(folder):
            continue
        meta = {}
        try:
            with open(os.path.join(folder, "meta.json"), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            pass
        deleted = None
        try:
            with open(os.path.join(folder, DELETED_MARK), encoding="utf-8") as f:
                deleted = f.read().strip() or None
        except OSError:
            pass
        out.append({"name": name, "id": meta.get("id") or name, "title": meta.get("title") or name,
                    "mode": meta.get("mode"), "created": meta.get("created"), "deleted": deleted,
                    "duration": meta.get("duration"), "bytes": folder_size(folder)})
    out.sort(key=lambda x: (x["deleted"] or "", x["created"] or ""), reverse=True)
    return out


def restore(lib, name: str) -> dict:
    """Put a song from the trash back in the library, under its own id. Its playlists get it back too (they keep the
    ids of deleted songs)."""
    if not _SAFE.match(name or ""):
        raise KeyError(name)
    src = os.path.join(lib.trash, name)
    if not os.path.isdir(src):
        raise KeyError(name)
    try:
        with open(os.path.join(src, "meta.json"), encoding="utf-8") as f:
            entry_id = json.load(f).get("id") or name
    except (OSError, ValueError):
        entry_id = name
    if not _SAFE.match(entry_id):
        raise ValueError("This folder has no usable song id.")
    dst = os.path.join(lib.root, entry_id)
    if os.path.exists(dst):
        raise FileExistsError("A song with the same id is already in the library.")
    os.rename(src, dst)
    try:
        os.remove(os.path.join(dst, DELETED_MARK))
    except OSError:
        pass
    return lib.get(entry_id)


def empty_trash(lib) -> dict:
    """Everything in the trash, gone for good."""
    gone, freed, left = 0, 0, 0
    for item in trash_items(lib):
        size = _rmtree(os.path.join(lib.trash, item["name"]))
        if os.path.exists(os.path.join(lib.trash, item["name"])):
            left += 1
        else:
            gone, freed = gone + 1, freed + size
    return {"songs": gone, "bytes": freed, "left": left}


# ---------------------------------------------------------------- mp3 copies
def mp3_copies(lib) -> list:
    out = []
    for e in lib.list():
        p = os.path.join(lib.path(e["id"]), "audio.mp3")
        if os.path.isfile(p):
            out.append(p)
    return out


def remove_mp3_copies(lib) -> dict:
    gone, freed = 0, 0
    for p in mp3_copies(lib):
        try:
            size = os.path.getsize(p)
            os.remove(p)
            gone, freed = gone + 1, freed + size
        except OSError:
            continue  # being downloaded right now: it stays
    return {"files": gone, "bytes": freed}


# ---------------------------------------------------------------- uploads
def _trash_metas(lib) -> list:
    out = []
    try:
        names = os.listdir(lib.trash)
    except OSError:
        return out
    for name in names:
        try:
            with open(os.path.join(lib.trash, name, "meta.json"), encoding="utf-8") as f:
                out.append(json.load(f))
        except (OSError, ValueError):
            pass
    return out


def _used_sources(lib) -> set:
    """Uploads a song points to. Songs in the trash count too (final review, CODE 8): "Remove unused uploads" took the
    upload behind a remix in the trash, and after Put back its Compare and Recipe no longer worked."""
    used = set()
    for e in list(lib.list()) + _trash_metas(lib):
        for block in ("remix", "cover"):
            sid = (e.get(block) or {}).get("source_id") if isinstance(e, dict) else None
            if sid:
                used.add(sid)
    return used


def uploads(lib) -> dict:
    """Every upload in _sources, which ones a song points to, and the trimmed copies (made again when needed)."""
    used = _used_sources(lib)
    files = {}
    try:
        names = os.listdir(lib.sources)
    except OSError:
        names = []
    for name in names:
        p = os.path.join(lib.sources, name)
        if os.path.isfile(p):
            files[name] = os.path.getsize(p)
    ids = {m.group(1) for n in files if (m := _SOURCE_ID.match(n))}
    unused = {i for i in ids if i not in used}
    unused_files = [n for n in files if n[:16] in unused or n.startswith("cut_")]
    return {"count": len(ids), "bytes": sum(files.values()), "used": len(ids & used),
            "unused": len(unused), "unused_files": unused_files,
            "unused_bytes": sum(files[n] for n in unused_files)}


def remove_unused_uploads(lib) -> dict:
    u = uploads(lib)
    gone, freed = 0, 0
    for name in u["unused_files"]:
        p = os.path.join(lib.sources, name)
        try:
            size = os.path.getsize(p)
            os.remove(p)
            gone, freed = gone + 1, freed + size
        except OSError:
            continue
    return {"files": gone, "bytes": freed, "uploads": u["unused"]}


# ---------------------------------------------------------------- duplicates
def duplicates(lib) -> list:
    """Groups of songs whose audio file is exactly the same, oldest first in each group."""
    path = os.path.join(lib.root, HASHES)
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    entries = lib.list()
    fresh, groups = {}, {}
    for e in entries:
        audio = os.path.join(lib.path(e["id"]), "audio.flac")
        try:
            st = os.stat(audio)
        except OSError:
            continue
        old = cache.get(e["id"])
        if old and old[0] == st.st_size and old[1] == st.st_mtime_ns:
            sha = old[2]
        else:
            h = hashlib.sha1()
            with open(audio, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            sha = h.hexdigest()
        fresh[e["id"]] = [st.st_size, st.st_mtime_ns, sha]
        groups.setdefault(sha, []).append(e)
    if fresh != cache:
        try:
            fileutil.write_json(path, fresh)
        except OSError:
            pass
    out = []
    for g in groups.values():
        if len(g) > 1:
            # the versions of one job share the second they were made in: then the id decides (-00 before -01)
            g.sort(key=lambda e: (e.get("created") or "", e["id"]))
            out.append([{"id": e["id"], "title": e.get("title"), "created": e.get("created"), "mode": e.get("mode"),
                         "bytes": fresh[e["id"]][0]} for e in g])
    return out


# ---------------------------------------------------------------- overview
def overview(lib, scores_root: str, models_root: Optional[str] = None) -> dict:
    songs = lib.list()
    song_bytes = sum(folder_size(lib.path(e["id"])) for e in songs)
    mp3 = mp3_copies(lib)
    trash = trash_items(lib)
    out = {
        "songs": {"count": len(songs), "bytes": song_bytes},
        "mp3": {"count": len(mp3), "bytes": sum(os.path.getsize(p) for p in mp3 if os.path.isfile(p))},
        "trash": {"count": len(trash), "bytes": sum(t["bytes"] for t in trash), "items": trash},
        "uploads": {k: v for k, v in uploads(lib).items() if k != "unused_files"},
        "scores": {"bytes": folder_size(scores_root)},
        "duplicates": duplicates(lib),
        "free": [],
    }
    if models_root and os.path.isdir(models_root):
        out["models"] = {"bytes": folder_size(models_root), "path": models_root}
    seen = set()
    for label, p in (("library", lib.root), ("models", models_root)):
        if not p or not os.path.isdir(p):
            continue
        drive = os.path.splitdrive(os.path.abspath(p))[0].upper() or p
        if drive in seen:
            continue
        seen.add(drive)
        try:
            out["free"].append({"drive": drive, "for": label, "bytes": shutil.disk_usage(p).free})
        except OSError:
            pass
    return out
