"""Biniru Music Lab installer: puts the music engine on this PC, in %LOCALAPPDATA%\\BiniruMusicLab.

The engine is ACE-Step 1.5 with its own Python environment for AMD graphics cards, and ffmpeg. install\\Install.bat
starts this file with the Python that uv put in that same folder (python -I: nothing of another Python on this PC
is used or changed). Standard library only. Everything it shows is in plain words; everything it does goes to
logs\\install.log in the studio folder, with the user folder written as %USERPROFILE%.

What it had to do (19 Dec 2026), and where:
1 show each step and what is still to come ......................... Steps, step()
2 continue a download that stopped .................................. download(): Range requests on a .part file
3 the very versions of the PC it was tested on ....................... lock-amd-rocm72.txt (uv pip freeze of it,
                                                                       with PyPI's sha256 of every package), the
                                                                       build tools (build-constraints.txt), pinned
                                                                       commit, sizes and sha256
4 change nothing outside its own folder .............................. own uv, own Python, own cache, clean environment
5 the graphics card must really compute .............................. gpu_test.py: a sum on the card against the CPU
6 after a failure, go on where it stopped ............................ every step checks its own result first
7 a log someone can read ............................................. logs\\install.log
8 check the PC before the gigabytes .................................. check_pc() is step 1
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
if STUDIO not in sys.path:
    sys.path.insert(0, STUDIO)  # python -I leaves the studio off the path

from app import NAME, VERSION  # noqa: E402
from app import settings  # noqa: E402  (plain json and paths, no torch)

ENGINE = settings.ENGINE_DIR
ACE = settings.ENGINE_ACE
VENV = os.path.join(ACE, ".venv")
VENV_PY = os.path.join(VENV, "Scripts", "python.exe")
DOWNLOADS = os.path.join(ENGINE, "downloads")
CACHE = os.path.join(ENGINE, "cache")
FFMPEG = os.path.join(ENGINE, "ffmpeg")
STATE = os.path.join(ENGINE, "state.json")
MARKER = os.path.join(ENGINE, "biniru-engine.txt")
READY = settings.ENGINE_READY
UV = os.path.join(ENGINE, "uv", "uv.exe")
LOCK = os.path.join(HERE, "lock-amd-rocm72.txt")
BUILD = os.path.join(HERE, "build-constraints.txt")  # the tools uv builds the source-only packages with, hashed
LOG = os.path.join(STUDIO, "logs", "install.log")
ENGINE_VERSION = 1  # installed.txt says which engine; a later studio can see when it needs a newer one

# ---------------------------------------------------------------------------------------------------- what it gets
ACE_COMMIT = "6d467e4b5081ccb0abf1ec1bf4fdf9051a2d34b0"  # ACE-Step 1.5 as on the test PC (origin/main, 19 Dec)
AMD = "https://repo.radeon.com/rocm/windows/rocm-rel-7.2/"
# Sizes and sha256 pinned on 19 Dec 2026, from the first test install. That install was then compared with the test
# PC's own environment: every file of AMD's packages had the same hash (their RECORD files differ only in the small
# launcher .exe files, which hold the path of the environment, and in direct_url.json).
FILES = {
    # GitHub makes this zip on request; it promises the same bytes for a commit, but the contents are pinned too
    # ("tree"), so a newly packed zip with the same files is still accepted (zip_tree).
    "ace": {"url": f"https://github.com/ACE-Step/ACE-Step-1.5/archive/{ACE_COMMIT}.zip",
            "name": f"ace-step-{ACE_COMMIT[:8]}.zip", "size": None,
            "sha256": "3279cf519cd6aca24b329cd4e41cbd56a1bc9d7219c6714cba4ac5544740c0d3",
            "tree": "659967bd4f62d2da6c383fc4cc40141240913eb9ed84f4e543077c26ec8e859a"},
    "ffmpeg": {"url": "https://github.com/GyanD/codexffmpeg/releases/download/8.0.1/ffmpeg-8.0.1-essentials_build.zip",
               "name": "ffmpeg-8.0.1-essentials_build.zip", "size": 106259850,
               "sha256": "e2aaeaa0fdbc397d4794828086424d4aaa2102cef1fb6874f6ffd29c0b88b673"},
}
# AMD's PyTorch for Windows (ROCm 7.2): the 7 files of the lock that do not come from PyPI. Biggest first, so the
# time left is right sooner.
AMD_FILES = [
    {"name": "rocm_sdk_devel-7.2.0.dev0-py3-none-win_amd64.whl", "size": 1434320211,
     "sha256": "c1cfaf90dc1405f4ace20a74ba21e3160e630bcbf3b464c29a66865a9e0b1625"},
    {"name": "torch-2.9.1+rocmsdk20260116-cp312-cp312-win_amd64.whl", "size": 821176252,
     "sha256": "acd7a029ad3e9f86c36b6a1c9baf191231487be85b35675a17c08d68dd8c9475"},
    {"name": "rocm_sdk_core-7.2.0.dev0-py3-none-win_amd64.whl", "size": 636833391,
     "sha256": "f8dac46ea54d570dd73a694e9f6793e80889a8168dd484be57b0d2f65079dde3"},
    {"name": "rocm_sdk_libraries_custom-7.2.0.dev0-py3-none-win_amd64.whl", "size": 492439790,
     "sha256": "29a155b8f0da7b4ea05481ba665dc08749462a66bfc7cee27a6976bdea41f0cc"},
    {"name": "torchvision-0.24.1+rocmsdk20260116-cp312-cp312-win_amd64.whl", "size": 1863238,
     "sha256": "3b19af6d42e1ff39d8e202f81f2751545bf11a62366cff2d1bd7ab592552522f"},
    {"name": "torchaudio-2.9.1+rocmsdk20260116-cp312-cp312-win_amd64.whl", "size": 514784,
     "sha256": "e755c5827f571183cf54ded0b025e3dc349e49351fa345b8f05d4732ffa27107"},
    {"name": "rocm-7.2.0.dev0.tar.gz", "size": 15865,
     "sha256": "18cec156ac620c1a2ad84266fbb9a376d98f2a80b35f73bf98ac12032b0fd3d2"},
]
for _f in AMD_FILES:
    _f["url"] = AMD + _f["name"]

# ---------------------------------------------------------------------------------------------------- the PC check
DRIVER_MIN = (26, 1, 1)  # ACE-Step's requirements-rocm.txt: AMD Software 26.1.1 or newer
ENGINE_GB = 20  # free space the engine needs while installing (downloads + Python packages)
STARTER_GB = 11  # the starter pack, downloaded later from the page into the studio's models folder
DEEPEST = 176  # characters below .venv of the deepest file in the environment (a hipBLASLt library file)
# AMD's PyTorch for Windows (ROCm 7.2) is built for gfx1100/1101/1102/1150/1151/1200/1201 (the file names of its
# libraries say so). AMD lists the first four families as supported; the others are in it but not on AMD's list.
SUPPORTED = re.compile(r"RX 9070|RX 9060|R9700|RX 7900|RX 7800|RX 7700|W7900|W7800|W7700", re.I)
MAYBE = re.compile(r"RX 7600|RX 7650|W7600|W7500|890M|880M|8060S|8050S|8040S", re.I)
AMD_DRIVERS = "https://www.amd.com/en/support/download/drivers.html"
NVIDIA_PACKAGE = "https://files.acemusic.ai/acemusic/win/ACE-Step-1.5.7z"

STEPS = ["Check this PC", "Download ACE-Step 1.5, the music engine", "Download AMD's graphics-card libraries (3.4 GB)",
         "Install the Python packages", "Download ffmpeg (for MP3)", "Test the graphics card", "Finish"]
RETRIES = 8  # a download that makes no progress this many times in a row stops (and starts again next time)
UA = f"BiniruMusicLab-installer/{VERSION}"


class InstallError(Exception):
    """Something the user can act on: the message says what happened and what to do, in plain words."""


# ---------------------------------------------------------------------------------------------------- screen + log
_log = None


def private(text: str) -> str:
    """The log is made to be shared: the user folder (and so the user name) becomes %USERPROFILE%."""
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if home and len(home) > 3:
        # 19 Dec review: also as Python's repr writes it (\\), as uv writes it (/) and in a file:// URL (%C3%B6 ...)
        forms = {home, home.replace("\\", "\\\\"), home.replace("\\", "/"),
                 urllib.parse.quote(home.replace("\\", "/"), safe="/:")}
        for form in sorted(forms, key=len, reverse=True):
            text = re.sub(re.escape(form), "%USERPROFILE%", text, flags=re.I)
    return text


def log(text: str) -> None:
    if _log:
        _log.write(f"{time.strftime('%H:%M:%S')} {private(text)}\n")
        _log.flush()


def say(text: str = "") -> None:
    """On the screen and in the log."""
    print(text, flush=True)
    if text.strip():
        log(text.strip())


def size(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"


def duration(s: float) -> str:
    if s < 90:
        return f"{int(round(s))} s"
    hours, minutes = divmod(int(round(s / 60)), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class Progress:
    """One line that redraws: bar, percent, how much, speed, time left. The speed is the average of the last
    seconds, so one slow moment does not make the time left jump."""

    def __init__(self, total: int, done: int = 0):
        self.total, self.done = total, done
        self.samples = [(time.monotonic(), done)]
        self.shown = 0.0

    def add(self, n: int) -> None:
        self.done += n
        now = time.monotonic()
        if now - self.shown >= 0.25:
            self.samples = [s for s in self.samples if now - s[0] <= 8] + [(now, self.done)]
            self.draw()
            self.shown = now

    def skip(self, n: int) -> None:
        """Bytes that were already there (a resumed .part, a finished file): they count as done, not as speed
        (19 Dec review: right after a resume it showed GB/s and "about 2 s left")."""
        self.done += n
        self.samples = [(time.monotonic(), self.done)]

    def speed(self) -> float:
        (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
        return (d1 - d0) / (t1 - t0) if t1 - t0 >= 1 else 0.0

    def draw(self, end: str = "") -> None:
        part = min(1.0, self.done / self.total) if self.total else 0.0
        bar = "#" * int(part * 20) + "-" * (20 - int(part * 20))
        unit = 1e9 if self.total >= 1e9 else 1e6
        line = f"   [{bar}] {part * 100:3.0f}%  {self.done / unit:.{2 if unit == 1e9 else 0}f} / {size(self.total)}"
        speed = self.speed()
        if speed > 0:
            line += f"  {speed / 1e6:.1f} MB/s  about {duration((self.total - self.done) / speed)} left"
        print("\r" + line.ljust(79)[:79], end=end, flush=True)


def ask_yes(question: str) -> bool:
    """Y or N, one key. Without a keyboard (a test) the answer is no."""
    print(f"\n   {question} Press Y for yes, N for no: ", end="", flush=True)
    if not sys.stdin or not sys.stdin.isatty():
        print("N")
        return False
    import msvcrt
    while True:
        key = msvcrt.getwch().lower()
        if key in "yn":
            print(key.upper())
            log(f"{question} -> {key.upper()}")
            return key == "y"


# ---------------------------------------------------------------------------------------------------- state
def load_state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def prepare_engine() -> None:
    """The engine folder is ours, or new: never install into (or later remove) a folder that belongs to something
    else. biniru-engine.txt marks it; install\\Uninstall.bat only removes a folder with that file."""
    if os.path.isdir(ENGINE) and os.listdir(ENGINE) and not os.path.isfile(MARKER):
        raise InstallError(f"The folder {ENGINE} already exists and is not from {NAME}.\n"
                           "Rename or move that folder, then start again.")
    os.makedirs(DOWNLOADS, exist_ok=True)
    if not os.path.isfile(MARKER):
        with open(MARKER, "w", encoding="utf-8") as f:
            f.write(f"This folder is the music engine of {NAME}: ACE-Step 1.5, its Python environment and ffmpeg.\n"
                    "To remove it: quit Biniru Music Lab, then double-click install\\Uninstall.bat in the\n"
                    "Biniru Music Lab folder (or delete this folder).\n")


def single_run():
    """Two installers at once (a double double-click) would write the same files: the second one stops."""
    import msvcrt
    f = open(os.path.join(ENGINE, "install.lock"), "a+")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        raise InstallError("The installation is already running in another window. Let that one finish.")
    return f


# ---------------------------------------------------------------------------------------------------- downloads
def download(item: dict, progress: Progress = None, opener=urllib.request.urlopen) -> str:
    """The file in downloads\\ (or at item["dest"]), complete and checked. A .part file is continued where it stopped (Range); a server
    that starts again from the beginning is followed. Size and sha256 are checked when they are pinned; an unpinned
    hash is written to the log."""
    dst = item.get("dest") or os.path.join(DOWNLOADS, item["name"])  # dest: straight to its place (YuE2's weights)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isfile(dst) and _matches(dst, item):
        if progress:
            progress.skip(os.path.getsize(dst))
        return dst
    part = dst + ".part"
    for attempt in (1, 2):  # a second full try when the checksum is wrong
        _fetch(item, part, progress, opener)
        if _matches(part, item):
            os.replace(part, dst)
            return dst
        log(f"{item['name']}: checksum wrong (attempt {attempt}), downloading it again")
        if progress:
            progress.done -= os.path.getsize(part)
        os.remove(part)
    raise InstallError(f"The download of {item['name']} arrived damaged twice.\n"
                       "Check your internet connection (or wait an hour) and start again.")


def _matches(path: str, item: dict) -> bool:
    if item.get("size") and os.path.getsize(path) != item["size"]:
        return False
    digest = sha256(path)
    if item.get("sha256"):
        if digest == item["sha256"]:
            return True
        if item.get("tree") and zip_tree(path) == item["tree"]:
            log(f"{item['name']}: packed differently ({digest}), the same files inside")
            return True
        return False
    log(f"{item['name']}: sha256 {digest} (not pinned yet)")
    return True


def zip_tree(path: str) -> str:
    """One hash over every file name and file content in a zip, so the same files packed anew give the same hash.
    A damaged zip gives ''."""
    h = hashlib.sha256()
    try:
        with zipfile.ZipFile(path) as z:
            for info in sorted(z.infolist(), key=lambda i: i.filename):
                if not info.is_dir():
                    h.update(info.filename.encode() + b"\0" + hashlib.sha256(z.read(info)).digest())
    except (zipfile.BadZipFile, OSError, EOFError):
        return ""
    return h.hexdigest()


def _fetch(item: dict, part: str, progress: Progress, opener) -> None:
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if item.get("size") and have > item["size"]:
        os.remove(part)
        have = 0
    if progress:
        progress.skip(have)
    failures = 0
    restarts = 0  # rounds in which the server started over or sent something of the wrong size (a proxy page)
    while not (item.get("size") and have == item["size"]):
        if restarts > 4:
            raise InstallError(f"The server keeps sending something else than {item['name']}.\n"
                               "Is there a proxy or a filter on this network? Try another network, or start again later.")
        req = urllib.request.Request(item["url"], headers={"User-Agent": UA})
        if have:
            req.add_header("Range", f"bytes={have}-")
        before = have
        try:
            with opener(req, timeout=60) as r:
                if have and getattr(r, "status", 200) != 206:  # this server starts from the beginning again
                    log(f"{item['name']}: the server does not continue, starting again")
                    restarts += 1
                    if progress:
                        progress.skip(-have)
                    have = 0
                length = r.headers.get("Content-Length")
                expected = have + int(length) if length else None
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if progress:
                            progress.add(len(chunk))
            if expected is not None and have < expected:
                raise http.client.IncompleteRead(b"", expected - have)
            if not item.get("size"):
                return  # no size known: the server said it is done
            if have > item["size"]:  # more than the file is: not the file
                log(f"{item['name']}: {have} bytes, more than the {item['size']} expected; starting again")
                restarts += 1
                if progress:
                    progress.skip(-have)
                os.remove(part)
                have = 0
            elif have < item["size"]:
                restarts += 1  # the server said it was done too early: continue (Range), but not for ever
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:  # nothing left to send: the .part is already whole
                return
            if e.code in (403, 404, 410):
                raise InstallError(f"{item['name']} is no longer at {item['url']} (error {e.code}).\n"
                                   f"This version of {NAME} cannot install it any more: look for a newer one.")
            failures, have = _retry(item, failures, have, before, e, part)
        except (OSError, http.client.HTTPException) as e:  # no connection, a timeout, a connection that broke off
            failures, have = _retry(item, failures, have, before, e, part)


def _retry(item, failures, have, before, error, part):
    failures = 0 if have > before else failures + 1  # it got further: count again from zero
    log(f"{item['name']}: {error!r} at {have} bytes (try {failures} of {RETRIES})")
    if failures >= RETRIES:
        raise InstallError(f"The download of {item['name']} keeps stopping ({error}).\n"
                           "Check your internet connection and start again: it continues where it stopped.")
    wait = min(60, 2 ** failures)
    print(f"\r   The connection stopped. Trying again in {wait} s ...".ljust(79), end="", flush=True)
    time.sleep(wait)
    return failures, (os.path.getsize(part) if os.path.isfile(part) else 0)


def unpack(archive: str, dest: str) -> None:
    """The one folder inside the zip becomes dest. Unpacked next to it first: a stop halfway leaves no half folder."""
    tmp = dest + ".unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
    inner = [os.path.join(tmp, n) for n in os.listdir(tmp)]
    source = inner[0] if len(inner) == 1 and os.path.isdir(inner[0]) else tmp
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(source, dest)
    shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------- step 1
def read_gpus() -> list:
    """[{name, driver, vram_gb}] from the registry (the display adapters' class key). No WMI, no PowerShell."""
    import winreg
    found = []
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key)
    except OSError:
        return found
    for i in range(64):
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        if not sub.isdigit():
            continue
        try:
            with winreg.OpenKey(root, sub) as k:
                values = {}
                for name in ("DriverDesc", "RadeonSoftwareVersion", "DriverVersion", "HardwareInformation.qwMemorySize"):
                    try:
                        values[name] = winreg.QueryValueEx(k, name)[0]
                    except OSError:
                        pass
        except OSError:
            continue
        if values.get("DriverDesc"):
            memory = values.get("HardwareInformation.qwMemorySize")
            found.append({"name": str(values["DriverDesc"]).strip(),
                          "driver": str(values.get("RadeonSoftwareVersion") or ""),
                          "vram_gb": round(memory / 2**30) if isinstance(memory, int) and memory > 0 else None})
    return found


