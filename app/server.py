"""Biniru Music Lab: a Suno-style page for the local ACE-Step 1.5 and YuE2. Only listens on 127.0.0.1; nothing leaves
the PC. Start-BiniruMusicLab.bat starts it through app/launcher.py (no window, an icon by the clock). By hand, from
the studio folder, with the Python of the ACE-Step install:

  <ACE-Step-1.5>\\venv_rocm\\Scripts\\python.exe -m app.server
"""
from . import rocm_env  # noqa: F401  (must come before torch/acestep)

import dataclasses
import datetime as _dt
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import uuid
from typing import List, Optional

import soundfile as sf
import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi import Request as HttpRequest
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.background import BackgroundTask

from . import (NAME, VERSION, audiotools, bench, community, cover, flash, hardware, loras, lyric_timing,
               lyric_video, models, projects, prompts, recipe, settings, sounds, storage, system)
from . import looks as looks_mod
from .backends import card_of
from .downloads import Downloads
from .flash_install import FlashInstall, license_text as flash_license_text
from .yue_install import YueInstall
from .engine import (DECODERS, PAGE_REMIX_METHODS, REMIX_METHODS, Engine, Request, TimingRequest,
                     wants_instrumental)
from .jobs import AskFirst, JobRunner
from . import library as libmod
from .library import MAX_TITLE, InUseError, Library, clean_name, safe_name
from .settings import SETTINGS

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
PORT = SETTINGS["port"]
LIBRARY_DIR = SETTINGS["library"]
# Own sounds (LoRA/LoKr) come from app/loras.py: the loras folder plus the "loras" list in your own settings.json.
DEFAULT_REMIX_METHOD = settings.env("REMIX_METHOD", "morph")

os.makedirs(SETTINGS["loras_dir"], exist_ok=True)  # so there is a folder to drop a LoRA/LoKr into
engine = Engine()
library = Library(LIBRARY_DIR)
prompt_store = prompts.Prompts(LIBRARY_DIR, seed=library.list)  # M6a: own prompts + history, next to the playlists
# M8a: what the card does. MUSICLAB_HARDWARE=off (the tests) = a monitor without sources: nothing is read.
monitor = hardware.Monitor(sources={}, background=False) if settings.env("HARDWARE") == "off" \
    else hardware.Monitor()
# Final review CODE 9 (19 Dec): putting the queue back in line rewrites _queue.json. At import, that also happened in a
# second studio started by hand, before main() found the port taken: a job the first studio had just finished could be
# written back and run again. Now main() does it, after the port check.
runner = JobRunner(engine, library, monitor=monitor, restore=False)
# LRC module L3: a lyric video renders in the page on the card; the line and the render wait for each other
card_hold = lyric_video.CardHold(runner, library.root)
runner.card_hold = card_hold
project_store = projects.Projects(LIBRARY_DIR, library)  # M10: projects; new jobs go into the active one
runner.stamp = project_store.stamp
downloads = Downloads()
sound_downloads = sounds.SoundDownloads(SETTINGS["loras_dir"])  # M12: one sound at a time, next to the models
yue2_install = YueInstall()  # 19 Dec: YuE2 + SheetSage2 installed from the page (install\install_yue2.py)
flash_install = FlashInstall()  # v1.2: ACE Music v1 Flash, the same way (install\install_flash.py)
# 1.2.1 (review C1): while an install runs, jobs and lyric videos wait (its last step is a test song on the card)
runner.install_hold = lambda: next((i.name for i in (flash_install, yue2_install) if i.running()), None)
app = FastAPI(title=NAME, docs_url=None, redoc_url=None, openapi_url=None)


def _card_free_for_install() -> None:
    """Before an install starts (1.2.1, review C1): nothing may make music on the card, and every model lets go of it,
    so the install's test song has the whole card (Flash assumes it does)."""
    running = [j for j in runner.jobs.values() if j.state == "running"]
    if running or card_hold.busy():
        what = f"“{running[0].title}”" if running else "a lyric video"
        raise HTTPException(409, f"The graphics card is making {what}. Start the install when it is ready: songs you "
                                 "add meanwhile wait until the install is done.")
    for b in runner.backends:
        b.release_gpu()

# Only the studio's own page may use the studio (final review, 19 Dec 2026). Without this, any website could:
# - point its own name at 127.0.0.1 (DNS rebinding) and then read and change everything, settings included;
# - post a plain form at Quit, Empty trash or a 20 GB download, which needs no rebinding at all.
# Four checks, in this order:
# 1. The Host must be 127.0.0.1 or localhost. That stops rebinding: the browser then sends the other site's name.
# 2. Every request that changes something carries the header X-Music-Lab: 1. Other sites cannot add it, because a
#    browser first asks the server for permission, and this server never gives it (no CORS).
# 3. If an Origin is sent, it must be this studio itself.
# 4. (1.2.1) /api/ only answers the studio's own page or the address bar: a browser says where a request comes from
#    (Sec-Fetch-Site). Without this, a picture or a link on another website could make the studio go online by itself
#    (search sounds on HuggingFace, fetch the community list) with a plain GET. No such header = not a browser (the
#    icon by the clock): that goes on as before.
# Every answer also says: never show this inside another site's frame, and never load scripts from elsewhere.
HOSTS = ("127.0.0.1", "localhost")
GUARD_HEADER = "x-music-lab"
FETCH_SITES = ("same-origin", "none")  # check 4: the page itself, or typed in the address bar
MAX_BODY = 4 * 1024 ** 3  # B2: no request is larger (an import of several files, each at most library.MAX_BYTES)
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
PAGE_HEADERS = [
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    # SEC L8: another website may not embed the studio's songs and videos (<video src="http://127.0.0.1:7870/…">) to
    # find out which exist and how long they are. The page itself is the same origin, so it is not affected.
    (b"cross-origin-resource-policy", b"same-origin"),
    # 'unsafe-inline' for styles: the page sets a few style="" attributes from code (colours, widths).
    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 b"img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
                                 b"object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
]


def _refuse(why: str):
    return JSONResponse({"detail": f"{NAME} refused this request: {why}"}, status_code=403)


class Guard:
    """The three checks above, as plain ASGI (a BaseHTTPMiddleware would hold up streamed audio)."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        head = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = head.get("host", "")
        if host.rsplit(":", 1)[0].lower() not in HOSTS:
            return await _refuse("it did not come from this PC's own address "
                                 f"(open http://127.0.0.1:{PORT} instead).")(scope, receive, send)
        if scope.get("path", "").startswith("/api/") and head.get("sec-fetch-site", "none").lower() not in FETCH_SITES:
            return await _refuse("it came from another website.")(scope, receive, send)
        if scope["method"] not in SAFE_METHODS:
            if head.get(GUARD_HEADER) != "1":
                return await _refuse("it did not come from the studio's own page.")(scope, receive, send)
            origin = head.get("origin")
            if origin is not None and origin.lower() != f"http://{host.lower()}":
                return await _refuse("it came from another website.")(scope, receive, send)
            if "transfer-encoding" in head:
                # 1.0.1: a body sent in chunks has no Content-Length, so the check below read "0" and let any size
                # through. The page and the icon always send the size: a request without it is refused.
                return await JSONResponse({"detail": "The request did not say its size (Content-Length)."},
                                          status_code=411)(scope, receive, send)
            size = head.get("content-length", "0")
            if not size.isdigit() or int(size) > MAX_BODY:
                return await JSONResponse({"detail": f"That is too much at once (more than {MAX_BODY // 1024 ** 3} GB)."},
                                          status_code=413)(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + PAGE_HEADERS
            await send(message)

        await self.inner(scope, receive, send_with_headers)


app.add_middleware(Guard)


def _load_models():
    """Load the first installed music model. None installed (a fresh install): load nothing, so ACE-Step does not start
    a ~10 GB download by itself; the page opens the Models panel instead."""
    try:
        first = next((d.key for d in models.DITS if models.dit_available(d.key)), None)
        if first:
            engine.use_profile(first, "official")
        else:
            print("[music-lab] no ACE-Step model installed yet: open Models & settings in the page", flush=True)
    except Exception as e:
        traceback.print_exc()
        runner.loading_error = str(e)
    finally:
        runner.startup_done = True


# ---------------------------------------------------------------- request bodies
# ACE-Step picks a random seed up to 2**32 - 1 itself; the limit was 2**31 - 2, so "Use this recipe" failed for
# about half the songs (final review A4, 19 Dec). Consecutive seeds go round past the top: see _seed_plus.
SEED_MAX = 2**32 - 1


def _seed_plus(seed: int, i: int) -> int:
    return (seed + i) % (SEED_MAX + 1)


class Common(BaseModel):
    style: str = Field("", max_length=4000)
    lyrics: str = Field("", max_length=4096)
    instrumental: bool = False
    bpm: Optional[int] = Field(None, ge=30, le=300)
    keyscale: str = Field("", max_length=24)
    seed: Optional[int] = Field(None, ge=0, le=SEED_MAX)
    batch: int = Field(1, ge=1, le=20)  # M2: this many jobs in a row, each with the next seeds
    lokr: Optional[str] = None
    lokr_scale: float = Field(1.0, ge=0.0, le=1.0)
    profile: str = "standard"
    decoder: str = "official"
    variant_of: Optional[str] = Field(None, max_length=40)  # M5: made with "More like this" from that song
    title: str = Field("", max_length=200)  # 18 Dec: a name typed before making it ("" = from the style)


class CreateBody(Common):
    duration: Optional[float] = Field(None, ge=10, le=600)  # the longest of all models; create() checks the chosen one
    use_lm: bool = True
    rewrite_style: bool = False
    versions: int = Field(2, ge=1, le=2)


class RemixBody(Common):
    source_id: Optional[str] = None
    entry_id: Optional[str] = None
    start: Optional[float] = Field(None, ge=0)
    end: Optional[float] = Field(None, ge=0)
    keep: float = Field(0.5, ge=0.0, le=1.0)
    method: Optional[str] = None
    source_caption: str = Field("", max_length=1000)
    versions: int = Field(2, ge=1, le=2)  # 16 Dec: batch 2 gave 4 songs (2 per job, not choosable); now it is


class BudgetBody(BaseModel):
    style: str = Field("", max_length=4000)
    bpm: Optional[int] = None
    keyscale: str = ""
    duration: Optional[float] = None


class FavBody(BaseModel):
    favorite: bool


def _lokr_path(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    found = loras.by_key(key)
    if found is None:
        raise HTTPException(400, f"That sound ({key}) is not in the loras folder or settings.json any more.")
    return found["path"]


def _check_model(b: "Common", mode: str):
    """The chosen model must be installed and able to do this mode. Returns its card."""
    card = card_of(runner.backends, b.profile)
    if card is None or not card.available:
        if not any(c.available for be in runner.backends for c in be.cards()):  # A5: before the starter pack
            raise HTTPException(400, "No music model is installed yet. Models & settings › Models: download the "
                                     "starter pack first.")
        raise HTTPException(400, f"The model {b.profile} is not installed. Choose another one in the Model list.")
    m = card.modes.get(mode)
    if m is None or not m.ok:
        raise HTTPException(400, (m.why if m else "") or f"{card.label} cannot do that.")
    if card.backend == "ace":
        if b.decoder not in DECODERS:
            raise HTTPException(400, f"unknown decoder {b.decoder}")
        sound = loras.by_key(b.lokr) if b.lokr else None
        if sound and card.family not in sound["fits"]:
            fams = {"2b": "Standard", "xl": "XL"}
            raise HTTPException(400, f"The sound {sound['label']} was made for the "
                                     f"{' / '.join(fams.get(f, f.upper()) for f in sound['fits'])} models and does not "
                                     f"fit {card.label}.")
    return card


def _common_meta(b: Common) -> dict:
    return dict({"style": b.style, "lyrics": b.lyrics, "instrumental": b.instrumental, "bpm": b.bpm,
                 "keyscale": b.keyscale, "lokr": b.lokr, "lokr_scale": b.lokr_scale,
                 "profile": b.profile, "decoder": b.decoder}, **_variant(b))


def _sound_style(b: "Common") -> tuple:
    """(what the music model reads, what the library keeps, the trigger word). A sound's trigger word always goes in
    front, never twice, and can not be forgotten or deleted in the form (16 Dec). The library keeps the style
    without it, so title and genre are not "roti-t3kn0" any more."""
    sound = loras.by_key(b.lokr) if b.lokr else None
    trigger = (sound or {}).get("trigger")
    clean = loras.without_trigger(b.style, trigger)
    return loras.with_trigger(clean, trigger), clean, trigger


def _variant(b) -> dict:
    """variant_of (M5), and the title typed in the form (18 Dec: "er is nog geen manier om je tracks voor
    generatie een naam te geven?"). Without a title the job makes one from the style, as before."""
    out = {"variant_of": b.variant_of} if b.variant_of else {}
    title = re.sub(r"\s+", " ", getattr(b, "title", "") or "").strip()[:MAX_TITLE]
    if title:
        out["title"] = title
    return out


def _remember(style: str, mode: str, profile: str) -> None:
    """M6a: the style of a job that went into the line goes into the history. A bonus: never stops the job."""
    try:
        prompt_store.remember(style, mode, profile)
    except Exception as e:
        print(f"[music-lab] could not keep the style in the history: {e}", flush=True)


def _model_labels() -> dict:
    return dict({d.key: d.label for d in models.DITS}, yue2="YuE2", flash="ACE Music v1 Flash")


def _flash_view() -> dict:
    """What the page needs about Flash: installed or not, the install button, and ACE Music's credit (their licence
    and permission: "ACE Music" linked to acemusic.ai where music is made, and on the about page)."""
    return {"available": flash.available(), "home": flash.FLASH_HOME, "max_seconds": flash.MAX_SECONDS,
            "install": flash_install.view(), "credit": flash.CREDIT, "credit_url": flash.CREDIT_URL}


# ---------------------------------------------------------------- routes
@app.get("/api/status")
def status():
    # "ready" = the studio takes jobs. It used to be engine.ready, which turns False after every YuE2 job (the ACE
    # models leave the card), so the page said "Loading models…" while nothing was loading.
    return {"ready": runner.startup_done, "loading_error": runner.loading_error, "jobs": runner.active(),
            "lokr": [{"key": x["key"], "label": x["label"], "fits": x["fits"], "model": x.get("model"),
                      "trigger": x.get("trigger")} for x in loras.find()],
            "models": [c.public() for b in runner.backends for c in b.cards() if c.available],
            "ace_installed": models.starter_ok(), "downloading": downloads.running(),
            # every model's name, also of models not installed (any more): the library still shows them (M4a)
            "model_labels": _model_labels(),
            "model": engine.profile, "decoders": [k for k in DECODERS if k == "official" or models.installed(k)],
            "remix_methods": list(PAGE_REMIX_METHODS), "remix_method": DEFAULT_REMIX_METHOD,
            "cover": {"available": cover.available(), "max_seconds": cover.MAX_SECONDS, "home": cover.YUE_HOME,
                      "install": yue2_install.view(),
                      "presets": [{"key": k, "id": f"yue2:{k}", "label": label, "style": s}
                                  for k, label, s in cover.PRESETS]},
            "flash": _flash_view()}


# ---------------------------------------------------------------- the studio itself (M11): quit, restart, log, update
SUPERVISED = settings.env("SUPERVISED") == "1"  # started by app/launcher.py (the icon by the clock): Restart works
LOG_FILE = settings.env("LOG")  # where app/launcher.py writes everything the studio prints
BOOT = uuid.uuid4().hex[:8]  # new at every start: the page sees that a restart is done
EXIT = {"code": None}
_server = None  # the uvicorn server (main)
LOG_MAX = 200_000  # bytes of the log the page gets: the end, where the trouble is


def _code_stamp() -> float:
    """The newest change to the studio's own Python files. The page files come fresh from disk at every load, the
    Python code only at a start: newer than at the start = updated while it ran, a restart is needed."""
    newest = 0.0
    for folder, _dirs, files in os.walk(HERE):
        for f in files:
            if f.endswith(".py"):
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(folder, f)))
                except OSError:
                    pass
    return newest


