"""The library: every creation is a folder with the audio and a meta.json next to it.

library/<id>/audio.flac + meta.json. Delete moves the folder to library/_trash (recoverable by hand).
Uploaded remix sources are copied to library/_sources; the original file on the PC is never touched.
Next to the songs (M4a/b): _collections.json (saved filters) and _playlists.json (songs in your own order).
M7: _render/ holds edited copies that were only listened to or exported (a short-lived cache, app/audiotools.py);
"Save as a new song" makes a song of its own (mode "edit"), the original is never changed.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from typing import Optional

import numpy as np
import soundfile as sf

from . import fileutil, lyric_timing, storage

PEAK_BINS = 600
_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9]{2}\Z")  # \Z: "$" also lets "…-00\n" through (SEC L3)

# Limits for audio that comes in from outside (final review B2, 19 Dec 2026). Before, a few KB of FLAC holding 24 hours
# of silence was decoded whole for its waveform (about 33 GB of memory). Longer files are refused, never cut.
MAX_BYTES = 500 * 1024 ** 2   # one uploaded or imported file
MAX_SECONDS = 60 * 60         # one song
# Only files named as audio (or video with sound) reach ffmpeg (final review L1): a playlist such as .m3u8 would make
# ffmpeg read other files on this PC. -protocol_whitelist file: ffmpeg reads the one local file and nothing else.
AUDIO_EXT = (".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wma", ".aif", ".aiff", ".alac",
             ".ape", ".wv", ".mp4", ".m4v", ".mkv", ".mka", ".webm", ".mov")


def check_audio_name(name: str) -> None:
    """ValueError when the file name is not one of AUDIO_EXT."""
    if os.path.splitext(name or "")[1].lower() not in AUDIO_EXT:
        raise ValueError(f"{os.path.basename(name or 'upload')}: not an audio file this studio takes "
                         f"(it takes {', '.join(e[1:] for e in AUDIO_EXT[:8])} and more).")


def check_size(path: str, name: str) -> None:
    if os.path.getsize(path) > MAX_BYTES:
        raise ValueError(f"{os.path.basename(name)}: larger than {MAX_BYTES // 1024 ** 2} MB.")


def _to_audio(src: str, dst: str, *codec: str) -> None:
    """ffmpeg: one local file in, at most MAX_SECONDS + 1 s out (so a longer file is noticed after, not decoded whole)."""
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-protocol_whitelist", "file", "-i", src,
                    "-t", str(MAX_SECONDS + 1), "-vn", *codec, dst], check=True, capture_output=True)


def check_seconds(seconds: float, name: str) -> None:
    if seconds > MAX_SECONDS:
        raise ValueError(f"{os.path.basename(name)}: longer than {MAX_SECONDS // 60} minutes.")


class InUseError(Exception):
    """Windows refuses to move a song whose audio is still open (the player streams it from the server)."""


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def peaks(path: str, bins: int = PEAK_BINS) -> list:
    """Max absolute amplitude per bin, 0..1, for drawing the waveform. Read in blocks (B2): a long file no longer
    needs all of its samples in memory at once."""
    out = np.zeros(bins, dtype=np.float32)
    with sf.SoundFile(path) as f:
        total = f.frames
        if total <= 0:
            return [0.0] * bins
        edges = np.linspace(0, total, bins + 1).astype(np.int64)
        pos = 0
        for block in f.blocks(blocksize=1 << 16, dtype="float32", always_2d=True):
            mono = np.abs(block).max(axis=1)
            end = min(pos + mono.size, total)
            first = int(np.searchsorted(edges, pos, side="right")) - 1
            for b in range(max(first, 0), bins):
                lo, hi = max(edges[b], pos), min(edges[b + 1], end)
                if lo >= end:
                    break
                if hi > lo:
                    out[b] = max(out[b], float(mono[lo - pos:hi - pos].max()))
            pos = end
            if pos >= total:
                break
    return [round(min(1.0, float(x)), 3) for x in out]


_LANGUAGE_WORDS = {"english", "mandarin", "chinese"}


def title_from_style(style: str, mode: str) -> str:
    """A title when none was typed: the first words of the style. UX-review 18 Dec: without YuE2's language word in
    front (four songs were all "English belgian dance eurodance 2000s")."""
    words = re.findall(r"[\w'™-]+", style or "")
    while words and words[0].lower() in _LANGUAGE_WORDS:
        words.pop(0)
    t = " ".join(words[:5]) or ("Remix" if mode == "remix" else "Untitled")
    return t[:48]


def clean_name(name: str) -> str:
    """A song's name from its file name, without what rippers add (UX-review 18 Dec: "Wham! - 08 - Careless Whisper
    [CD][FLAC][820 kbps]"): [tags], a track number in front or between dashes, underscores."""
    n = re.sub(r"\[[^\]]*\]", " ", name or "")
    n = n.replace("_", " ")
    n = re.sub(r"\s-\s\d{1,3}\s-\s", " - ", n)
    n = re.sub(r"^\s*\d{1,3}\s*[-.)]\s*", "", n)
    n = re.sub(r"\s+", " ", n).strip(" -")
    return n or (name or "").strip()