def tier(name: str) -> str:
    """'yes' (AMD lists it for PyTorch on Windows), 'maybe' (in the build, not on AMD's list), 'nvidia' or 'no'."""
    if "nvidia" in name.lower():
        return "nvidia"
    if SUPPORTED.search(name):
        return "yes"
    if MAYBE.search(name):
        return "maybe"
    return "no"


def version_tuple(text: str) -> tuple:
    parts = re.findall(r"\d+", text or "")
    return tuple(int(p) for p in parts[:3]) if parts else ()


def long_paths_on() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except OSError:
        return False


def memory_gb() -> float:
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                   [(n, ctypes.c_ulonglong) for n in ("total", "avail", "pagetotal", "pageavail", "virttotal",
                                                      "virtavail", "extavail")]
    s = Status()
    s.dwLength = ctypes.sizeof(Status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return s.total / 2**30


def free_gb(path: str) -> float:
    while path and not os.path.isdir(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free / 1e9


def folder_gb(path: str) -> float:
    """What a folder holds, in GB (0 when it is not there)."""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total / 1e9


def check_pc(state: dict) -> None:
    """Everything that would make the gigabytes useless, before them. A line per check; a problem stops (or asks)."""
    row = lambda ok, text: say(f"   {'OK ' if ok else '!! '} {text}")  # noqa: E731
    build = sys.getwindowsversion().build
    if build < 22000:
        raise InstallError(f"{NAME} needs Windows 11 (this PC has Windows 10, build {build}).\n"
                           "AMD's PyTorch for Windows only runs on Windows 11.")
    row(True, f"Windows 11 (build {build})")

    gpus = read_gpus()
    log(f"graphics cards: {gpus}")
    order = {"yes": 0, "maybe": 1, "no": 2, "nvidia": 3}
    amd = sorted((g for g in gpus if tier(g["name"]) != "nvidia" and re.search(r"amd|radeon", g["name"], re.I)),
                 key=lambda g: (order[tier(g["name"])], -(g["vram_gb"] or 0)))
    if not amd:
        if any(tier(g["name"]) == "nvidia" for g in gpus):
            raise InstallError(
                "This installer is for AMD Radeon graphics cards, and this PC has an NVIDIA card.\n"
                f"For NVIDIA: download ACE-Step's own Windows package ({NVIDIA_PACKAGE}),\n"
                f"unpack it, start {NAME} again and choose 2 to pick its folder.\n"
                "(We could not test that route ourselves: we have no NVIDIA card.)")
        raise InstallError(f"{NAME} needs an AMD Radeon graphics card (RX 7000 or RX 9000 series),\n"
                           "and this PC has none." + (f" Found: {', '.join(g['name'] for g in gpus)}." if gpus else ""))
    gpu = amd[0]
    level = tier(gpu["name"])
    memory = f", {gpu['vram_gb']} GB video memory" if gpu["vram_gb"] else ""
    if level == "yes":
        row(True, f"Graphics card: {gpu['name']}{memory}")
    elif level == "maybe":
        row(False, f"Graphics card: {gpu['name']}{memory}")
        say("       AMD's PyTorch is built for this card, but AMD does not list it as supported.")
        say("       It will probably work; we could not test it.")
        if not ask_yes("Install anyway?"):
            raise InstallError("Stopped before downloading anything big. Nothing was changed.")
    else:
        row(False, f"Graphics card: {gpu['name']}{memory}")
        say("       AMD's PyTorch for Windows does not run on this card: music would be made by the processor,")
        say("       which takes hours per song. It runs on the Radeon RX 7000 and RX 9000 series.")
        if not ask_yes("Install anyway (not recommended)?"):
            raise InstallError("Stopped before downloading anything big. Nothing was changed.")

    driver = version_tuple(gpu["driver"])
    need = ".".join(map(str, DRIVER_MIN))
    if not driver:
        row(False, "AMD driver: could not read its version (the test at the end will tell)")
    elif driver < DRIVER_MIN:
        row(False, f"AMD driver {gpu['driver']}: too old, needs {need} or newer")
        say(f"       Update it with AMD Software: Adrenalin Edition ({AMD_DRIVERS}),")
        say("       restart the PC, then start again.")
        if not ask_yes("Install anyway?"):
            raise InstallError(f"The AMD driver needs an update first ({need} or newer).")
    else:
        row(True, f"AMD driver {gpu['driver']} (needs {need} or newer)")

    free = free_gb(ENGINE)
    drive = os.path.splitdrive(ENGINE)[0] or ENGINE
    need = max(2, ENGINE_GB - folder_gb(ENGINE))  # a second run: what is already there needs no space again
    if free < need:
        raise InstallError(f"Not enough free space on {drive}: {free:.0f} GB free, the engine needs {need:.0f} GB more.\n"
                           "Make space (empty the Recycle Bin, remove what you no longer use) and start again.")
    row(True, f"Free space on {drive} {free:.0f} GB (the engine needs {need:.0f} GB)")
    models = settings.SETTINGS["models_root"]
    models_free = free_gb(models) - (ENGINE_GB if os.path.splitdrive(models)[0].lower() == drive.lower() else 0)
    if models_free < STARTER_GB:
        say(f"   !!  The music models come later, into {models}: they need {STARTER_GB} GB more,")
        say("       and that drive has less. You can choose another folder for them in the studio.")

    ram = memory_gb()
    row(ram >= 15, f"Memory {ram:.0f} GB" + ("" if ram >= 15 else " (16 GB or more works better)"))

    deepest = len(VENV) + 1 + DEEPEST
    if deepest >= 260 and not long_paths_on():
        raise InstallError(f"Your Windows user folder has a very long name: some files would get a path of {deepest}"
                           " characters,\nand Windows stops at 260. Ask someone to turn on 'long paths' in Windows"
                           " (LongPathsEnabled),\nthen start again.")
    state["pc"] = {"gpu": gpu["name"], "driver": gpu["driver"], "windows": build}


# ---------------------------------------------------------------------------------------------------- steps 2-7
def get_ace(state: dict) -> None:
    if state.get("ace") == ACE_COMMIT and os.path.isdir(os.path.join(ACE, "acestep")):
        say("   Already there.")
        return
    progress = Progress(FILES["ace"]["size"] or 30_000_000)
    archive = download(FILES["ace"], progress)
    progress.total = max(progress.total, progress.done)
    progress.draw(end="\n")
    say("   Unpacking ...")
    if os.path.isdir(VENV):  # a run before this one got further: keep its environment
        keep = os.path.join(ENGINE, "ace-venv.keep")  # outside ACE: unpack() replaces all of ACE (19 Dec review)
        os.replace(VENV, keep)
        unpack(archive, ACE)
        os.replace(keep, VENV)
    else:
        unpack(archive, ACE)
    with open(os.path.join(ACE, ".biniru-commit"), "w", encoding="utf-8") as f:
        f.write(ACE_COMMIT + "\n")
    state["ace"] = ACE_COMMIT


def get_amd(state: dict) -> None:
    total = sum(f["size"] for f in AMD_FILES)
    lines = lock_lines()
    if state.get("packages") == hashlib.sha256("\n".join(lines).encode()).hexdigest() and os.path.isfile(VENV_PY):
        say("   Already there.")  # the environment has them: a repair run needs nothing from these files
        return
    if state.get("amd") and all(os.path.isfile(os.path.join(DOWNLOADS, f["name"])) for f in AMD_FILES):
        say("   Already there.")
        return
    progress = Progress(total)
    for i, item in enumerate(AMD_FILES, 1):
        print("\r" + f"   File {i} of {len(AMD_FILES)}: {item['name'].split('-')[0]} ({size(item['size'])})".ljust(79),
              flush=True)
        log(f"file {i}: {item['name']}")
        download(item, progress)
    progress.draw(end="\n")
    state["amd"] = True
    # When YuE2 is installed later its environment gets the same files: downloaded again with these times, uv knows
    # them from its cache and links them instead of unpacking 11 GB a second time (install_yue2.py).
    state["amd_mtime_ns"] = {f["name"]: os.stat(os.path.join(DOWNLOADS, f["name"])).st_mtime_ns for f in AMD_FILES}


def file_uri(path: str) -> str:
    """file:///C:/... with spaces and other letters encoded, but + kept (it is part of torch's version)."""
    return "file:///" + urllib.parse.quote(path.replace("\\", "/"), safe="/:+")


def read_lock(path: str) -> list:
    """The requirements of a lock file, one per line: pip's continuation lines (a backslash at the end) joined."""
    out, part = [], ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("#"):
                continue
            if line.endswith("\\"):
                part += line[:-1] + " "
                continue
            line = " ".join((part + line).split())
            part = ""
            if line:
                out.append(line)
    if part.strip():
        out.append(" ".join(part.split()))
    return out


HASHES = r"(?: --hash=sha256:[0-9a-f]{64})+"


def lock_lines(lock: str = None, files: list = None) -> list:
    """A lock with every downloaded file pointing at its copy in downloads\\, and every line with its sha256 (uv pip
    sync --require-hashes). files: the items the installer downloads (default: AMD's 7), whose pinned sha256 goes
    with them; a URL in the lock that is not one of them stops it (it would come from the internet unseen)."""
    files = AMD_FILES if files is None else files
    by_url = {urllib.parse.unquote(f["url"]): f for f in files}
    out = []
    for line in read_lock(lock or LOCK):
        m = re.match(r"^([A-Za-z0-9_.\-]+) @ (https://\S+)$", line)
        if not m and not re.match(r"^[A-Za-z0-9_.\-]+==[A-Za-z0-9_.+!\-]+" + HASHES + "$", line) \
                and line != "-e ./YuE":
            # 19 Dec review: only "name==version" with its sha256, "name @ https://<a file we download>" and YuE's own
            # line; an index, a find-links, a git+ or a marker line would take packages from places nobody checked
            raise InstallError(f"The lock file has a line the installer does not accept: {line}")
        if m:
            item = by_url.get(urllib.parse.unquote(m.group(2)))
            if item is None:
                raise InstallError(f"The lock file names {m.group(2)}, which the installer does not download.")
            line = f"{m.group(1)} @ {file_uri(os.path.join(DOWNLOADS, item['name']))} --hash=sha256:{item['sha256']}"
        out.append(line)
    return out


def wanted(lines) -> dict:
    """{package: version, or file name for a file}: what the lock asks and what uv pip freeze says compared alike."""
    out = {}
    for line in lines:
        line = line.split(" --hash=", 1)[0].strip()
        if line.startswith(("#", "-e")):
            continue
        if " @ " in line:
            name, url = line.split(" @ ", 1)
            out[name.strip().lower().replace("_", "-")] = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        elif "==" in line:
            name, ver = line.split("==", 1)
            out[name.strip().lower().replace("_", "-")] = ver.strip()
    return out


def uv_env() -> dict:
    """Only our own folder: no uv or pip settings of this PC, no other Python's paths (demand 4)."""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("UV_", "PIP_", "PYTHON", "VIRTUAL_ENV", "CONDA", "__PYVENV"))}
    env.update(UV_CACHE_DIR=CACHE, UV_PYTHON_INSTALL_DIR=os.path.join(ENGINE, "python"), UV_NO_CONFIG="1",
               UV_PYTHON_PREFERENCE="only-managed", UV_HTTP_TIMEOUT="120")
    return env