CODE_STAMP = _code_stamp()


@app.get("/api/studio")
def studio_info():
    return {"name": NAME, "version": VERSION, "boot": BOOT, "supervised": SUPERVISED,
            "updated": _code_stamp() > CODE_STAMP + 1, "log": bool(LOG_FILE) and os.path.isfile(LOG_FILE)}


def _exit_soon(code: int) -> None:
    """Answer the page first, then stop. main() leaves with this code; app/launcher.py reads it (0 Quit, 3 Restart)."""
    EXIT["code"] = code
    runner.closing()  # a song that is being made starts again next time, and this does not count as a crash

    def later():
        time.sleep(0.4)
        if _server is not None:
            _server.should_exit = True
        time.sleep(10)  # a request that does not end may not keep the studio alive
        os._exit(code)

    threading.Thread(target=later, name="exit", daemon=True).start()


@app.post("/api/studio/quit")
def studio_quit():
    _exit_soon(0)
    return {"ok": True}


@app.post("/api/studio/restart")
def studio_restart():
    if not SUPERVISED:
        raise HTTPException(409, "Restart only works when the studio was started with Start-BiniruMusicLab.bat. "
                                 "Close it and start it again.")
    _exit_soon(3)
    return {"ok": True}


@app.get("/api/studio/log")
def studio_log():
    if not LOG_FILE or not os.path.isfile(LOG_FILE):
        raise HTTPException(404, "There is no log: the studio was not started with Start-BiniruMusicLab.bat.")
    with open(LOG_FILE, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - LOG_MAX))
        text = f.read().decode("utf-8", "replace")
    if size > LOG_MAX:
        text = "… (the older lines are left out)\n" + text.split("\n", 1)[-1]
    return {"text": re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)}  # colour codes some libraries print


@app.post("/api/studio/log/folder")
def studio_log_folder():
    if not LOG_FILE or not os.path.isfile(LOG_FILE):
        raise HTTPException(404, "There is no log: the studio was not started with Start-BiniruMusicLab.bat.")
    os.startfile(os.path.dirname(LOG_FILE))
    return {"ok": True}


# ---------------------------------------------------------------- models, system check, settings (M3)
@app.get("/api/models")
def models_list():
    view = downloads.view()
    return {"items": [dict(i, download=view.get(i["key"])) for i in models.status()],
            "checkpoints": models.CHECKPOINTS, "loras": loras.find(), "loras_dir": SETTINGS["loras_dir"],
            "sound_downloads": sound_downloads.view(), "yue2_install": yue2_install.view(), "flash": _flash_view()}


@app.get("/api/flash/license")
def flash_license():
    """ACE Music's Community License with its Acceptable Use Policy, shown in full before Install (their condition 3:
    users accept both before they download the weights)."""
    text = flash_license_text()
    if not text:
        raise HTTPException(404, "The licence text is missing from the install folder.")
    # url: the text shown (the weights' revision); latest: the newest one (1.2.1: ACE Music may revise the AUP, §5.1)
    return {"text": text, "url": f"https://huggingface.co/{flash.HF_REPO}/blob/{flash.HF_REVISION}/LICENSE",
            "latest": f"https://huggingface.co/{flash.HF_REPO}/blob/main/LICENSE"}


@app.post("/api/flash/install")
def flash_install_start():
    """ACE Music v1 Flash (v1.2): about 12 GB, in the engine folder. The page shows the licence and the Acceptable
    Use Policy first; the weights come from ACE Music's own Hugging Face page."""
    if not flash_install.running():
        _card_free_for_install()
    try:
        return flash_install.start()
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/flash/install/stop")
def flash_install_stop():
    return flash_install.stop()


@app.post("/api/yue2/install")
def yue2_install_start():
    """YuE2 + SheetSage2 (19 Dec): about 15 GB, in the engine folder. The page shows the licence first."""
    if not yue2_install.running():
        _card_free_for_install()
    try:
        return yue2_install.start()
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/yue2/install/stop")
def yue2_install_stop():
    return yue2_install.stop()


@app.post("/api/models/{key}/download")
def model_download(key: str):
    try:
        return downloads.start(key)
    except KeyError:
        raise HTTPException(404, "unknown model")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/models/{key}/stop")
def model_download_stop(key: str):
    try:
        return downloads.stop(key)
    except KeyError:
        raise HTTPException(404, "no download of that model")


# ---------------------------------------------------------------- M12: sounds (LoRA / LoKr) from HuggingFace
HF_DOWN = "Could not reach HuggingFace. Is the internet on?"


class SoundBody(BaseModel):
    repo: str = Field(..., max_length=200)


@app.get("/api/sounds/search")
def sounds_search(q: str = "", all: bool = False, refresh: bool = False):
    """Only on a click: asks huggingface.co for the repos that mention ACE-Step (metadata, nothing is downloaded)."""
    try:
        return sounds.search(q[:200], with_unlicensed=all, force=refresh,
                             have=sounds.downloaded(SETTINGS["loras_dir"]))
    except Exception as e:  # no connection, a timeout, an answer that is not what we expect
        print(f"[music-lab] sound search failed: {e}", flush=True)
        raise HTTPException(502, HF_DOWN)


