"""LRC module L3 (21 Dec 2026): the lyric video of a song.

The page draws the video itself (WebGL2) and codes it on the graphics card (WebCodecs, H.264); this side keeps the
project, takes the video in parts while it is being made, and puts the song's sound under it with ffmpeg. Feedback,
21 Dec: "de module kan wel een tabblad worden dat dan het hele scherm in beslag neemt, dan kan je via de tabs terug naar je
library en kan een lrc project blijven open staan".

- The project (lyricvideo.json, next to the song): the look, the letters, the format and where you were. The page saves
  it by itself after every change. The timing itself stays in words.json (the editor, L2).
- The tabs (library/_lyricvideo_tabs.json): which projects are open, so a restart opens the same tabs again.
- The card (CardHold): a render uses the graphics card but is not a job in the line. While a job runs, a render waits;
  while a render runs, the line starts no new job. One render at a time. A page that stops reporting (closed in the
  middle of a render) lets go of the card after HOLD_SECONDS. A render that waits has the NEXT turn (CODE 3.4: it used
  to get the card only when the whole line was empty): the line starts no new job while it keeps asking.
- The video: H.264 in parts (a 4K song is hundreds of MB, the page never keeps it whole), then ffmpeg copies the video
  and adds the sound (AAC). It lands next to the song as video-<look>-<format>-<resolution>.mp4 (-2 … -9 when the old
  one was open somewhere and could not be replaced).
"""
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Callable, Optional

from . import fileutil

VERSION = 1
PROJECT_FILE = "lyricvideo.json"
TABS_FILE = "_lyricvideo_tabs.json"
PARTS_DIR = "_video_parts"
FORMATS = {"16:9": "16x9", "9:16": "9x16", "1:1": "1x1"}
RESOLUTIONS = ("1080p", "4k")
FPS = (24, 25, 30, 50, 60)
MAX_TABS = 12
MAX_POSITION = 60 * 60
HOLD_SECONDS = 20.0           # no part and no beat for this long: the render stopped (page closed)
RESERVE_SECONDS = 6.0         # a waiting render keeps the next turn this long after its last ask (the page asks every 2 s)
MAX_PART = 64 * 1024 ** 2     # the page sends 8 MB at a time
MAX_VIDEO = 6 * 1024 ** 3     # one video file at most; a bigger one is refused before it renders (check_size)
SIZE_MARGIN = 1.15            # the encoder can go over its target (Particle Words: 13.4 Mb/s measured for 12 = 1.12).
# Not more: an hour (the longest import) in 1080p at 12 Mb/s, 5.4 GB, must still pass, so "Choose 1080p" always helps.
MUX_TIMEOUT = 20 * 60
MIN_FREE_MB = 500             # SEC L7: free disk space a render needs at least (the parts + the MP4 while ffmpeg runs)
GUESS_FREE_MB = 1024          # the same when the page sends no guess of the video's size
DEFAULTS = {"look": "plain", "font": "", "format": "16:9", "resolution": "1080p", "made_with": True, "position": 0.0}
# \Z, not $: "$" also matches before a final line break ("plain\n" was saved as the look, SEC L3)
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}\Z")
# "-2" … "-9": a render saved next to an old video that was open somewhere (CODE 2.2, see mux)
VIDEO_RE = re.compile(r"^video-([a-z0-9][a-z0-9-]{0,39})-(16x9|9x16|1x1)-(1080p|4k)(?:-([2-9]))?\.mp4\Z")
MAX_COPY = 9
_FORMAT_OF = {v: k for k, v in FORMATS.items()}