_NOT_GENRE = {"english", "mandarin", "chinese", "instrumental", "vocal", "vocals"}


def guess_genre(style: str) -> str:
    """A short main genre for the card (6 Dec: "hoofdgenre kort per track"): the first part of the style,
    without YuE2's language word or a tempo. Only a first guess; it can be changed per song."""
    for part in (style or "").split(","):
        words = [w for w in re.findall(r"[A-Za-z0-9'&-]+", part) if w.lower() not in _NOT_GENRE
                 and not re.fullmatch(r"\d+(bpm)?", w.lower()) and w.lower() != "bpm"]
        if words:
            return " ".join(words[:3]).lower()[:28]
    return ""


# What a person can change on a song (M4a). Everything else in meta.json is what the model was given and made.
MAX_TITLE, MAX_TAGS, MAX_TAG, MAX_GENRE = 80, 12, 24, 28


def clean_tags(tags) -> list:
    out, seen = [], set()
    for t in tags or []:
        t = re.sub(r"\s+", " ", str(t)).strip(" ,#")[:MAX_TAG]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:MAX_TAGS]


class Library:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.trash = os.path.join(self.root, "_trash")
        self.sources = os.path.join(self.root, "_sources")
        self.renders = os.path.join(self.root, "_render")
        for d in (self.root, self.trash, self.sources):
            os.makedirs(d, exist_ok=True)
        self._lock = threading.Lock()
        self._song_locks = {}  # entry id -> Lock: one MP3 copy is made at a time per song (B6)
        self._words_locks = {}  # entry id -> Lock: one change of the lyric timing at a time (L2)

    def _song_lock(self, entry_id: str) -> threading.Lock:
        with self._lock:
            return self._song_locks.setdefault(entry_id, threading.Lock())

    # ---------------------------------------------------------------- ids and paths
    def _new_id(self) -> str:
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        for n in range(100):
            cand = f"{stamp}-{n:02d}"
            if not os.path.exists(os.path.join(self.root, cand)) and not os.path.exists(os.path.join(self.trash, cand)):
                return cand
        raise RuntimeError("no free id")

    def path(self, entry_id: str) -> str:
        if not _ID_RE.match(entry_id or ""):
            raise KeyError(entry_id)
        p = os.path.join(self.root, entry_id)
        if not os.path.isdir(p):
            raise KeyError(entry_id)
        return p

    def audio_path(self, entry_id: str) -> str:
        return os.path.join(self.path(entry_id), "audio.flac")

    # ---------------------------------------------------------------- write
    def add(self, generated_file: str, meta: dict) -> dict:
        """Take ownership of a freshly generated file (our own output) and write its meta."""
        with self._lock:
            entry_id = self._new_id()
            folder = os.path.join(self.root, entry_id)
            os.makedirs(folder)
        dst = os.path.join(folder, "audio.flac")
        shutil.move(generated_file, dst)
        info = sf.info(dst)
        meta = dict(meta)
        meta.update({"id": entry_id, "created": _dt.datetime.now().isoformat(timespec="seconds"),
                     "duration": round(info.duration, 2), "sample_rate": info.samplerate,
                     "favorite": bool(meta.get("favorite", False)), "peaks": peaks(dst)})
        meta.setdefault("title", title_from_style(meta.get("style", ""), meta.get("mode", "create")))
        meta.setdefault("genre", guess_genre(meta.get("style", "")))
        meta.setdefault("rating", 0)
        meta.setdefault("tags", [])
        self._write_meta(entry_id, meta)
        return meta

    def _write_meta(self, entry_id: str, meta: dict) -> None:
        folder = os.path.join(self.root, entry_id)
        tmp = os.path.join(folder, "meta.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        fileutil.replace(tmp, os.path.join(folder, "meta.json"))  # atomic: never a half-written meta

    def get(self, entry_id: str) -> dict:
        with open(os.path.join(self.path(entry_id), "meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
        # Songs from before M4a: the same fields, not written until something is changed
        meta.setdefault("genre", guess_genre(meta.get("style", "")))
        meta.setdefault("rating", 0)
        meta.setdefault("tags", [])
        return meta

    def update(self, entry_id: str, changes: dict) -> dict:
        """Title, rating 0-5, tags, genre, favorite: what a person can change on a song (M4a)."""
        with self._lock:
            meta = self.get(entry_id)
            if "title" in changes:
                title = re.sub(r"\s+", " ", str(changes["title"] or "")).strip()[:MAX_TITLE]
                if not title:
                    raise ValueError("A song needs a name.")
                meta["title"] = title
            if "rating" in changes:
                meta["rating"] = max(0, min(5, int(changes["rating"] or 0)))
            if "tags" in changes:
                meta["tags"] = clean_tags(changes["tags"])
            if "genre" in changes:
                meta["genre"] = re.sub(r"\s+", " ", str(changes["genre"] or "")).strip()[:MAX_GENRE]
            if "favorite" in changes:
                meta["favorite"] = bool(changes["favorite"])
            if "project" in changes:  # M10: the project it is in (checked by the caller); empty = none
                if changes["project"]:
                    meta["project"] = str(changes["project"])
                else:
                    meta.pop("project", None)
            self._write_meta(entry_id, meta)
        return meta

    def list(self) -> list:
        out = []
        for name in os.listdir(self.root):
            if not _ID_RE.match(name):
                continue
            try:
                out.append(self.get(name))
            except (OSError, ValueError, KeyError):
                continue
        out.sort(key=lambda m: m["id"], reverse=True)
        return out

    def set_favorite(self, entry_id: str, favorite: bool) -> dict:
        return self.update(entry_id, {"favorite": favorite})

    def remember(self, entry_id: str, key: str, value) -> dict:
        """Keep something the studio worked out about a song (M7: the analysis), so it is not measured twice."""
        with self._lock:
            meta = self.get(entry_id)
            meta[key] = value
            self._write_meta(entry_id, meta)
        return meta

    def forget(self, entry_id: str, key: str) -> dict:
        """The opposite of remember (M10: a link to a song that did not come along with an imported project)."""
        with self._lock:
            meta = self.get(entry_id)
            if key in meta:
                meta.pop(key)
                self._write_meta(entry_id, meta)
        return meta

    # ---------------------------------------------------------------- lyric timing (LRC module L1)
    def save_words(self, entry_id: str, doc: dict) -> dict:
        """When every word is sung, next to the song (words.json). meta.json only gets the counts ("lyric_timing"),
        so the library list stays small. KeyError when the song is gone."""
        folder = self.path(entry_id)
        with self._words_lock(entry_id):
            lyric_timing.save(folder, doc)
            return self.remember(entry_id, "lyric_timing", lyric_timing.summary(doc))

    def words(self, entry_id: str) -> Optional[dict]:
        """The lyric timing of a song, None = not timed (yet). KeyError when the song is gone."""
        return lyric_timing.load(self.path(entry_id))

    def _words_lock(self, entry_id: str) -> threading.Lock:
        """One change of a song's timing at a time (L2: the editor saves by itself while a timing job may finish)."""
        with self._lock:
            return self._words_locks.setdefault(entry_id, threading.Lock())

    def edit_words(self, entry_id: str, times: list, show_early: Optional[float] = None, placed=None,
                   made: Optional[str] = None) -> dict:
        """L2: the editor's times (lyric_timing.apply_times) into words.json; words.auto.json stays as the model made it.
        placed: all the lines a person moved or tapped (None = leave as they are). made: the "made" of the timing the
        editor opened (None = not checked). Returns the new timing. KeyError: song gone; LookupError: not timed;
        lyric_timing.TimedAgain: timed again since the editor opened it; ValueError: the edit does not fit."""
        folder = self.path(entry_id)
        with self._words_lock(entry_id):
            doc = lyric_timing.load(folder)
            if doc is None:
                raise LookupError(entry_id)
            if made is not None and doc.get("made", "") != made:  # CODE 1.2: never old times over a new timing
                raise lyric_timing.TimedAgain(entry_id)
            new = lyric_timing.apply_times(doc, times, show_early, placed)
            lyric_timing.save_edit(folder, new)
            self.remember(entry_id, "lyric_timing", lyric_timing.summary(new))
        return new

    def reset_words(self, entry_id: str) -> dict:
        """L2 "Back to the model's timing": words.auto.json becomes words.json again ("Show words early" is kept).
        KeyError: song gone; LookupError: there is no timing of the model."""
        folder = self.path(entry_id)
        with self._words_lock(entry_id):
            auto = lyric_timing.load_auto(folder)
            if auto is None:
                raise LookupError(entry_id)
            now = lyric_timing.load(folder) or {}
            if "show_early" in now:
                auto["show_early"] = now["show_early"]
            lyric_timing.save_edit(folder, auto)
            self.remember(entry_id, "lyric_timing", lyric_timing.summary(auto))
        return auto

    def add_edit(self, entry_id: str, rendered_flac: str, report: dict) -> dict:
        """An edited copy (trim, fades, loudness) as a song of its own. It keeps the words, style and tags of the
        original and points back to it ("edit": {"entry_id": …}), so Compare with the original works."""
        src = self.get(entry_id)
        keep = {k: src[k] for k in ("style", "lyrics", "genre", "tags", "instrumental", "language", "bpm", "keyscale",
                                    "profile", "decoder", "lokr", "lokr_scale", "trigger", "project") if k in src}
        title = f"{src.get('title') or 'Song'} (edit)"[:MAX_TITLE]
        edit = {k: report.get(k) for k in ("start", "end", "fade_in", "fade_out", "lufs_target", "lufs", "gain_db",
                                           "limited_by_peak")}
        edit.update(entry_id=entry_id, source=src.get("title") or "")
        return self.add(rendered_flac, dict(keep, mode="edit", title=title, edit=edit))

    # ---------------------------------------------------------------- smart collections (M4a): saved filters
    def _collections_file(self) -> str:
        return os.path.join(self.root, "_collections.json")

    def collections(self) -> list:
        try:
            with open(self._collections_file(), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _write_collections(self, items: list) -> None:
        fileutil.write_json(self._collections_file(), items)

    def save_collection(self, name: str, filters: dict) -> dict:
        """A filter with a name ("all 4-5 stars", "all YuE2"). The same name again = that collection changes."""
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
        if not name:
            raise ValueError("Give the collection a name.")
        allowed = {"search", "fav", "model", "mode", "rating", "tag", "length", "since", "bpm_min", "bpm_max", "sort"}
        filters = {k: v for k, v in (filters or {}).items() if k in allowed and v not in (None, "", [])}
        with self._lock:
            items = [c for c in self.collections() if c.get("name", "").lower() != name.lower()]
            entry = {"id": hashlib.sha1(name.lower().encode("utf-8")).hexdigest()[:10], "name": name,
                     "filters": filters}
            items.append(entry)
            items.sort(key=lambda c: c["name"].lower())
            self._write_collections(items)
        return entry

    # ---------------------------------------------------------------- playlists (M4b): songs in an order of your own
    def _playlists_file(self) -> str:
        return os.path.join(self.root, "_playlists.json")

    def _read_playlists(self) -> list:
        try:
            with open(self._playlists_file(), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _exists(self, entry_id: str) -> bool:
        return bool(_ID_RE.match(entry_id or "")) and os.path.isdir(os.path.join(self.root, entry_id))

    def playlists(self) -> list:
        """Songs that were deleted since drop out here (they stay in the file, so moving a folder back from _trash
        brings them back in the list)."""
        return [dict(p, items=[i for i in p.get("items", []) if self._exists(i)]) for p in self._read_playlists()]

    def playlist(self, playlist_id: str) -> dict:
        for p in self.playlists():
            if p.get("id") == playlist_id:
                return p
        raise KeyError(playlist_id)

    def _change_playlists(self, fn):
        with self._lock:
            items = self._read_playlists()
            result = fn(items)
            fileutil.write_json(self._playlists_file(), items)
        return result

    @staticmethod
    def _clean_name(name: str) -> str:
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:60]
        if not name:
            raise ValueError("Give the playlist a name.")
        return name

    def create_playlist(self, name: str) -> dict:
        name = self._clean_name(name)

        def add(items):
            p = {"id": hashlib.sha1(f"{name}|{time.time()}".encode()).hexdigest()[:10], "name": name, "items": [],
                 "created": _dt.datetime.now().isoformat(timespec="seconds")}
            items.append(p)
            return p
        return self._change_playlists(add)

    def update_playlist(self, playlist_id: str, name: Optional[str] = None, items: Optional[list] = None) -> dict:
        """Rename, and/or set the whole order (that is how the page reorders and removes)."""
        name = self._clean_name(name) if name is not None else None
        if items is not None:
            if any(not self._exists(i) for i in items):
                raise ValueError("That song is not in the library.")
            items = list(dict.fromkeys(items))  # each song once

        def change(lists):
            for p in lists:
                if p.get("id") == playlist_id:
                    if name is not None:
                        p["name"] = name
                    if items is not None:
                        p["items"] = items
                    return p
            raise KeyError(playlist_id)
        self._change_playlists(change)
        return self.playlist(playlist_id)

    def add_to_playlist(self, playlist_id: str, entry_ids: list) -> dict:
        if any(not self._exists(i) for i in entry_ids):
            raise ValueError("That song is not in the library.")

        def add(lists):
            for p in lists:
                if p.get("id") == playlist_id:
                    p["items"] = list(dict.fromkeys(list(p.get("items", [])) + list(entry_ids)))
                    return p
            raise KeyError(playlist_id)
        self._change_playlists(add)
        return self.playlist(playlist_id)

    def delete_playlist(self, playlist_id: str) -> None:
        def drop(lists):
            left = [p for p in lists if p.get("id") != playlist_id]
            if len(left) == len(lists):
                raise KeyError(playlist_id)
            lists[:] = left
        self._change_playlists(drop)

    def export_playlist(self, playlist_id: str, zip_path: str) -> str:
        """A zip with the songs as MP3 ("01 Name.mp3") and a playlist.m3u8 next to them: plays anywhere, can be
        shared. Returns the playlist name."""
        p = self.playlist(playlist_id)
        lines = ["#EXTM3U"]
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as z:  # mp3 is compressed already
            for n, entry_id in enumerate(p["items"], 1):
                meta = self.get(entry_id)
                name = f"{n:02d} {safe_name(meta.get('title') or 'song')}.mp3"
                z.write(self.mp3_path(entry_id), name)
                lines += [f"#EXTINF:{round(meta.get('duration') or 0)},{meta.get('title') or 'song'}", name]
            z.writestr("playlist.m3u8", "\n".join(lines) + "\n")
        return p["name"]

    # ---------------------------------------------------------------- importing your own audio (M4b)
    def import_file(self, path: str, original_name: str, sha: Optional[str] = None, extra: Optional[dict] = None) -> dict:
        """Any audio file ffmpeg can read becomes a library song (FLAC, like everything else), so Remix and Cover can
        use it. The file on the PC is never touched: this works on a copy.

        Once per file (16 Dec: a song dropped in Cover or Remix used to be gone after closing, now it is kept
        here): the same content again gives the song that is already there, with "existing": True. sha = the first
        16 hex of the SHA-1 of the file, the same as store_source's id, so both routes recognise each other.
        extra: more meta for a new song only (M10: the active project)."""
        sha = sha or file_sha(path)
        for m in self.list():
            if m.get("source_sha") == sha:
                return dict(m, existing=True)
        title = clean_name(os.path.splitext(os.path.basename(original_name))[0])[:MAX_TITLE] or "Imported"
        return self.add_audio(path, original_name, dict(extra or {}, mode="import", title=title,
                                                        source_name=os.path.basename(original_name), source_sha=sha,
                                                        style="", lyrics="", genre="", instrumental=False))

    def add_audio(self, path: str, original_name: str, meta: dict) -> dict:
        """Any audio file ffmpeg can read as a new song (FLAC, like everything else), with this meta. The file itself
        is not touched. Used by import_file and by importing a project (M10)."""
        check_audio_name(original_name)
        check_size(path, original_name)
        folder_tmp = os.path.join(self.root, f"_import_{hashlib.sha1(path.encode()).hexdigest()[:8]}_"
                                             f"{threading.get_ident()}.flac")
        try:
            _to_audio(path, folder_tmp, "-c:a", "flac")
            check_seconds(sf.info(folder_tmp).duration, original_name)
        except subprocess.CalledProcessError as e:
            if os.path.exists(folder_tmp):
                os.remove(folder_tmp)
            raise ValueError(f"{original_name}: not an audio file ffmpeg can read "
                             f"({(e.stderr or b'').decode('utf-8', 'replace').strip()[-160:]})")
        except ValueError:
            if os.path.exists(folder_tmp):
                os.remove(folder_tmp)
            raise
        return self.add(folder_tmp, meta)

    def original(self, entry_id: str) -> Optional[dict]:
        """The song a cover or remix was made from, as a library song (M5, "Compare with the original"). Covers and
        remixes from before 16 Dec point at an upload in _sources, not at a library song (18 covers on the test PC): that
        upload is then kept as Imported, once (import_file knows its content again). None = not made from a song, or
        the song is gone. KeyError = unknown entry."""
        meta = self.get(entry_id)
        s = meta.get("remix") or meta.get("cover") or meta.get("edit")
        if not s:
            return None
        if s.get("entry_id") and self._exists(s["entry_id"]):
            return self.get(s["entry_id"])
        try:
            src = self.source(s.get("source_id") or "")
        except (KeyError, OSError, ValueError):
            return None
        if not os.path.isfile(src.get("path", "")):
            return None
        return self.import_file(src["path"], src.get("name") or s.get("source") or "Original", sha=s["source_id"])

    def delete_collection(self, collection_id: str) -> None:
        with self._lock:
            items = self.collections()
            left = [c for c in items if c.get("id") != collection_id]
            if len(left) == len(items):
                raise KeyError(collection_id)
            self._write_collections(left)

    def delete(self, entry_id: str, attempts: int = 15, wait: float = 0.2) -> None:
        """Move to _trash, so a mistake can be undone by moving the folder back.

        A plain rename, never a copy. shutil.move fell back to copy-then-delete when Windows refused the rename
        because the player still had the audio open: the song stayed in the library AND a full copy landed in
        _trash, and the next try nested it as _trash/<id>/<id> (reproduced 6 Dec). The server lets go of the file
        as soon as the browser closes the stream, so we retry for a few seconds and otherwise raise InUseError."""
        src = self.path(entry_id)
        with self._lock:
            dst = os.path.join(self.trash, entry_id)
            n = 2
            while os.path.exists(dst):  # left over from an earlier failed delete: never move INTO it
                dst = os.path.join(self.trash, f"{entry_id}-{n}")
                n += 1
            for i in range(max(1, attempts)):
                try:
                    os.rename(src, dst)
                    storage.mark_deleted(dst)  # M9a: the trash shows when
                    return
                except PermissionError:
                    if i == attempts - 1:
                        raise InUseError(entry_id)
                    time.sleep(wait)

    # ---------------------------------------------------------------- downloads
    def mp3_path(self, entry_id: str) -> str:
        """The song as MP3, made once and kept. Final review B6 (19 Dec): two requests at once (a double-clicked
        Download, or a playlist and a project export) ran two ffmpegs on one temp file; one failed, and the kept MP3
        could be broken for good. Now one at a time per song, each with a temp file of its own."""
        folder = self.path(entry_id)
        mp3 = os.path.join(folder, "audio.mp3")
        with self._song_lock(entry_id):
            if not os.path.isfile(mp3):
                tmp = f"{mp3}.{uuid.uuid4().hex[:8]}.tmp.mp3"
                try:
                    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", os.path.join(folder, "audio.flac"),
                                    "-codec:a", "libmp3lame", "-b:a", "320k", tmp], check=True, capture_output=True)
                    os.replace(tmp, mp3)
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
        return mp3

    # ---------------------------------------------------------------- remix sources
    def store_source(self, filename: str, data: bytes) -> dict:
        """Copy an uploaded file into _sources and make sure the engine can read it (wav if needed)."""
        fd, tmp = tempfile.mkstemp(prefix="_upload_", suffix=".part", dir=self.sources)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            return self.store_source_file(filename, tmp)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def store_source_file(self, filename: str, path: str) -> dict:
        """store_source for a file on disk (the server streams an upload to one, B1). The file is moved into _sources,
        or left where it is when the same content is there already; the caller removes what is left."""
        check_audio_name(filename)
        check_size(path, filename)
        digest = file_sha(path)
        ext = os.path.splitext(filename)[1].lower()
        raw = os.path.join(self.sources, digest + ext)
        if not os.path.isfile(raw):
            part = f"{raw}.{uuid.uuid4().hex[:8]}.part"  # B6: two uploads at once each write their own file
            try:
                shutil.copyfile(path, part)
                os.replace(part, raw)
            finally:
                if os.path.exists(part):
                    os.remove(part)
        readable = raw
        try:
            info = sf.info(raw)
        except Exception:
            readable = os.path.join(self.sources, digest + ".wav")
            if not os.path.isfile(readable):
                part = f"{readable}.{uuid.uuid4().hex[:8]}.part.wav"
                try:
                    _to_audio(raw, part)
                    os.replace(part, readable)
                finally:
                    if os.path.exists(part):
                        os.remove(part)
            info = sf.info(readable)
        try:
            check_seconds(info.duration, filename)
        except ValueError:
            for f in {raw, readable}:
                if os.path.exists(f):
                    os.remove(f)
            raise
        meta = {"source_id": digest, "name": os.path.basename(filename), "path": readable,
                "duration": round(info.duration, 2), "peaks": peaks(readable)}
        with open(os.path.join(self.sources, digest + ".json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        return meta

    def source(self, source_id: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{16}", source_id or ""):
            raise KeyError(source_id)
        with open(os.path.join(self.sources, source_id + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def cut(self, path: str, start: Optional[float], end: Optional[float]) -> str:
        """A trimmed copy for remixing only part of a song. Returns the input path when nothing is trimmed."""
        info = sf.info(path)
        start = max(0.0, float(start or 0.0))
        end = min(info.duration, float(end)) if end else info.duration
        if start <= 0.01 and end >= info.duration - 0.01:
            return path
        if end - start < 5:
            raise ValueError("the part to remix must be at least 5 seconds")
        data, sr = sf.read(path, dtype="float32", start=int(start * sr_of(path)), stop=int(end * sr_of(path)))
        digest = hashlib.sha1(f"{path}|{start:.2f}|{end:.2f}".encode()).hexdigest()[:16]
        dst = os.path.join(self.sources, f"cut_{digest}.wav")
        if not os.path.isfile(dst):
            sf.write(dst + ".tmp.wav", data, sr)
            os.replace(dst + ".tmp.wav", dst)
        return dst


def sr_of(path: str) -> int:
    return sf.info(path).samplerate


def file_sha(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def safe_name(text: str) -> str:
    """A file name that works on Windows, macOS and phones."""
    return re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", text)).strip(" .")[:80] or "song"