@app.get("/api/sounds/plan")
def sounds_plan(repo: str):
    """What a download would take, before it starts: reads the repo's file list and its small files only."""
    try:
        return sounds.make_plan(repo, SETTINGS["loras_dir"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        print(f"[music-lab] sound plan for {repo} failed: {e}", flush=True)
        raise HTTPException(502, HF_DOWN)


@app.post("/api/sounds/download")
def sounds_download(b: SoundBody):
    try:
        return sound_downloads.start(b.repo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        print(f"[music-lab] sound download {b.repo} could not start: {e}", flush=True)
        raise HTTPException(502, HF_DOWN)


@app.post("/api/sounds/stop")
def sounds_stop(b: SoundBody):
    try:
        return sound_downloads.stop(b.repo)
    except KeyError:
        raise HTTPException(404, "no download of that sound")


@app.get("/api/system")
def system_check():
    return system.check()


# ---------------------------------------------------------------- storage (M9a)
@app.get("/api/storage")
def storage_view():
    """What the studio keeps on the disk: songs, MP3 copies, trash, uploads, melody readings, models, free space,
    and songs that are the very same audio."""
    return storage.overview(library, runner.scores_root, models.MODELS_ROOT)


@app.post("/api/storage/trash/{name}/restore")
def storage_restore(name: str):
    try:
        return storage.restore(library, name)
    except KeyError:
        raise HTTPException(404, "not in the trash")
    except (FileExistsError, ValueError) as e:
        raise HTTPException(409, str(e))


@app.post("/api/storage/trash/empty")
def storage_empty_trash():
    return storage.empty_trash(library)


@app.post("/api/storage/mp3/remove")
def storage_remove_mp3():
    return storage.remove_mp3_copies(library)


@app.post("/api/storage/uploads/clean")
def storage_clean_uploads():
    if runner.active():  # a job in the line may be about to read an upload
        raise HTTPException(409, "Wait until no job is waiting or running.")
    return storage.remove_unused_uploads(library)


# ---------------------------------------------------------------- hardware (M8a)
# A model that fills the card takes what is free, so its measured peak follows what other programs left over. Without
# some room the warning would come on as soon as the desktop takes 0.1 GB more than last time.
FIT_TOLERANCE_GB = 0.5


_versions = {}  # read once: the panel asks every second and the ACE-Step version is a git call


def _system_extra() -> dict:
    if not _versions:
        _versions["ACE-Step 1.5"] = system._ace_version(SETTINGS["ace_root"]) or None
    return dict(_versions, YuE2="installed" if cover.available() else "not installed",
                **{"ACE Music v1 Flash": "installed" if flash.available() else "not installed"})


def _last_measured_job() -> dict:
    r = bench.last(LIBRARY_DIR)
    return {k: r.get(k) for k in ("model", "mode", "seconds", "audio_s", "versions", "cold", "steps", "hw", "at")} \
        if r else {}


@app.get("/api/hardware")
def hardware_view(full: bool = False):
    """The card now (the header chip asks every few seconds). full = also the last 3 minutes, the text for "Copy
    system info" and the last measured job (the panel)."""
    monitor.wake()
    out = {"info": monitor.info(), "sources": monitor.sources(), "live": monitor.latest() or monitor.tick(),
           "vram": monitor.vram()}
    if full:
        out.update(history=monitor.history(), last_job=_last_measured_job(),
                   text=hardware.system_text(out["info"], out["sources"], _system_extra()))
    return out


def _estimate_gb(model: str) -> Optional[float]:
    """The catalog's own estimate ("about 15 GB"), only to say that a card is too small for a model never run."""
    d = models.DIT_BY_KEY.get(model)
    item = models.ITEMS.get(d.item) if d else None
    m = re.search(r"(\d+(?:\.\d+)?)\s*GB", item.vram if item else "")
    return float(m.group(1)) if m else None


# ---------------------------------------------------------------- benchmark (M8b)
def _bench_models() -> list:
    """The installed models that can Create: those the benchmark can run."""
    return [c for b in runner.backends for c in b.cards()
            if c.available and c.modes.get("create") is not None and c.modes["create"].ok]


def _bench_request(card):
    """The benchmark's fixed job (bench.PRESET) for one model, the way Create would send it."""
    p = bench.PRESET
    if card.backend == "yue2":
        return cover.SongRequest(style=cover.build_style(p["style"], p["bpm"]), lyrics=p["lyrics"], seeds=[p["seed"]],
                                 duration=cover.song_length_guess(p["lyrics"], runner.timing.rates["yue2:line_s"]))
    if card.backend == "flash":
        return flash.FlashRequest(caption=p["style"], lyrics=p["lyrics"], seeds=[p["seed"]], duration=p["duration"],
                                  bpm=p["bpm"], keyscale=p["keyscale"], expected=float(p["duration"]))
    return Request(mode="create", style=p["style"], lyrics=p["lyrics"], instrumental=False, duration=p["duration"],
                   bpm=p["bpm"], keyscale=p["keyscale"], seed=p["seed"], versions=p["versions"], use_lm=True,
                   rewrite_style=False, lokr=None, lokr_scale=1.0, profile=card.key, decoder="official",
                   time_lyrics=False)  # L1: the scores stay comparable with those from before the lyric timing


def _older_jobs(measured: set) -> list:
    """Songs from before the measuring (M8a), per job: only their generation time is known."""
    jobs = {}
    for e in library.list():
        if e.get("hw") or e.get("batch") in measured or not e.get("gen_seconds") or not e.get("duration"):
            continue
        if e.get("mode") not in ("create", "remix", "cover"):
            continue
        j = jobs.setdefault(e.get("batch") or e["id"], {"model": e.get("profile"), "mode": e.get("mode"), "gens": [],
                                                        "audio_s": 0.0})
        j["gens"].append(float(e["gen_seconds"]))
        j["audio_s"] += float(e["duration"])
    by_key = {b.key: b for b in runner.backends}
    out = []
    for j in jobs.values():
        card = card_of(runner.backends, j["model"])
        backend = by_key.get(card.backend) if card else None
        gen = backend.generation_seconds(j["gens"]) if backend else max(j["gens"])
        out.append({"model": j["model"], "mode": j["mode"], "gen_s": gen, "audio_s": j["audio_s"]})
    return out


@app.get("/api/bench")
def bench_view():
    rows = bench.rows(LIBRARY_DIR)
    order = {c.key: i for i, c in enumerate(c for b in runner.backends for c in b.cards())}
    summary = sorted(bench.summary(rows, _older_jobs({r.get("job") for r in rows})),
                     key=lambda g: (order.get(g["model"], 99), ("create", "remix", "cover").index(g["mode"])
                                    if g["mode"] in ("create", "remix", "cover") else 9))
    rates = runner.timing.rates
    offer = []
    for c in _bench_models():
        req = _bench_request(c)
        plan = sum(runner.backend_for(req).plan(req, rates).values())
        loaded = c.backend == "ace" and engine.ready and engine.profile == c.key
        offer.append({"key": c.key, "label": c.label, "backend": c.backend,
                      "estimate_s": round(plan + (0 if loaded or c.backend != "ace" else rates.get("load_s", 45))),
                      # with several runs only the first one loads: the page adds run_s per extra run
                      "run_s": round(plan)})
    labels = {c.key: c.label for b in runner.backends for c in b.cards()}
    warmup_s = 0
    in_process = {b.key for b in runner.backends if not b.loads_every_job}
    first = next((c for c in _bench_models() if c.backend in in_process), None)
    if not runner.warmed and first is not None:  # what the warm-up adds (only a model in this process warms it)
        req = dataclasses.replace(_bench_request(first), duration=bench.WARMUP_SECONDS)
        warmup_s = round(sum(runner.backend_for(req).plan(req, rates).values()))
    return {"preset": bench.PRESET, "models": offer, "summary": summary, "run": bench.latest_run(rows),
            "labels": labels, "system": monitor.info(), "warmup_s": warmup_s}


class BenchBody(BaseModel):
    models: List[str] = Field(..., min_length=1, max_length=12)
    # Measured runs per model (review 17 Dec): 2 = the average with its spread, both kept; 1 = quick.
    runs: int = Field(2, ge=1, le=3)


def _warmup_model(keys: list, cards: dict) -> Optional[str]:
    """The model to warm up with, or None: the studio already made something since its start, or every chosen model
    starts a process of its own (YuE2 warms up inside its own job, which is what every YuE2 job costs anyway)."""
    if runner.warmed:
        return None
    in_process = {b.key for b in runner.backends if not b.loads_every_job}
    return next((k for k in keys if cards[k].backend in in_process), None)


@app.post("/api/bench/run")
def bench_run(b: BenchBody):
    """One benchmark job per chosen model, in the normal line (Stop works). The model that is on the card now goes
    first (one load less), YuE2 last (it frees the card for itself; ACE would have to load again after it)."""
    cards = {c.key: c for c in _bench_models()}
    unknown = [k for k in b.models if k not in cards]
    if unknown:
        raise HTTPException(400, f"Not installed or cannot Create: {', '.join(unknown)}")
    keys = list(dict.fromkeys(b.models))
    keys.sort(key=lambda k: (0 if engine.profile == k else 2 if cards[k].backend in ("yue2", "flash") else 1))
    run = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    jobs = []
    warm = _warmup_model(keys, cards)
    if warm:  # a studio that made nothing yet: a short job first, not counted (bench.WARMUP_SECONDS)
        c = cards[warm]
        jobs.append(runner.submit(dataclasses.replace(_bench_request(c), duration=bench.WARMUP_SECONDS),
                                  {"mode": "create", "profile": warm, "decoder": "official",
                                   "style": bench.PRESET["style"], "title": "Benchmark · warming up (not counted)",
                                   "benchmark": {"run": run, "version": bench.PRESET["version"], "warmup": True}}))
    for k in keys:
        c = cards[k]
        for i in range(1, b.runs + 1):  # one model's runs after each other: it stays loaded, the 2nd run is warm
            meta = {"mode": "create", "profile": k, "decoder": "official", "style": bench.PRESET["style"],
                    "title": f"Benchmark · {c.label}" + (f" ({i} of {b.runs})" if b.runs > 1 else ""),
                    "benchmark": {"run": run, "version": bench.PRESET["version"], "duration": bench.PRESET["duration"],
                                  "runs": b.runs, "i": i}}
            jobs.append(runner.submit(_bench_request(c), meta))
    return {"run": run, "jobs": [j.id for j in jobs], "order": keys, "runs": b.runs}


@app.get("/api/hardware/fit")
def hardware_fit(model: str, mode: str = "create"):
    """Before a job: what this model needed here before (measured), what is free now, and who holds the rest."""
    v = monitor.vram()
    need = bench.vram_need(LIBRARY_DIR, model, mode)
    out = {"model": model, "mode": mode, "need": need, "total_gb": v["total_gb"], "others_gb": v["others_gb"],
           "others": v["others"][:5], "free_gb": None, "fits": None}
    if v["total_gb"] is None:
        return out
    if v["others_gb"] is not None:
        out["free_gb"] = round(v["total_gb"] - v["others_gb"], 1)
    if need and out["free_gb"] is not None:
        out["fits"] = need["gb"] <= out["free_gb"] + FIT_TOLERANCE_GB
    elif not need:
        est = _estimate_gb(model)
        if est is not None and est > v["total_gb"] + FIT_TOLERANCE_GB:  # never measured, but the card is too small
            out.update(need={"gb": est, "jobs": 0, "how": "estimate"}, fits=False)
    return out


class SettingsBody(BaseModel):
    ace_root: Optional[str] = None
    yue_home: Optional[str] = None
    models_root: Optional[str] = None
    loras_dir: Optional[str] = None
    library: Optional[str] = None


@app.get("/api/settings")
def settings_get():
    saved = {**{k: settings.DEFAULTS[k] for k in settings.EDITABLE}, **settings.file_values()}
    return {"paths": [{"key": k, "now": SETTINGS[k], "saved": saved.get(k), "default": settings.DEFAULTS[k],
                       "exists": os.path.isdir(saved.get(k) or ""), "locked": k in settings.overridden()}
                      for k in settings.EDITABLE],
            "file": settings.FILE}


PATH_NAMES = {"ace_root": "ACE-Step 1.5 folder", "yue_home": "YuE2 folder", "models_root": "Models folder",
              "loras_dir": "Own sounds folder", "library": "Library"}  # as the Settings page calls them


@app.post("/api/settings")
def settings_save(b: SettingsBody):
    try:
        settings.save({k: v for k, v in b.model_dump().items() if v})
    except ValueError as e:  # A2: nothing was saved
        why = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
        raise HTTPException(400, "Not saved. " + " ".join(f"{PATH_NAMES.get(k, k)}: {v}" for k, v in why.items()))
    return dict(settings_get(), restart=True)


@app.post("/api/budget")
def budget(b: BudgetBody):
    try:
        return dict(engine.style_budget(b.style, b.bpm, b.keyscale, b.duration), ready=True)
    except RuntimeError:  # models still loading, or a model switch is under way
        return {"ready": False}


@app.post("/api/create")
def create(b: CreateBody):
    if not b.style.strip() and not (b.lyrics.strip() and not b.instrumental):
        raise HTTPException(400, "Write a style or some lyrics first.")
    card = _check_model(b, "create")
    longest = card.modes["create"].max_seconds  # U7 (1.2.1): Flash makes 10 minutes, ACE-Step 8
    if b.duration and longest and b.duration > longest:
        raise HTTPException(400, f"{card.label} makes songs of at most {longest // 60} minutes. Make the length "
                                 f"shorter, or switch Length to Auto.")
    if card.backend == "yue2":
        return _create_yue2(b)
    if card.backend == "flash":
        return _create_flash(b)
    rewrite = b.use_lm and b.rewrite_style  # rewriting is a songwriter step: without it, it never happened
    b.instrumental = wants_instrumental("create", b.instrumental, b.lyrics)  # so the library shows it too
    model_style, style, trigger = _sound_style(b)
    req = Request(mode="create", style=model_style, lyrics=b.lyrics, instrumental=b.instrumental,
                  duration=b.duration, bpm=b.bpm, keyscale=b.keyscale, seed=b.seed, versions=b.versions,
                  use_lm=b.use_lm, rewrite_style=rewrite, lokr=_lokr_path(b.lokr), lokr_scale=b.lokr_scale,
                  profile=b.profile, decoder=b.decoder)
    meta = dict(_common_meta(b), style=style, mode="create", duration_req=b.duration, use_lm=b.use_lm,
                rewrite_style=rewrite, **({"trigger": trigger} if trigger else {}))
    jobs = [runner.submit(dataclasses.replace(req, seed=s), meta) for s in _batch_seeds(b.seed, b.batch, b.versions)]
    _remember(style, "create", b.profile)
    return _queued(jobs)


def _batch_seeds(seed: Optional[int], batch: int, per_job: int) -> list:
    """The first seed of every job of a batch (M2: "make 5 for the night"). One job: as before, so no seed = a
    random one per version. Several: one start and then consecutive seeds, so every job is different and each one can
    be made again with its own seed."""
    if batch <= 1:
        return [seed]
    first = seed if seed is not None else random.randint(0, SEED_MAX)
    return [_seed_plus(first, i * per_job) for i in range(batch)]


def _queued(jobs: list) -> dict:
    """What a make-route answers: the first job as before, plus the ids of the whole batch."""
    return dict(jobs[0].public(), batch=[j.id for j in jobs])


def _create_yue2(b: CreateBody):
    """A new song with YuE2: it writes melody and chords to the lyrics itself. It needs words to sing."""
    if b.instrumental or not cover.lyric_lines(b.lyrics):
        raise HTTPException(400, "YuE2 needs lyrics to sing. For music without singing, choose an ACE-Step model.")
    if not b.style.strip():
        raise HTTPException(400, "Choose a style or write one first.")
    style = cover.build_style(b.style, b.bpm)
    guess = cover.song_length_guess(b.lyrics, runner.timing.rates["yue2:line_s"])
    meta = dict({"mode": "create", "style": style, "lyrics": b.lyrics, "instrumental": False, "bpm": b.bpm,
                 "keyscale": "", "profile": "yue2", "decoder": "official"}, **_variant(b))
    jobs = []
    for first in _batch_seeds(b.seed, b.batch, b.versions):
        first = first if first is not None else random.randint(0, 2**31 - 3)  # YuE2 always gets a seed from us
        req = cover.SongRequest(style=style, lyrics=b.lyrics, seeds=[_seed_plus(first, i) for i in range(b.versions)],
                                duration=guess)
        jobs.append(runner.submit(req, meta))
    _remember(b.style, "create", "yue2")  # what was typed, without the BPM the server adds
    return _queued(jobs)


def _flash_request(b: CreateBody, seeds: list) -> flash.FlashRequest:
    """The form as ACE Music v1 Flash reads it: the style is its description (a BPM in the form goes in as its own
    setting, not into the text), empty lyrics or Instrumental = an instrumental song, no length = Flash decides."""
    lyrics = "" if b.instrumental else b.lyrics
    return flash.FlashRequest(caption=b.style.strip(), lyrics=lyrics, seeds=seeds, duration=b.duration, bpm=b.bpm,
                              keyscale=b.keyscale.strip(),
                              expected=flash.expected_seconds(b.duration, lyrics, runner.timing.rates["flash:line_s"]))


def _create_flash(b: CreateBody):
    """A new song with ACE Music v1 Flash (v1.2). It needs a description: it writes its plan from it."""
    if not b.style.strip():
        raise HTTPException(400, "ACE Music Flash needs a style: describe the genre, instruments, voice and mood.")
    b.instrumental = wants_instrumental("create", b.instrumental, b.lyrics)
    if len(b.style.strip()) + len("" if b.instrumental else b.lyrics) > 4096:  # Flash's own limit (validate_options)
        raise HTTPException(400, "Style and lyrics together are too long for ACE Music Flash (4,096 characters).")
    meta = dict({"mode": "create", "style": b.style.strip(), "lyrics": "" if b.instrumental else b.lyrics,
                 "instrumental": b.instrumental, "bpm": b.bpm, "keyscale": b.keyscale.strip(),
                 "duration_req": b.duration, "profile": "flash", "decoder": "official"}, **_variant(b))
    jobs = []
    for first in _batch_seeds(b.seed, b.batch, b.versions):
        first = first if first is not None else random.randint(0, 2**31 - 3)  # Flash always gets a seed from us
        jobs.append(runner.submit(_flash_request(b, [_seed_plus(first, i) for i in range(b.versions)]), meta))
    _remember(b.style, "create", "flash")
    return _queued(jobs)


def _save_upload(f: UploadFile, suffix: str = ".part") -> str:
    """An upload as a temp file in the library folder, refused above library.MAX_BYTES. Final review B1: the upload
    routes were async and ran ffmpeg, hashes and zips on the server's only event loop, so progress, the player and
    every other request stood still during an import. They are plain functions now: FastAPI runs them in a thread."""
    fd, tmp = tempfile.mkstemp(prefix="_upload_", suffix=suffix, dir=library.root)
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := f.file.read(1 << 20):
                size += len(chunk)
                if size > libmod.MAX_BYTES:
                    raise ValueError(f"{f.filename or 'That file'}: larger than {libmod.MAX_BYTES // 1024 ** 2} MB.")
                out.write(chunk)
    except BaseException:
        os.remove(tmp)
        raise
    return tmp


@app.post("/api/source")
def upload_source(file: UploadFile = File(...)):
    try:
        tmp = _save_upload(file)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        if not os.path.getsize(tmp):
            raise HTTPException(400, "empty file")
        src = library.store_source_file(file.filename or "upload", tmp)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read that audio file: {e}")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    # Also kept in the library as "Imported", once per file (16 Dec: dropped in Cover or Remix it used to be
    # gone after closing). The page then uses that library song as the source, so it is still there after a restart.
    try:
        kept = library.import_file(src["path"], file.filename or "upload", sha=src["source_id"],
                                   extra=project_store.stamp())  # M10: a new one goes into the active project
        src.update(entry_id=kept["id"], title=kept["title"], existing=bool(kept.get("existing")))
    except Exception as e:  # keeping it is a bonus: the source works without it
        print(f"[music-lab] could not keep the upload in the library: {e}", flush=True)
    return src


def _source(source_id: Optional[str], entry_id: Optional[str], what: str) -> tuple:
    """(audio path, name) of an uploaded song or a library entry."""
    if entry_id:
        try:
            return library.audio_path(entry_id), library.get(entry_id).get("title", "")
        except KeyError:
            raise HTTPException(404, "that song is not in the library")
    if source_id:
        try:
            s = library.source(source_id)
        except (KeyError, OSError):
            raise HTTPException(404, "upload the song again")
        return s["path"], s["name"]
    raise HTTPException(400, f"Choose a song to {what} first.")


@app.post("/api/remix")
def remix(b: RemixBody):
    _check_model(b, "remix")  # first: "YuE2 cannot remix" says more than "choose a song"
    src_path, src_name = _source(b.source_id, b.entry_id, "remix")
    method = b.method or DEFAULT_REMIX_METHOD
    if method not in REMIX_METHODS:
        raise HTTPException(400, f"unknown remix method {method}")
    try:
        cut = library.cut(src_path, b.start, b.end)
    except ValueError as e:
        raise HTTPException(400, str(e))
    model_style, style, trigger = _sound_style(b)
    req = Request(mode="remix", style=model_style, lyrics=b.lyrics, instrumental=b.instrumental, bpm=b.bpm,
                  keyscale=b.keyscale, seed=b.seed, versions=b.versions, source_path=cut, remix_method=method, keep=b.keep,
                  source_caption=b.source_caption, lokr=_lokr_path(b.lokr), lokr_scale=b.lokr_scale,
                  profile=b.profile, decoder=b.decoder)
    meta = dict(_common_meta(b), style=style, **({"trigger": trigger} if trigger else {}),
                mode="remix", remix={"source": src_name, "source_id": b.source_id,
                                                      "entry_id": b.entry_id, "start": b.start, "end": b.end,
                                                      "keep": b.keep, "method": method,
                                                      "source_caption": b.source_caption})  # M5: for the recipe
    jobs = [runner.submit(dataclasses.replace(req, seed=s), meta) for s in _batch_seeds(b.seed, b.batch, req.versions)]
    _remember(style, "remix", b.profile)
    return _queued(jobs)


class ReadBody(BaseModel):
    source_id: Optional[str] = None
    entry_id: Optional[str] = None
    start: Optional[float] = Field(None, ge=0)
    end: Optional[float] = Field(None, ge=0)


class FitBody(BaseModel):
    score_id: str
    lyrics: str = Field("", max_length=8000)


class CoverBody(BaseModel):
    score_id: str
    style: str = Field("", max_length=1000)
    lyrics: str = Field("", max_length=8000)
    keep_chords: bool = False
    seed: Optional[int] = Field(None, ge=0, le=SEED_MAX)
    versions: int = Field(1, ge=1, le=2)
    batch: int = Field(1, ge=1, le=20)
    source_id: Optional[str] = None   # only kept in the library, for "Reuse prompt"
    entry_id: Optional[str] = None
    start: Optional[float] = None
    end: Optional[float] = None
    variant_of: Optional[str] = Field(None, max_length=40)  # M5: made with "More like this" from that song
    title: str = Field("", max_length=200)  # 18 Dec: a name typed before making it ("" = "<the song> · cover")


def _cover_ready() -> None:
    if not cover.available():
        raise HTTPException(400, f"Covers need YuE2 and SheetSage2 in {cover.YUE_HOME}.")


def _melody_abc(score_id: str) -> tuple:
    try:
        info = cover.score_info(runner.scores_root, score_id)
        with open(cover.score_path(runner.scores_root, score_id, False), encoding="utf-8") as f:
            return info, f.read()
    except (KeyError, OSError):
        raise HTTPException(404, "Read the song first.")


@app.post("/api/cover/read")
def cover_read(b: ReadBody):
    """The song's score: straight away when it was read before, otherwise a job (minutes, on the CPU)."""
    _cover_ready()
    src_path, src_name = _source(b.source_id, b.entry_id, "cover")
    try:
        cut = library.cut(src_path, b.start, b.end)
    except ValueError as e:
        raise HTTPException(400, str(e))
    duration = sf.info(cut).duration
    if duration > cover.MAX_SECONDS + 0.5:
        raise HTTPException(400, f"YuE2 sings at most {cover.MAX_SECONDS // 60} minutes. "
                                 "Choose a part with From and To.")
    if cover.is_read(cut, runner.scores_root):
        return {"score": cover.read_song(cut, runner.scores_root, src_name, duration)}
    return {"job": runner.submit(cover.ReadRequest(cut, src_name, duration), {"title": src_name}).public()}


@app.post("/api/cover/fit")
def cover_fit(b: FitBody):
    _info, abc = _melody_abc(b.score_id)
    return {"lyrics": cover.fit_lyrics(abc, b.lyrics)}


@app.post("/api/cover")
def cover_make(b: CoverBody):
    _cover_ready()
    info, abc = _melody_abc(b.score_id)
    if not b.style.strip():
        raise HTTPException(400, "Choose a style or write one first.")
    if not cover.lyrics_fit_score(abc, b.lyrics):
        raise HTTPException(400, "The lyrics do not follow the parts of the song yet. "
                                 "Press \"Fit lyrics to the song\" first.")
    style = cover.build_style(b.style, info.get("bpm"))
    name = os.path.splitext(info.get("source") or "song")[0]
    meta = dict({"mode": "cover", "title": f"{clean_name(name)} · cover"[:60], "style": style, "lyrics": b.lyrics,
                 "instrumental": not cover.lyric_lines(b.lyrics), "profile": "yue2", "decoder": "official",
                 "cover": {"source": info.get("source"), "score_id": b.score_id, "keep_chords": b.keep_chords,
                           "bpm": info.get("bpm"), "key": info.get("key"), "source_id": b.source_id,
                           "entry_id": b.entry_id, "start": b.start, "end": b.end}}, **_variant(b))
    jobs = []
    for first in _batch_seeds(b.seed, b.batch, b.versions):
        first = first if first is not None else random.randint(0, 2**31 - 3)
        req = cover.CoverRequest(score_id=b.score_id, style=style, lyrics=b.lyrics, keep_chords=b.keep_chords,
                                 seeds=[_seed_plus(first, i) for i in range(b.versions)],
                                 duration=float(info.get("duration") or 0.0))
        jobs.append(runner.submit(req, meta))
    _remember(b.style, "cover", "yue2")
    return _queued(jobs)


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    j = runner.get(job_id)
    if not j:
        raise HTTPException(404, "unknown job")
    return j.public()


# ---------------------------------------------------------------- the line (M2)
@app.get("/api/queue")
def queue_list():
    return runner.queue_view()


@app.post("/api/jobs/{job_id}/stop")
def job_stop(job_id: str):
    try:
        return runner.stop(job_id).public()
    except KeyError:
        raise HTTPException(404, "unknown job")


@app.post("/api/jobs/{job_id}/retry")
def job_retry(job_id: str, replace_edited: bool = False):
    """CODE 3.5: 409 when a "Time the lyrics" would replace timing changed by hand since (the page asks, then sends
    replace_edited=true)."""
    try:
        return runner.retry(job_id, replace_edited=replace_edited).public()
    except KeyError:
        raise HTTPException(404, "unknown job")
    except AskFirst as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{job_id}/dismiss")
def job_dismiss(job_id: str):
    try:
        runner.dismiss(job_id)
    except KeyError:
        raise HTTPException(404, "unknown job")
    return {"ok": True}


@app.get("/api/library")
def library_list():
    return library.list()


@app.get("/api/library/{entry_id}/audio")
def library_audio(entry_id: str):
    try:
        return FileResponse(library.audio_path(entry_id), media_type="audio/flac")
    except KeyError:
        raise HTTPException(404, "not found")


class LyricsBody(BaseModel):
    source_id: Optional[str] = None
    entry_id: Optional[str] = None
    artist: str = Field("", max_length=200)   # typed by the user when the first guess was wrong
    title: str = Field("", max_length=200)


@app.post("/api/lyrics/find")
def lyrics_find(b: LyricsBody):
    """Find lyrics on LRCLIB (17 Dec: option A). Only on this click; only artist and title go out."""
    from . import lyrics
    name, path, duration = "", "", None
    try:
        if b.entry_id:
            m = library.get(b.entry_id)
            name, path, duration = m.get("source_name") or m.get("title") or "", library.audio_path(b.entry_id), \
                m.get("duration")
        elif b.source_id:
            s = library.source(b.source_id)
            name, path, duration = s.get("name") or "", s.get("path") or "", s.get("duration")
    except (KeyError, OSError, ValueError):
        raise HTTPException(404, "That song is not there any more.")
    artist, title = b.artist.strip(), b.title.strip()
    if not title:
        artist, title = lyrics.from_tags(path)
        if not title:
            artist, title = lyrics.from_name(name)
    try:
        out = lyrics.find(artist, title, duration)
    except (OSError, ValueError):  # no connection, a timeout, or an answer that is not the expected list
        raise HTTPException(502, "Could not reach lrclib.net. Is the internet on?")
    return dict(out, artist=artist, title=title)


@app.get("/api/source/{source_id}/audio")
def source_audio(source_id: str):
    """An upload that is only in _sources (remixes from before 16 Dec): to listen to the chosen part of it
    (17 Dec: "Listen to the selection")."""
    try:
        path = library.source(source_id)["path"]
    except (KeyError, OSError, ValueError):
        raise HTTPException(404, "not found")
    if not os.path.isfile(path):
        raise HTTPException(404, "not found")
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    return FileResponse(path, media_type=MEDIA.get(ext, "application/octet-stream"))


MEDIA = {"mp3": "audio/mpeg", "flac": "audio/flac", "wav": "audio/wav"}


def _file_name(meta: dict, extra: str = "") -> str:
    name = re.sub(r"[^\w\- ]+", "", meta.get("title", "song")).strip() or "song"
    return f"{name} v{meta.get('version', 1)}{extra}"


@app.get("/api/library/{entry_id}/download")
def library_download(entry_id: str, fmt: str = "mp3"):
    if fmt not in MEDIA:
        raise HTTPException(400, "fmt must be mp3, flac or wav")
    try:
        meta = library.get(entry_id)
        if fmt == "mp3":
            path = library.mp3_path(entry_id)
        elif fmt == "wav":  # M7: WAV is made when asked (and kept a short while in _render), not stored next to it
            src = library.audio_path(entry_id)
            deep = sf.info(src).subtype not in ("PCM_16", "PCM_S8", "PCM_U8")    # an imported 24-bit song stays 24-bit
            path, _ = audiotools.render(src, library.renders, fmt="wav24" if deep else "wav")
        else:
            path = library.audio_path(entry_id)
    except KeyError:
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type=MEDIA[fmt], filename=f"{_file_name(meta)}.{fmt}")


# ------------------------------------------------------------------ LRC module L1: when every word is sung
class TimingBody(BaseModel):
    lyrics: Optional[str] = Field(None, max_length=8000)  # for a song without lyrics of its own (an import)
    replace_edited: bool = False  # L2: timing again replaces what was changed by hand; the page asks first


def _timing_profile(meta: dict) -> str:
    """The ACE-Step model that listens when none is loaded: the song's own, else Standard, else any that is there.
    "" = no ACE-Step model is installed."""
    keys = [c.key for b in runner.backends if b.key == "ace" for c in b.cards() if c.available]
    for key in (meta.get("profile"), "standard", *keys):
        if key in keys:
            return key
    return ""


@app.post("/api/library/{entry_id}/timing")
def library_timing(entry_id: str, b: TimingBody):
    """"Time the lyrics": a job in the line that works out when every word is sung (words.json next to the song). New
    ACE-Step songs get it while they are made; this is for imports, YuE2 songs and songs from before."""
    try:
        meta = library.get(entry_id)
        audio = library.audio_path(entry_id)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    if meta.get("instrumental"):
        raise HTTPException(400, "This song has no singing: there are no lyrics to time.")
    own = (meta.get("lyrics") or "").strip()
    lyrics = (b.lyrics if b.lyrics is not None else own).strip()
    if not cover.lyric_lines(lyrics):
        raise HTTPException(400, "This song has no lyrics yet. Paste them, or find them on LRCLIB, and time them then.")
    profile = _timing_profile(meta)
    if not profile:
        raise HTTPException(400, "Timing the lyrics needs an ACE-Step model. Download the starter pack first "
                                 "(Models & settings).")
    with runner._lock:  # CODE 3.2: a job added by another request meanwhile changed the dict while it was read
        jobs = [(j, runner._work.get(j.id, (None,))[0]) for j in runner.jobs.values()]
    for j, req in jobs:  # pressed twice: the job that is already in line
        if j.kind == "timing" and j.state in ("queued", "running") and getattr(req, "entry_id", None) == entry_id:
            return _queued([j])
    if (meta.get("lyric_timing") or {}).get("edited") and not b.replace_edited:
        raise HTTPException(409, lyric_timing.EDITED_BY_HAND)
    if not own:  # an import: the pasted lyrics become the song's own
        library.remember(entry_id, "lyrics", lyrics)
    lm = meta.get("lm") or {}
    req = TimingRequest(entry_id=entry_id, audio_path=audio, lyrics=lyrics, title=meta.get("title", ""),
                        style=meta.get("style") or "", language=meta.get("language") or "",
                        bpm=meta.get("bpm") or _int_or_none(lm.get("bpm")), keyscale=meta.get("keyscale") or
                        str(lm.get("keyscale") or ""), timesignature=str(lm.get("timesignature") or ""),
                        duration=float(meta.get("duration") or 0), profile=profile, replace_edited=b.replace_edited)
    job = runner.submit(req, {"title": meta.get("title") or "Song", "mode": "timing", "entry": entry_id})
    return _queued([job])


def _int_or_none(v) -> Optional[int]:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


LYRIC_FILES = {"lrc": ("", "lrc"), "elrc": (" (per word)", "lrc"), "srt": ("", "srt"), "json": (" (words)", "json")}


@app.get("/api/library/{entry_id}/lyrics")
def library_lyrics(entry_id: str, fmt: str = "lrc"):
    """The timed lyrics as a file: LRC (per line), enhanced LRC (per word), SRT (subtitles) or the words as JSON."""
    if fmt not in LYRIC_FILES:
        raise HTTPException(400, "fmt must be lrc, elrc, srt or json")
    try:
        meta = library.get(entry_id)
        doc = library.words(entry_id)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    if not doc:
        raise HTTPException(404, "This song's lyrics are not timed yet (⋯ › Time the lyrics).")
    text = lyric_timing.render(doc, fmt, title=meta.get("title", ""))
    extra, ext = LYRIC_FILES[fmt]
    name = f"{_file_name(meta, extra)}.{ext}"
    media = lyric_timing.FORMATS[fmt][1] + "; charset=utf-8"
    return Response(text.encode("utf-8"), media_type=media,
                    headers={"Content-Disposition": f"attachment; filename*=utf-8''{urllib.parse.quote(name)}"})


# ------------------------------------------------------------------ LRC module L2: the timing editor
class WordsBody(BaseModel):
    times: List[List[float]] = Field(..., max_length=lyric_timing.MAX_WORDS)  # [start, end] per word, in order
    show_early: Optional[float] = Field(None, ge=0, le=lyric_timing.MAX_EARLY)
    # ALL the lines a person moved or tapped (CODE 1.3: a line not in it is not placed); not sent = left as they are
    placed: Optional[List[int]] = Field(None, max_length=lyric_timing.MAX_WORDS)
    made: Optional[str] = Field(None, max_length=40)  # CODE 1.2: the "made" of the timing the editor opened


def _words_of(entry_id: str) -> tuple:
    try:
        meta = library.get(entry_id)
        doc = library.words(entry_id)
        auto = lyric_timing.load_auto(library.path(entry_id)) is not None
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    if not doc:
        raise HTTPException(404, "This song's lyrics are not timed yet (⋯ › Time the lyrics).")
    return meta, doc, auto


@app.get("/api/library/{entry_id}/words")
def library_words(entry_id: str):
    """What the editor opens with: the timing, whether the model's own version is there to go back to, and the
    default for "Show words early"."""
    meta, doc, auto = _words_of(entry_id)
    return {"words": doc, "made": doc.get("made", ""), "auto": auto, "show_early_default": lyric_timing.SHOW_EARLY,
            "found_min": lyric_timing.FOUND, "duration": meta.get("duration"), "title": meta.get("title", "")}


@app.put("/api/library/{entry_id}/words")
def library_words_save(entry_id: str, b: WordsBody):
    """The editor saves by itself after every change: new times for the words (the words themselves stay). With made
    (CODE 1.2): 409 when the song was timed again since the editor opened it; the page then opens the new timing."""
    try:
        doc = library.edit_words(entry_id, b.times, b.show_early, b.placed, made=b.made)
    except lyric_timing.TimedAgain:
        raise HTTPException(409, lyric_timing.TIMED_AGAIN)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    except LookupError:
        raise HTTPException(404, "This song's lyrics are not timed yet (⋯ › Time the lyrics).")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"saved": doc["edited"], "summary": lyric_timing.summary(doc)}


@app.post("/api/library/{entry_id}/words/reset")
def library_words_reset(entry_id: str):
    """"Back to the model's timing": what the model found replaces the changes made by hand."""
    try:
        doc = library.reset_words(entry_id)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    except LookupError:
        raise HTTPException(404, "The model's own timing of this song is not there.")
    return {"words": doc}


PEAKS_PER_SECOND = 50  # one bar per 20 ms: enough to see where a word begins when zoomed in


@app.get("/api/library/{entry_id}/peaks")
def library_peaks(entry_id: str):
    """A finer waveform than the card's 600 bars, for the editor's timeline (a 4-minute song: 12,000 bars)."""
    try:
        meta = library.get(entry_id)
        path = library.audio_path(entry_id)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")
    dur = float(meta.get("duration") or sf.info(path).duration)
    bins = max(1, min(int(dur * PEAKS_PER_SECOND), libmod.MAX_SECONDS * PEAKS_PER_SECOND))
    return {"per_second": bins / max(dur, 1e-6), "peaks": libmod.peaks(path, bins)}


# ------------------------------------------------------------------ LRC module L3: the lyric video (app/lyric_video.py)
# The page draws and codes the video; here: the project of each song, the open tabs, the card, and ffmpeg at the end.
_video_lock = threading.Lock()  # one project or tabs file written at a time


def _song_folder(entry_id: str) -> tuple:
    try:
        return library.get(entry_id), library.path(entry_id)
    except KeyError:
        raise HTTPException(404, "That song is not there any more.")


def _exists(entry_id: str) -> bool:
    try:
        library.path(entry_id)
        return True
    except KeyError:
        return False


def _remember_videos(entry_id: str, folder: str) -> list:
    """The videos as the library list shows them (Download ▾), kept in meta so the list needs no folder scan."""
    vids = lyric_video.videos(folder)
    try:
        library.remember(entry_id, "videos", [{k: v[k] for k in ("file", "look", "format", "resolution")} for v in vids])
    except KeyError:
        pass
    return vids


class VideoProjectBody(BaseModel):
    look: Optional[str] = Field(None, max_length=40)
    font: Optional[str] = Field(None, max_length=40)
    format: Optional[str] = Field(None, max_length=8)
    resolution: Optional[str] = Field(None, max_length=8)
    made_with: Optional[bool] = None
    position: Optional[float] = Field(None, ge=0)


@app.get("/api/library/{entry_id}/lyricvideo")
def lyricvideo_get(entry_id: str):
    """What the Lyric Video tab opens with: the project as it was left, the videos made, and what the song has."""
    meta, folder = _song_folder(entry_id)
    return {"project": lyric_video.load_project(folder), "videos": lyric_video.videos(folder),
            "title": meta.get("title", ""), "duration": meta.get("duration"), "style": meta.get("style") or "",
            "timed": bool(meta.get("lyric_timing")), "instrumental": bool(meta.get("instrumental")),
            "has_lyrics": bool((meta.get("lyrics") or "").strip())}


@app.put("/api/library/{entry_id}/lyricvideo")
def lyricvideo_save(entry_id: str, b: VideoProjectBody):
    """The tab saves by itself after every change: only what was sent changes, the rest of the project stays."""
    _, folder = _song_folder(entry_id)
    with _video_lock:
        project = lyric_video.load_project(folder)
        project.update({k: v for k, v in b.model_dump().items() if v is not None})
        return lyric_video.save_project(folder, project)


class TabsBody(BaseModel):
    open: List[str] = Field([], max_length=lyric_video.MAX_TABS)
    active: str = Field("", max_length=40)


@app.get("/api/lyricvideo/tabs")
def lyricvideo_tabs():
    """The lyric video projects that were open: after a restart the studio opens the same tabs."""
    return lyric_video.load_tabs(library.root, _exists)


@app.put("/api/lyricvideo/tabs")
def lyricvideo_tabs_save(b: TabsBody):
    with _video_lock:
        return lyric_video.save_tabs(library.root, [x for x in b.open if _exists(x)], b.active)


class VideoAskBody(BaseModel):
    entry_id: str = Field(..., max_length=40)
    mb: Optional[int] = Field(None, ge=0, le=1024 ** 2)  # the page's guess of the video's size, in MB


@app.post("/api/video/ask")
def video_ask(b: VideoAskBody):
    """May this song's video render now? While a job runs (or another video renders) the answer is no, with what it
    waits for; the page asks again every few seconds. Yes = the card is held for this render until finish or cancel.
    400 when the disk has no room for it (SEC L7: a 4K render can be GBs of parts plus the MP4)."""
    meta, _ = _song_folder(b.entry_id)
    if not meta.get("lyric_timing"):
        raise HTTPException(400, "This song's lyrics are not timed yet (⋯ › Time the lyrics).")
    try:
        lyric_video.check_size(b.mb)  # 1.1.1: too large for one file → refused now, not after minutes of rendering
        lyric_video.check_space(library.root, b.mb)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return card_hold.ask(b.entry_id, meta.get("title") or "Song")


def _all_looks():
    out = looks_mod.load_all(looks_mod.folders(library.root), own=looks_mod.own_folder(library.root))
    came = community.installed(library.root)  # v1.2: which of your own looks you added from the community
    for lk in out.get("looks", []):
        if lk.get("own") and lk["key"] in came:
            lk["community"] = True
    return out


@app.get("/api/lyricvideo/looks")
def lyricvideo_looks():
    """L5: every look that passed the check (app/looks.py), its shaders inlined, and the ones that did not, with why.
    Read again on every call: a maker can change a look and see it without restarting the studio. L8: with your own
    looks (library/_looks), marked "own"."""
    return _all_looks()


@app.post("/api/lyricvideo/looks/import")
def lyricvideo_look_import(replace: bool = False, file: UploadFile = File(...)):
    """L8: "Add a look…": a look from a zip, checked like every look, into library/_looks. 409: your own look with the
    same name is there already (the page asks, then sends replace=true)."""
    tmp = None
    try:
        tmp = _save_upload(file, ".zip")
        look = looks_mod.import_zip(tmp, library.root, replace=replace)
        community.forget(library.root, look["key"])  # 1.2.1: a zip of your own is yours, not the community's
    except looks_mod.LookExists as e:
        raise HTTPException(409, str(e))
    except (looks_mod.LookError, ValueError) as e:
        raise HTTPException(400, str(e))
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
    return {"look": {"key": look["key"], "name": look["name"]}, **_all_looks()}


@app.delete("/api/lyricvideo/looks/{key}")
def lyricvideo_look_remove(key: str):
    """L8: remove one of your own looks (the studio's own cannot be removed)."""
    try:
        looks_mod.remove(library.root, key)
        community.forget(library.root, key)  # 1.2.1: a later look of your own with that name is not "community"
    except looks_mod.LookBusy as e:  # a file of it is open: nothing was changed (1.1.1)
        raise HTTPException(409, str(e))
    except (looks_mod.LookError, FileNotFoundError):
        raise HTTPException(404, "That is not one of your own looks.")
    return _all_looks()


@app.get("/api/lyricvideo/looks/{key}/zip")
def lyricvideo_look_zip(key: str):
    """L8: a look as a zip, to share it (any look, the studio's own too: a maker can start from one)."""
    try:
        data = looks_mod.export_zip(key, library.root)
    except FileNotFoundError:
        raise HTTPException(404, "There is no look with that name.")
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{key}.zip"'})


# ---------------------------------------------------------------- community looks (v1.2, docs/PLAN-COMMUNITY-LOOKS.md)
# Only on a click in the page: Browse asks GitHub for the list, Add fetches one zip (size and sha256 checked against the
# list, then the same import as "Add a look…"). Share makes a link to the repository's form (the browser does the rest)
# and looks in the list whether the look's folder or name is taken (the list Browse fetched, else it asks for it).
@app.get("/api/lyricvideo/community")
def community_list(refresh: bool = False):
    try:
        return community.listing(library.root, force=refresh)
    except community.CommunityError as e:
        raise HTTPException(502, str(e))


@app.get("/api/lyricvideo/community/{key}/preview")
def community_preview(key: str):
    try:
        data, kind = community.preview(key, library.root)
    except community.CommunityError as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type=kind, headers={"Cache-Control": "max-age=3600"})