# ---------------------------------------------------------------- the project
def clean_project(data: dict) -> dict:
    """What a project may hold: known keys with valid values; anything else is dropped, a bad value is the default."""
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULTS)
    for key in ("look", "font"):
        v = data.get(key)
        if isinstance(v, str) and (v == "" and key == "font" or _NAME.match(v)):
            out[key] = v
    if data.get("format") in FORMATS:
        out["format"] = data["format"]
    if data.get("resolution") in RESOLUTIONS:
        out["resolution"] = data["resolution"]
    if isinstance(data.get("made_with"), bool):
        out["made_with"] = data["made_with"]
    try:
        out["position"] = round(min(MAX_POSITION, max(0.0, float(data.get("position") or 0))), 2)
    except (TypeError, ValueError):
        pass
    out["v"] = VERSION
    return out


def load_project(folder: str) -> dict:
    """The song's project, or the defaults when it has none yet (it is only written once something changes)."""
    try:
        with open(os.path.join(folder, PROJECT_FILE), encoding="utf-8") as f:
            return clean_project(json.load(f))
    except (OSError, ValueError):
        return clean_project({})


def save_project(folder: str, data: dict) -> dict:
    project = clean_project(data)
    project["saved"] = _dt.datetime.now().isoformat(timespec="seconds")
    fileutil.write_json(os.path.join(folder, PROJECT_FILE), project)
    return project