CAPTURE_UV = False  # install_yue2.py: no window, so uv's output goes to the log, through private()


def sync_args() -> list:
    """uv pip sync as both installers run it: only files with the sha256 the lock gives, and for the two packages that
    come as source the build tools of build-constraints.txt (without it uv builds them with whatever setuptools PyPI
    has). uv cuts the value of --build-constraints at spaces (it reads it as a list, like UV_BUILD_CONSTRAINT): a path
    with a space, as under a user folder like "Jan Peeters", stopped the install (measured 19 Dec). So the file goes
    into the engine folder, where uv runs (run_uv: cwd), and uv gets its bare name."""
    name = os.path.basename(BUILD)
    shutil.copyfile(BUILD, os.path.join(ENGINE, name))
    return ["pip", "sync", "--require-hashes", "--build-constraints", name, "--default-index", "https://pypi.org/simple"]


def run_uv(args: list) -> None:
    """uv on the screen itself (its own progress bars); in the log the command and, after a failure, its output
    (run once more to catch it: what was already done is in uv's cache, so that second run is quick)."""
    log("uv " + " ".join(args))
    if CAPTURE_UV:
        out = subprocess.run([UV] + args, env=uv_env(), cwd=ENGINE, capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        log(f"{out.stdout}\n{out.stderr}".strip())
        if out.returncode == 0:
            return
        last = [line for line in (out.stderr or out.stdout).splitlines() if line.strip()][-3:]
        raise InstallError("Installing the Python packages stopped:\n   " + "\n   ".join(last) +
                           "\nTry again: what is already downloaded is kept.")
    if subprocess.call([UV] + args, env=uv_env(), cwd=ENGINE) == 0:
        return
    out = subprocess.run([UV] + args, env=uv_env(), cwd=ENGINE, capture_output=True, text=True, encoding="utf-8",
                         errors="replace")
    log(f"uv failed ({out.returncode}):\n{out.stdout}\n{out.stderr}")
    if out.returncode == 0:
        return  # the second run finished what the first could not
    last = [line for line in (out.stderr or out.stdout).splitlines() if line.strip()][-3:]
    raise InstallError("Installing the Python packages stopped:\n   " + "\n   ".join(last) +
                       "\nStart again: what is already downloaded is kept.")


def install_packages(state: dict) -> None:
    lines = lock_lines()
    digest = hashlib.sha256("\n".join(lines).encode()).hexdigest()
    if state.get("packages") == digest and os.path.isfile(VENV_PY):
        say("   Already there.")
        return
    if not os.path.isfile(VENV_PY):
        run_uv(["venv", "--python", sys.executable, "--no-project", VENV])
    resolved = os.path.join(ENGINE, "lock-resolved.txt")
    with open(resolved, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    say("   About 250 MB more comes from PyPI (the Python package index). uv shows its own progress:")
    run_uv(sync_args() + ["--python", VENV_PY, resolved])
    # demand 3: the environment is exactly the lock, package for package
    out = subprocess.run([UV, "pip", "freeze", "--python", VENV_PY], env=uv_env(), cwd=ENGINE,
                         capture_output=True, text=True)
    have, want = wanted(out.stdout.splitlines()), wanted(lines)
    wrong = sorted(set(have.items()) ^ set(want.items()))
    if wrong:
        log(f"freeze differs from the lock: {wrong}")
        raise InstallError(f"The Python packages do not match the tested list ({len(wrong)} differ, see the log).\n"
                           "Start again.")
    say(f"   {len(want)} packages, exactly the versions {NAME} was tested with.")
    state["packages"] = digest


def get_ffmpeg(state: dict) -> None:
    exe = os.path.join(FFMPEG, "bin", "ffmpeg.exe")
    if state.get("ffmpeg") == "8.0.1" and os.path.isfile(exe):
        say("   Already there.")
        return
    progress = Progress(FILES["ffmpeg"]["size"])
    archive = download(FILES["ffmpeg"], progress)
    progress.draw(end="\n")
    say("   Unpacking ...")
    unpack(archive, FFMPEG)
    first = subprocess.run([exe, "-version"], capture_output=True, text=True).stdout.split("\n", 1)[0]
    log(first)
    if "8.0.1" not in first:
        raise InstallError("ffmpeg did not start after unpacking. Start again.")
    state["ffmpeg"] = "8.0.1"


def test_gpu(state: dict) -> None:
    say("   A sum on the graphics card, checked against the processor. The first time takes up to a minute.")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
    env.update(MUSICLAB_ACE_ROOT=ACE, MUSICLAB_HARDWARE="off", PYTHONIOENCODING="utf-8")
    try:
        out = subprocess.run([VENV_PY, "-I", "-X", "utf8", os.path.join(HERE, "gpu_test.py")], env=env, cwd=STUDIO,
                             encoding="utf-8",
                             capture_output=True, text=True, errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        raise InstallError("The graphics-card test did not finish in 15 minutes. Restart the PC and start again.")
    log(f"gpu_test exit {out.returncode}:\n{out.stdout[-4000:]}\n{out.stderr[-6000:]}")
    result = {}
    for line in out.stdout.splitlines():
        if line.startswith("RESULT "):
            result = json.loads(line[7:])
    why = result.get("why")
    if not result.get("ok"):
        if why == "no_gpu":
            raise InstallError("PyTorch cannot see your graphics card.\n"
                               f"Update the AMD driver ({'.'.join(map(str, DRIVER_MIN))} or newer, {AMD_DRIVERS}),"
                               "\nrestart the PC and start again.")
        if why == "wrong_result":
            raise InstallError("The graphics card gave wrong answers in the test. Update the AMD driver,\n"
                               "restart the PC and start again.")
        if why == "acestep":
            raise InstallError(f"ACE-Step could not start: {result.get('error', '')}\nStart again.")
        raise InstallError("The graphics-card test stopped (the log says why). Restart the PC and start again.")
    say(f"   OK: {result['device']}, {result['vram_gb']} GB, computed it {result['speedup']:.0f}x faster than the"
        " processor.")
    state["gpu"] = {k: result.get(k) for k in ("device", "vram_gb", "arch", "torch", "hip", "speedup")}


def finish(state: dict) -> None:
    # A settings.json that points to an ACE-Step folder that is not there would keep the studio from this one
    data = settings.file_values()
    old = data.get("ace_root")
    if old and not settings.has_ace_python(str(old)):
        del data["ace_root"]
        from app.fileutil import write_json
        write_json(settings.FILE, data)
        log(f"settings.json: removed ace_root {old} (no ACE-Step there)")
    with open(READY, "w", encoding="utf-8") as f:
        json.dump({"engine": ENGINE_VERSION, "studio": VERSION, "ace_step": ACE_COMMIT,
                   "installed": time.strftime("%Y-%m-%d %H:%M"), "gpu": state.get("gpu")}, f, indent=1)
    before = shutil.disk_usage(ENGINE).free
    # The downloads go: the environment has what it needs from them. uv's cache stays: it holds the same files as the
    # environment (linked, not copied: about 0.1 GB of its own, measured 19 Dec), and with it YuE2's environment can
    # link AMD's 11 GB instead of unpacking them again.
    shutil.rmtree(DOWNLOADS, ignore_errors=True)
    try:
        os.remove(os.path.join(ENGINE, "lock-resolved.txt"))
    except OSError:
        pass
    say(f"   Removed the downloads: {size(max(0, shutil.disk_usage(ENGINE).free - before))} free again.")


ACTIONS = [check_pc, get_ace, get_amd, install_packages, get_ffmpeg, test_gpu, finish]


def step(i: int) -> None:
    say("")
    say(f" Step {i} of {len(STEPS)}: {STEPS[i - 1]}")
    rest = STEPS[i:]
    if rest:
        import textwrap
        text = "Still to come: " + ", ".join(f"{i + 1 + n} {s.split(' (')[0]}" for n, s in enumerate(rest)) + "."
        print(textwrap.fill(text, 78, initial_indent="   ", subsequent_indent="      "), flush=True)


def main() -> int:
    global _log
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    _log = open(LOG, "a", encoding="utf-8")
    log(f"===== {NAME} {VERSION} installer, {time.strftime('%Y-%m-%d %H:%M:%S')}, Python {sys.version.split()[0]},"
        f" {sys.executable}, engine {ENGINE}")
    print()
    print(f" {NAME}: installing the music engine")
    print(" " + "=" * 60)
    print(f" Into {ENGINE}")
    print(" Nothing else on this PC changes. You can close this window at any time:")
    print(" starting again continues where it stopped.")
    began = time.monotonic()
    current = 0
    lock = None
    try:
        prepare_engine()
        lock = single_run()
        if not os.path.normcase(sys.executable).startswith(os.path.normcase(ENGINE)):
            raise InstallError(f"This installer must run with the Python inside {ENGINE} (start it with"
                               " Start-BiniruMusicLab.bat).")
        state = load_state()
        state.setdefault("started", time.strftime("%Y-%m-%d %H:%M"))
        for current, action in enumerate(ACTIONS, 1):
            step(current)
            t = time.monotonic()
            action(state)
            log(f"step {current} done in {duration(time.monotonic() - t)}")
            save_state(state)
    except KeyboardInterrupt:
        print()
        say(f" Stopped in step {current}. Start Start-BiniruMusicLab.bat again to go on where it stopped.")
        return 1
    except InstallError as e:
        problem(current, str(e))
        return 1
    except Exception:  # noqa: BLE001  anything else: the whole story in the log, a short one on the screen
        log(traceback.format_exc())
        problem(current, f"Something unexpected went wrong: {sys.exc_info()[1]!r}\nStart again; if it happens again,"
                         " the log says what it was.")
        return 1
    finally:
        if lock:
            lock.close()
    say("")
    say(f" Done in {duration(time.monotonic() - began)}. {NAME} starts now.")
    say(" In the page that opens, click 'Download the starter pack' to get the music models.")
    time.sleep(4)
    return 0


def problem(current: int, text: str) -> None:
    print()
    where = f" in step {current} of {len(STEPS)} ({STEPS[current - 1]})" if current else ""
    say(f" Something went wrong{where}:")
    for line in text.splitlines():
        say(f"   {line}")
    say("")
    say(" Start Start-BiniruMusicLab.bat again: it continues where it stopped.")
    say(f" Still stuck? This file says what happened (your user name is left out): {LOG}")
    log("")
    try:
        subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe"), "/select,", LOG])  # the log, selected in a folder window
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