@app.post("/api/lyricvideo/community/{key}")
def community_add(key: str, replace: bool = False):
    try:
        look = community.install(key, library.root, replace=replace)
    except looks_mod.LookExists as e:
        raise HTTPException(409, str(e))
    except (looks_mod.LookError, ValueError) as e:
        raise HTTPException(400, f"The community look does not pass the studio's check: {e}")
    except community.CommunityError as e:
        raise HTTPException(502, str(e))
    return {"look": {"key": look["key"], "name": look["name"]}, **_all_looks()}


@app.get("/api/lyricvideo/share/{key}")  # 1.2.1 (C13): not under community/{key}, so no name of a look collides
def community_share(key: str):
    """The form's link for one of your own looks (not the studio's, not one you added from the community)."""
    own = os.path.join(looks_mod.own_folder(library.root), key)
    if not looks_mod.KEY_RE.match(key or "") or not os.path.isdir(own):
        raise HTTPException(404, "Only a look of your own can be shared with the community.")
    if key in community.installed(library.root):
        raise HTTPException(400, "This look came from the community: it is in the gallery already.")
    try:
        look = looks_mod.check(own, key)
        return {"url": community.share_link(look), "zip": f"/api/lyricvideo/looks/{key}/zip", "repo": community.REPO_URL,
                "taken": community.name_taken(key, look["name"])}  # 23 Dec: a name that is taken, said before GitHub
    except (looks_mod.LookError, community.CommunityError) as e:
        raise HTTPException(400, str(e))