# ---------------------------------------------------------------- the open tabs
def load_tabs(root: str, exists: Callable[[str], bool]) -> dict:
    """The projects that were open, without songs that are gone since (deleted, or in another library)."""
    try:
        with open(os.path.join(root, TABS_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    seen, open_ = set(), []
    for x in data.get("open") or []:
        if isinstance(x, str) and x not in seen and exists(x):
            seen.add(x)
            open_.append(x)
    active = data.get("active") if data.get("active") in seen else ""
    return {"open": open_[:MAX_TABS], "active": active}


def save_tabs(root: str, open_: list, active: str) -> dict:
    open_ = [x for i, x in enumerate(open_) if isinstance(x, str) and x not in open_[:i]][:MAX_TABS]
    tabs = {"open": open_, "active": active if active in open_ else ""}
    fileutil.write_json(os.path.join(root, TABS_FILE), tabs)
    return tabs


# ---------------------------------------------------------------- videos next to the song
def video_name(look: str, fmt: str, resolution: str) -> str:
    if not _NAME.match(look or "") or fmt not in FORMATS or resolution not in RESOLUTIONS:
        raise ValueError("Unknown look, format or resolution.")
    return f"video-{look}-{FORMATS[fmt]}-{resolution}.mp4"


def videos(folder: str) -> list:
    """The lyric videos of a song, newest first."""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        m = VIDEO_RE.match(name)
        if not m:
            continue
        try:
            st = os.stat(os.path.join(folder, name))
        except OSError:
            continue
        out.append({"file": name, "look": m.group(1), "format": _FORMAT_OF[m.group(2)], "resolution": m.group(3),
                    "bytes": st.st_size, "made": _dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "_t": st.st_mtime})
    out.sort(key=lambda v: v["_t"], reverse=True)
    for v in out:
        v.pop("_t")
    return out


def numbered(out: str, n: int) -> str:
    """video-plain-16x9-1080p.mp4 -> video-plain-16x9-1080p-2.mp4"""
    base, ext = os.path.splitext(out)
    return f"{base}-{n}{ext}"


def _next_to(tmp: str, out: str) -> str:
    """The finished video under the first free numbered name next to out. Never over another video."""
    for n in range(2, MAX_COPY + 1):
        alt = numbered(out, n)
        if not os.path.exists(alt):
            os.replace(tmp, alt)
            return alt
    raise RuntimeError("The old video is open somewhere, and there are 8 copies of it already. Close the video "
                       "(a player, a download) and render again.")


def mux(ffmpeg: str, h264: str, audio: str, out: str, fps: int, seconds: float) -> str:
    """Raw H.264 (no timestamps: genpts + -r give them) + the song's sound -> an MP4 that starts at once (faststart).
    The video is copied, not coded again; the sound becomes AAC. Written next to the old one and swapped in at the end,
    so a failed mux never leaves half a video under the real name. Returns the path it was saved under: out, or (CODE
    2.2) a numbered name next to it when the old video is open somewhere (a player, a download, a virus scanner).
    Windows then refuses to replace it, and a finished render of 20 minutes is never thrown away for that."""
    tmp = f"{out}.{uuid.uuid4().hex[:8]}.tmp.mp4"
    try:
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-protocol_whitelist", "file",
                        "-fflags", "+genpts", "-r", str(fps), "-f", "h264", "-i", h264, "-i", audio,
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart", "-t", f"{seconds:.3f}", "-f", "mp4", tmp],
                       check=True, capture_output=True, timeout=MUX_TIMEOUT)
        try:
            fileutil.replace(tmp, out)  # tries again for 2 s first
        except PermissionError:
            out = _next_to(tmp, out)
        return out
    except subprocess.CalledProcessError as e:
        err = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError("ffmpeg could not put the sound under the video: " + (err[-1] if err else str(e)))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _gb(mb: float) -> str:
    gb = mb / 1024
    return f"{gb:.1f}".rstrip("0").rstrip(".") if gb < 10 else str(round(gb))


def check_size(mb: Optional[int]) -> None:
    """Review 22 Dec (1.1.1): MAX_VIDEO was only checked while the parts came in, so a long song in 4K (an imported
    mix: from about 21 min at 40 Mb/s, 33 min at 26 Mb/s) failed after minutes of rendering. Now the page's guess (mb,
    in MB) is checked before it starts, with room for the encoder going over its target. ValueError with the way out:
    1080p is about a third of the size."""
    if mb is None:
        return
    if mb * 1e6 * SIZE_MARGIN > MAX_VIDEO:
        raise ValueError(f"This video would be about {_gb(mb * 1e6 / 1024 ** 2)} GB: too large for one file. "
                         "Choose 1080p (about a third of the size).")


def check_space(folder: str, mb: Optional[int] = None, usage: Optional[Callable] = None) -> None:
    """SEC L7: is there room for this video? While ffmpeg runs, the parts and the MP4 are both on the disk, so twice the
    page's guess (mb), at least MIN_FREE_MB; without a guess GUESS_FREE_MB. ValueError, in plain words, when not."""
    need = max(2 * mb, MIN_FREE_MB) if mb is not None else GUESS_FREE_MB
    free = (usage or shutil.disk_usage)(folder).free / 1024 ** 2
    if free < need:
        raise ValueError(f"Not enough free disk space for this video: it needs about {_gb(need)} GB, "
                         f"{_gb(free)} GB is free.")


# ---------------------------------------------------------------- the graphics card
class CardHold:
    """Who may use the card: the job line, or one lyric video render. Shares the line's lock, so a job cannot start
    between "no job runs" and "the render has the card"."""

    def __init__(self, runner, root: str, ttl: float = HOLD_SECONDS, clock: Callable[[], float] = time.time,
                 reserve: float = RESERVE_SECONDS):
        self.runner = runner
        self.parts_root = os.path.join(root, PARTS_DIR)
        self.ttl = ttl
        self.clock = clock
        self.reserve = reserve
        self.render: Optional[dict] = None
        self.waiting: Optional[dict] = None  # the render that was told to wait: it has the next turn while it asks
        self._write = threading.Lock()  # one part at a time

    def clean(self) -> None:
        """At the start: parts of renders that never finished."""
        shutil.rmtree(self.parts_root, ignore_errors=True)

    def _path(self, r: dict) -> str:
        return os.path.join(self.parts_root, f"{r['id']}.h264")

    def _drop(self) -> None:
        r, self.render = self.render, None
        if r:
            try:
                os.remove(self._path(r))
            except OSError:
                pass

    def _expire(self) -> None:
        if self.render and self.clock() - self.render["beat"] > self.ttl:
            print(f"[music-lab] the lyric video of {self.render['entry']} stopped reporting: the card is free again",
                  flush=True)
            self._drop()

    def busy(self) -> Optional[dict]:
        """The render that holds the card, or None. The job line asks this before it starts a job."""
        with self.runner._lock:
            self._expire()
            return dict(self.render) if self.render else None

    def ask(self, entry_id: str, title: str) -> dict:
        """May this song's video render now? No: what it waits for ("job" or "video") and its title; the render then
        has the next turn (waiting) for as long as it keeps asking. A job that runs is never interrupted."""
        with self.runner._lock:
            self._expire()
            now = self.clock()
            if self.render:
                self.waiting = {"entry": entry_id, "title": title, "asked": now}
                return {"granted": False, "wait": "video", "title": self.render["title"], "entry": self.render["entry"]}
            running = [j for j in self.runner.jobs.values() if j.state == "running"]
            hold = getattr(self.runner, "install_hold", None)
            installing = hold() if hold is not None else None  # 1.2.1 (review C1): an install's test song
            if running or installing:
                self.waiting = {"entry": entry_id, "title": title, "asked": now}
                return {"granted": False, "wait": "job", "title": running[0].title if running else f"the {installing} install"}
            self.waiting = None
            self.render = {"id": uuid.uuid4().hex[:16], "entry": entry_id, "title": title, "started": now,
                           "beat": now, "parts": 0, "bytes": 0}
            return {"granted": True, "render": self.render["id"]}

    def reserved(self) -> Optional[dict]:
        """CODE 3.4: a render that was told to wait a moment ago has the next turn; the job line asks this before it
        starts a job. It lapses when the page stops asking (reserve seconds), so the line never waits for nothing."""
        with self.runner._lock:
            if self.waiting and self.clock() - self.waiting["asked"] > self.reserve:
                self.waiting = None
            return dict(self.waiting) if self.waiting else None

    def _current(self, render_id: str) -> dict:
        self._expire()
        if not self.render or self.render["id"] != render_id:
            raise KeyError(render_id)
        return self.render

    def beat(self, render_id: str) -> str:
        """The page is still rendering. Returns the song's id (the caller checks it is still there)."""
        with self.runner._lock:
            r = self._current(render_id)
            r["beat"] = self.clock()
            return r["entry"]

    def entry_of(self, render_id: str) -> str:
        """The song this render is for. KeyError: not the render that holds the card."""
        with self.runner._lock:
            return self._current(render_id)["entry"]

    def add_part(self, render_id: str, n: int, data: bytes) -> int:
        """Part n of the video (0, 1, 2… in order). Returns the bytes received so far."""
        if len(data) > MAX_PART:
            raise ValueError("A part of the video was too large.")
        with self._write:
            with self.runner._lock:
                r = self._current(render_id)
                if n != r["parts"]:
                    raise ValueError(f"Part {n} of the video came, part {r['parts']} was expected.")
                if r["bytes"] + len(data) > MAX_VIDEO:
                    raise ValueError("The video is too large.")
                r["beat"] = self.clock()
                path = self._path(r)
            os.makedirs(self.parts_root, exist_ok=True)
            with open(path, "ab" if n else "wb") as f:
                f.write(data)
            with self.runner._lock:
                r = self._current(render_id)
                r["parts"], r["bytes"], r["beat"] = n + 1, r["bytes"] + len(data), self.clock()
                return r["bytes"]

    def finish(self, render_id: str) -> tuple:
        """The page coded the last frame: the card is free. Returns (song id, path of the H.264); the caller muxes it
        and removes the file."""
        with self.runner._lock:
            r = self._current(render_id)
            self.render = None
        path = self._path(r)
        if not r["bytes"] or not os.path.isfile(path):
            raise ValueError("No video came in.")
        return r["entry"], path

    def cancel(self, render_id: str) -> None:
        with self.runner._lock:
            if self.render and self.render["id"] == render_id:
                self._drop()