LOST_CARD = "This render lost the graphics card: the page did not report for a while. Render again."
SONG_GONE = "That song is not there any more."


def _song_gone(render_id: str, entry_id: str) -> None:
    """CODE 2.4: the song was deleted during its render. Stop now (404), not after minutes of coding and GBs of
    parts: the card is free again and what came in is thrown away."""
    if not _exists(entry_id):
        card_hold.cancel(render_id)
        raise HTTPException(404, SONG_GONE)


@app.post("/api/video/{render_id}/beat")
def video_beat(render_id: str):
    try:
        entry_id = card_hold.beat(render_id)
    except KeyError:
        raise HTTPException(404, LOST_CARD)
    _song_gone(render_id, entry_id)
    return {"ok": True}


@app.post("/api/video/{render_id}/part")
async def video_part(render_id: str, n: int, request: HttpRequest):
    """Part n of the video as raw H.264, in order, while it is being made (8 MB at a time)."""
    from starlette.concurrency import run_in_threadpool
    try:
        size = int(request.headers.get("content-length") or 0)
    except ValueError:
        size = 0
    if size > lyric_video.MAX_PART:  # SEC L7: refused before the body is read into memory (the Guard allows 4 GB)
        raise HTTPException(413, "A part of the video was too large.")
    try:
        entry_id = card_hold.entry_of(render_id)
    except KeyError:
        raise HTTPException(404, LOST_CARD)
    await run_in_threadpool(_song_gone, render_id, entry_id)
    data = await request.body()
    try:
        received = await run_in_threadpool(card_hold.add_part, render_id, n, data)
    except KeyError:
        raise HTTPException(404, LOST_CARD)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"received": received}


class VideoFinishBody(BaseModel):
    look: str = Field(..., max_length=40)
    format: str = Field(..., max_length=8)
    resolution: str = Field(..., max_length=8)
    fps: int
    frames: int = Field(..., gt=0)


@app.post("/api/video/{render_id}/finish")
def video_finish(render_id: str, b: VideoFinishBody):
    """The last frame is in: the card is free, ffmpeg puts the song's sound under the video, the MP4 goes next to the
    song (a video of the same look, format and resolution is replaced)."""
    if b.fps not in lyric_video.FPS:
        raise HTTPException(400, "Unknown frame rate.")
    try:
        name = lyric_video.video_name(b.look, b.format, b.resolution)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        entry_id, h264 = card_hold.finish(render_id)
    except KeyError:
        raise HTTPException(404, LOST_CARD)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        meta, folder = _song_folder(entry_id)
        seconds = min(b.frames / b.fps, float(meta.get("duration") or b.frames / b.fps))
        saved = os.path.basename(lyric_video.mux(libmod._ffmpeg(), h264, library.audio_path(entry_id),
                                                 os.path.join(folder, name), b.fps, seconds))
    finally:
        try:
            os.remove(h264)
        except OSError:
            pass
    vids = _remember_videos(entry_id, folder)
    out = {"video": next(v for v in vids if v["file"] == saved), "videos": vids}
    if saved != name:  # CODE 2.2: the old one could not be replaced; the new one is kept next to it
        out["note"] = "The old video was open somewhere, so this one is saved next to it."
    return out


@app.post("/api/video/{render_id}/cancel")
def video_cancel(render_id: str):
    """Stopped, or the page failed: what came in is thrown away and the card is free."""
    card_hold.cancel(render_id)
    return {"ok": True}


@app.get("/api/video/state")
def video_state():
    """The render that holds the card now (or none), for the tabs."""
    r = card_hold.busy()
    return {"render": {k: r[k] for k in ("entry", "title", "bytes")} if r else None}


def _video_path(entry_id: str, name: str) -> tuple:
    if not lyric_video.VIDEO_RE.match(name):
        raise HTTPException(404, "not found")
    meta, folder = _song_folder(entry_id)
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        raise HTTPException(404, "That video is not there any more.")
    return meta, folder, path


@app.get("/api/library/{entry_id}/video/{name}")
def library_video(entry_id: str, name: str, dl: bool = False):
    meta, _, path = _video_path(entry_id, name)
    if not dl:
        return FileResponse(path, media_type="video/mp4")
    v = lyric_video.VIDEO_RE.match(name)
    extra = f" (lyric video, {v.group(2)} {v.group(3)}{', ' + v.group(4) if v.group(4) else ''})"
    return FileResponse(path, media_type="video/mp4", filename=f"{_file_name(meta, extra)}.mp4")


@app.delete("/api/library/{entry_id}/video/{name}")
def library_video_delete(entry_id: str, name: str):
    _, folder, path = _video_path(entry_id, name)
    try:
        os.remove(path)
    except PermissionError:
        raise HTTPException(409, "This video is still playing somewhere. Stop it and delete again.")
    return {"videos": _remember_videos(entry_id, folder)}


# ------------------------------------------------------------------ M7: audio tools (measure, trim, fade, loudness)
class EditBody(BaseModel):
    """An edit of a song: the part to keep, fades and (optional) a loudness to bring it to."""
    start: float = Field(0.0, ge=0)
    end: Optional[float] = Field(None, gt=0)
    fade_in: float = Field(0.0, ge=0, le=30)
    fade_out: float = Field(0.0, ge=0, le=60)
    lufs: Optional[float] = Field(None, ge=-30, le=-5)
    fmt: str = "wav"


@app.get("/api/library/{entry_id}/analysis")
def library_analysis(entry_id: str):
    """Length, size, loudness, peak, tempo, key and silences. Measured once, then kept in the song's meta."""
    try:
        meta = library.get(entry_id)
        a = meta.get("analysis")
        if not a or a.get("v") != audiotools.ANALYSIS_VERSION:
            a = audiotools.analyse(library.audio_path(entry_id))
            library.remember(entry_id, "analysis", a)
    except KeyError:
        raise HTTPException(404, "not found")
    return a


def _render(entry_id: str, b: EditBody):
    if b.fmt not in audiotools.FORMATS:
        raise HTTPException(400, "fmt must be wav, wav24, flac or mp3")
    try:
        return audiotools.render(library.audio_path(entry_id), library.renders, b.start, b.end, b.fade_in, b.fade_out,
                                 b.lufs, b.fmt)
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/library/{entry_id}/render")
def library_render(entry_id: str, b: EditBody):
    """The edit as a file to listen to or export, without adding it to the library. Returns where to get it."""
    _, report = _render(entry_id, b)
    return {"url": f"/api/render/{report['file']}", "report": report}


@app.get("/api/render/{name}")
def render_file(name: str, dl: Optional[str] = None):
    if not re.fullmatch(r"[0-9a-f]{16}\.(wav|flac|mp3)", name):
        raise HTTPException(404, "not found")
    path = os.path.join(library.renders, name)
    if not os.path.isfile(path):
        raise HTTPException(404, "This edit is no longer kept: make it again.")
    ext = name.rsplit(".", 1)[1]
    if dl:
        try:
            meta = library.get(dl)
        except KeyError:
            raise HTTPException(404, "not found")
        return FileResponse(path, media_type=MEDIA[ext], filename=f"{_file_name(meta, ' (edit)')}.{ext}")
    return FileResponse(path, media_type=MEDIA[ext])


@app.post("/api/library/{entry_id}/edit")
def library_edit(entry_id: str, b: EditBody):
    """Save the edit as a new song (the original stays as it is)."""
    path, report = _render(entry_id, b.model_copy(update={"fmt": "flac"}))
    copy = os.path.join(library.renders, f"_new_{report['file']}")
    shutil.copyfile(path, copy)          # library.add takes the file; the cache keeps its own
    try:
        return library.add_edit(entry_id, copy, report)
    except KeyError:
        raise HTTPException(404, "not found")
    finally:
        if os.path.exists(copy):
            os.remove(copy)


@app.post("/api/library/{entry_id}/favorite")
def library_favorite(entry_id: str, b: FavBody):
    try:
        return library.set_favorite(entry_id, b.favorite)
    except KeyError:
        raise HTTPException(404, "not found")


class SongBody(BaseModel):
    """What a person can change on a song (M4a). Only the fields that are sent change."""
    title: Optional[str] = Field(None, max_length=200)
    rating: Optional[int] = Field(None, ge=0, le=5)
    tags: Optional[list] = None
    genre: Optional[str] = Field(None, max_length=100)
    favorite: Optional[bool] = None


@app.patch("/api/library/{entry_id}")
def library_update(entry_id: str, b: SongBody):
    try:
        return library.update(entry_id, b.model_dump(exclude_unset=True))
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/library/{entry_id}/original")
def library_original(entry_id: str):
    """The song a cover or remix was made from, as a library song, for "Compare with the original". POST: an older
    upload is kept in the library as Imported on the way (once)."""
    try:
        orig = library.original(entry_id)
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:  # ffmpeg could not read the old upload
        raise HTTPException(400, str(e))
    if orig is None:
        raise HTTPException(404, "The song it was made from is not in the library or the uploads any more.")
    return orig


# ---------------------------------------------------------------- recipe + more like this (M5)
def _recipe(entry_id: str) -> tuple:
    try:
        meta = library.get(entry_id)
    except KeyError:
        raise HTTPException(404, "not found")
    r = recipe.recipe_of(meta, recipe.job_versions(meta, library.list()))
    if r is None:
        raise HTTPException(400, "An imported song was not made here, so it has no recipe.")
    return meta, r


@app.get("/api/library/{entry_id}/recipe")
def library_recipe(entry_id: str):
    """Everything that made this song, as the body of its route: the page puts it back in the form."""
    meta, r = _recipe(entry_id)
    return dict(r, title=meta.get("title", ""))


class MoreBody(BaseModel):
    count: int = Field(3, ge=1, le=8)
    profile: Optional[str] = None  # another model; empty = the song's own


_ROUTES = {"create": (create, CreateBody), "remix": (remix, RemixBody), "cover": (cover_make, CoverBody)}


@app.post("/api/library/{entry_id}/more")
def library_more(entry_id: str, b: MoreBody):
    """"More like this": the song's recipe again with new seeds, on its own model or on another one. The new songs
    remember where they came from (variant_of), so the page can put them next to the original to compare."""
    _meta, r = _recipe(entry_id)
    body, note = dict(r["body"], variant_of=entry_id, batch=1), ""
    if b.profile and r["mode"] != "cover" and b.profile != body["profile"]:
        card = card_of(runner.backends, b.profile)
        if card is None or not card.available:
            raise HTTPException(400, f"The model {b.profile} is not installed. Choose another one in the Model list.")
        body["profile"] = b.profile
        if card.backend != "ace":
            body.update(decoder="official", lokr=None)
        sound = loras.by_key(body["lokr"]) if body.get("lokr") else None
        if sound and card.family not in sound["fits"]:
            body["lokr"] = None
            note = f"Made without the sound {sound['label']}: it does not fit {card.label}."
    target = card_of(runner.backends, "yue2" if r["mode"] == "cover" else body["profile"])
    route, model = _ROUTES[r["mode"]]
    try:  # all bodies first: a wrong one must not leave half of the jobs in the line
        bodies = [model(**dict(body, seed=random.randint(0, 2**31 - 3), versions=n))
                  for n in recipe.plan_jobs(b.count, target.default_versions if target else 1)]
    except ValidationError as e:
        raise HTTPException(400, f"This song's settings do not fit any more: {e.errors()[0].get('msg', e)}")
    jobs = []
    for one in bodies:
        jobs += route(one)["batch"]
    return {"mode": r["mode"], "jobs": jobs, "note": note}


# ---------------------------------------------------------------- prompts (M6a): templates, your own, history
class PromptBody(BaseModel):
    name: str = Field("", max_length=200)
    style: str = Field(..., max_length=prompts.STYLE_MAX)
    category: str = Field("", max_length=200)


class PromptPatch(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    style: Optional[str] = Field(None, max_length=prompts.STYLE_MAX)
    category: Optional[str] = Field(None, max_length=200)
    favorite: Optional[bool] = None


class PromptImport(BaseModel):
    items: list = Field(..., max_length=prompts.IMPORT_MAX)


class HiddenBody(BaseModel):
    id: str = Field(..., max_length=80)
    hidden: bool = True


@app.get("/api/prompts")
def prompts_all():
    return dict({"templates": prompts.templates(), "saved": prompt_store.saved(), "history": prompt_store.history(),
                 "hidden": prompt_store.hidden()}, **prompts.parts())


# The preset list above every style box (17 Dec): a built-in style can be taken out of it, and put back.
# Not under /api/prompts/…: DELETE /api/prompts/{prompt_id} would take "hidden" for the id of a prompt.
@app.post("/api/presets/hidden")
def presets_hide(b: HiddenBody):
    known = {t["id"] for t in prompts.templates()} | {f"yue2:{k}" for k, _label, _style in cover.PRESETS}
    if b.id not in known:
        raise HTTPException(404, "not found")
    return {"hidden": prompt_store.set_hidden(b.id, b.hidden)}


@app.delete("/api/presets/hidden")
def presets_show_all():
    return {"hidden": prompt_store.show_all()}


@app.post("/api/prompts")
def prompts_save(b: PromptBody):
    try:
        return prompt_store.save(b.name, b.style, b.category)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/prompts/{prompt_id}")
def prompts_update(prompt_id: str, b: PromptPatch):
    try:
        return prompt_store.update(prompt_id, b.model_dump(exclude_unset=True))
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/prompts/{prompt_id}")
def prompts_delete(prompt_id: str):
    try:
        prompt_store.delete(prompt_id)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


@app.post("/api/prompts/import")
def prompts_import(b: PromptImport):
    return prompt_store.import_items(b.items)


@app.get("/api/prompts/export")
def prompts_export():
    return JSONResponse(prompt_store.export(),
                        headers={"Content-Disposition": 'attachment; filename="Biniru Music Lab prompts.json"'})


@app.delete("/api/prompts/history/{history_id}")
def prompts_forget(history_id: str):
    try:
        prompt_store.forget(history_id)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


class CollectionBody(BaseModel):
    name: str = Field(..., max_length=100)
    filters: dict = {}


@app.get("/api/collections")
def collections_list():
    return library.collections()


@app.post("/api/collections")
def collection_save(b: CollectionBody):
    try:
        return library.save_collection(b.name, b.filters)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- playlists + import (M4b)
class PlaylistBody(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    items: Optional[list] = None


class AddBody(BaseModel):
    entry_ids: list


@app.get("/api/playlists")
def playlists_list():
    return library.playlists()


@app.post("/api/playlists")
def playlist_create(b: PlaylistBody):
    try:
        return library.create_playlist(b.name or "")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/playlists/{playlist_id}")
def playlist_update(playlist_id: str, b: PlaylistBody):
    try:
        return library.update_playlist(playlist_id, b.name, b.items)
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/playlists/{playlist_id}/add")
def playlist_add(playlist_id: str, b: AddBody):
    try:
        return library.add_to_playlist(playlist_id, b.entry_ids)
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/playlists/{playlist_id}")
def playlist_delete(playlist_id: str):
    try:
        library.delete_playlist(playlist_id)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


@app.get("/api/playlists/{playlist_id}/export")
def playlist_export(playlist_id: str):
    """A zip with the songs as MP3 + playlist.m3u8. Built in a temporary file that is removed after sending."""
    fd, tmp = tempfile.mkstemp(prefix="_export_", suffix=".zip", dir=library.root)
    os.close(fd)
    try:
        name = library.export_playlist(playlist_id, tmp)
    except KeyError:
        os.remove(tmp)
        raise HTTPException(404, "not found")
    except Exception:
        os.remove(tmp)
        raise
    return FileResponse(tmp, media_type="application/zip", filename=f"{safe_name(name)}.zip",
                        background=BackgroundTask(os.remove, tmp))


# ---------------------------------------------------------------- projects (M10)
class ProjectBody(BaseModel):
    name: str = Field(..., max_length=200)
    activate: bool = False


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    notes: Optional[str] = Field(None, max_length=projects.NOTES_MAX)
    settings: Optional[dict] = None


class ActiveBody(BaseModel):
    id: str = Field("", max_length=40)


class MoveBody(BaseModel):
    project: str = Field("", max_length=40)


@app.get("/api/projects")
def projects_view():
    return project_store.view()


@app.post("/api/projects")
def projects_create(b: ProjectBody):
    try:
        p = project_store.create(b.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if b.activate:
        project_store.set_active(p["id"])
    return p


@app.patch("/api/projects/{project_id}")
def projects_update(project_id: str, b: ProjectPatch):
    try:
        return project_store.update(project_id, b.model_dump(exclude_unset=True))
    except KeyError:
        raise HTTPException(404, "That project is not there any more.")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/projects/{project_id}")
def projects_delete(project_id: str):
    """The songs stay in the library, in no project."""
    try:
        return {"songs": project_store.delete(project_id)}
    except KeyError:
        raise HTTPException(404, "That project is not there any more.")


@app.post("/api/projects/active")
def projects_active(b: ActiveBody):
    """The project new songs go into ("" = none)."""
    try:
        return {"active": project_store.set_active(b.id)}
    except KeyError:
        raise HTTPException(404, "That project is not there any more.")


@app.put("/api/library/{entry_id}/project")
def library_move(entry_id: str, b: MoveBody):
    try:
        return project_store.move(entry_id, b.project)
    except KeyError:
        raise HTTPException(404, "not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/projects/{project_id}/export")
def projects_export(project_id: str, audio: str = "mp3"):
    """A zip: project.json (settings, notes, recipes), NOTES.txt, MODELS-NEEDED.txt and the audio (none, mp3, wav).
    Built in a temporary file that is removed after sending."""
    fd, tmp = tempfile.mkstemp(prefix="_export_", suffix=".zip", dir=library.root)
    os.close(fd)
    try:
        name = project_store.export(project_id, audio, tmp, labels=_model_labels())
    except KeyError:
        os.remove(tmp)
        raise HTTPException(404, "That project is not there any more.")
    except ValueError as e:
        os.remove(tmp)
        raise HTTPException(400, str(e))
    except Exception:
        os.remove(tmp)
        raise
    suffix = {"none": "", "mp3": " (MP3)", "wav": " (WAV)"}[audio]
    return FileResponse(tmp, media_type="application/zip", filename=f"{safe_name(name)}{suffix}.zip",
                        background=BackgroundTask(os.remove, tmp))


@app.post("/api/projects/import")
def projects_import(file: UploadFile = File(...)):
    """A project zip (from Export, here or on another PC) as a new project."""
    tmp = None
    try:
        tmp = _save_upload(file, ".zip")
        return project_store.import_zip(tmp)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


@app.post("/api/library/import")
def library_import(files: List[UploadFile] = File(...)):
    """Your own audio into the library (as FLAC), so Remix and Cover can use it. Bad files are listed, not fatal."""
    done, errors = [], []
    for f in files:
        tmp = None
        try:
            libmod.check_audio_name(f.filename or "")
            tmp = _save_upload(f, os.path.splitext(f.filename or "")[1].lower())
            done.append(library.import_file(tmp, f.filename or "upload", extra=project_store.stamp()))
        except ValueError as e:
            errors.append(str(e))
        finally:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
    return {"imported": [m["id"] for m in done], "errors": errors}


@app.delete("/api/collections/{collection_id}")
def collection_delete(collection_id: str):
    try:
        library.delete_collection(collection_id)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


@app.delete("/api/library/{entry_id}")
def library_delete(entry_id: str):
    try:
        library.delete(entry_id)
    except KeyError:
        raise HTTPException(404, "not found")
    except InUseError:  # still streamed to a player (another tab?); nothing was moved or copied
        raise HTTPException(409, "This song is still open in a player, maybe in another tab. "
                                 "Stop it there and delete again.")
    return {"ok": True}


@app.exception_handler(Exception)
async def _unhandled(_request, exc):
    traceback.print_exc()
    return JSONResponse({"detail": str(exc)}, status_code=500)


# 17 Dec: without this header the browser kept an old app.js next to a new index.html after an update (feedback:
# "klikken op prompts doet niets": the old script looked for the old Prompts window). "no-cache" = always ask the
# server first; an unchanged file costs only a short 304 answer.
NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/")
def index():
    return FileResponse(os.path.join(PROJECT, "web", "index.html"), headers=NO_CACHE)


class PageFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(NO_CACHE)
        return response


app.mount("/web", PageFiles(directory=os.path.join(PROJECT, "web")), name="web")


def _port_busy(port: int) -> bool:
    """Another studio (or another program) listens on this port already."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def main():
    url = f"http://127.0.0.1:{PORT}"
    # A second studio on the same port used to end in WinError 10048 (6 Dec). Nothing below may run then: the cleaning
    # would remove the folder of a job that is running in the first studio. Exit code 4: app/launcher.py says so.
    if _port_busy(PORT):
        print(f"{NAME} cannot start: port {PORT} is in use (a studio that runs already, or another program).",
              flush=True)
        sys.exit(4)
    import platform
    import torch
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "no graphics card found"
    print(f"{NAME} {VERSION} · Python {platform.python_version()} · torch {torch.__version__} · {gpu}", flush=True)
    cleaned = storage.clean_leftovers(library, runner.scores_root)  # M9a: folders of jobs that never finished
    if cleaned["folders"]:
        print(f"[music-lab] removed {cleaned['folders']} leftover job folder(s), "
              f"{cleaned['bytes'] / 1e6:.0f} MB", flush=True)
    audiotools.prune(library.renders, keep=0)  # M7: edits that were only listened to do not outlive a restart
    card_hold.clean()  # L3: parts of lyric videos whose render never finished
    looks_mod.clean_imports(library.root)  # SEC L9: "Add a look…" that stopped half-way (library/_looks/.import-*)
    storage.clean_uploads(library.root)  # SEC L9: uploads whose request never finished (_upload_*)
    runner.restore()  # only now: this is the one studio on this port (CODE 9), and the leftovers are gone
    threading.Thread(target=_load_models, name="ace-load", daemon=True).start()
    print(f"{NAME}: {url}", flush=True)
    global _server
    _server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning",
                                            timeout_graceful_shutdown=3))
    _server.run()
    # Quit or Restart (or Ctrl+C by hand). os._exit: a model that is still busy in a thread may not hold the exit up.
    sys.stdout.flush()
    os._exit(EXIT["code"] or 0)


if __name__ == "__main__":
    main()
