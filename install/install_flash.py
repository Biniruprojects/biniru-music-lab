"""ACE Music v1 Flash for Biniru Music Lab (v1.2, 22 Dec 2026).

Started from the page (Models & settings > Models > ACE Music v1 Flash > Install) by app/flash_install.py, with the
studio's own Python (python -I), after the page showed ACE Music's Community License and its Acceptable Use Policy.
It puts Flash in the engine folder (%LOCALAPPDATA%\\BiniruMusicLab\\flash), in the layout app/flash.py expects:

  code\\     ACE Music's code, v0.3.4 = commit 9fecf3f (Apache-2.0), only the parts that run (acemusic\\)
  venv\\     Python 3.14.3, AMD's PyTorch for ROCm 10.1 for this graphics card, and Flash's packages: lock-flash.txt
            plus install\\flash-amd.json (the AMD files differ per card family; uv resolved and hashed each set)
  models\\   lm\\, dit\\ and decoder\\ from ACE Music's own Hugging Face page, at revision 24af681 (12 Dec 2026), with
            their LICENSE: users download the weights themselves, from there (condition 3 of ACE Music's permission)
  home\\     what Flash writes while it runs (its settings, Triton's compiled kernels)

Every file has a pinned size and sha256. The same downloader as the engine installer (install.py): Range resume,
steps that check their own result first, a log (logs\\install-flash.log). The page reads its progress from
logs\\flash-install.json. The last step makes a short song: that proves the card works and builds Triton's kernels,
which the very first song otherwise waits for (measured 22 Dec on the RX 9070: 252 s against 31 s once built).
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location("bml_install", os.path.join(HERE, "install.py"))
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)  # also puts the studio on sys.path

from app import NAME, settings  # noqa: E402

ENGINE = base.ENGINE
FLASH = settings.ENGINE_FLASH
READY = settings.ENGINE_FLASH_READY
STATUS = os.path.join(STUDIO, "logs", "flash-install.json")  # for the page (app/flash_install.py)
STATE = os.path.join(FLASH, "state.json")
LOG = os.path.join(STUDIO, "logs", "install-flash.log")
LOCK = os.path.join(HERE, "lock-flash.txt")
AMD_SETS = os.path.join(HERE, "flash-amd.json")
WEIGHTS = os.path.join(HERE, "flash-files.json")
VENV_PY = os.path.join(FLASH, "venv", "Scripts", "python.exe")
CODE = os.path.join(FLASH, "code")
MODELS = os.path.join(FLASH, "models")
RUNNER = os.path.join(STUDIO, "app", "flash_runner.py")

FLASH_COMMIT = "9fecf3f673215965fbcfe5b96ee4a080417ff69a"  # ACE Music v1 Flash v0.3.4 (22 Dec 2026)
PY_FLASH = "3.14.3"
UV_ZIP = {"url": "https://github.com/astral-sh/uv/releases/download/0.11.4/uv-x86_64-pc-windows-msvc.zip",
          "name": "uv-0.11.4.zip", "size": 23315568,
          "sha256": "26d84455a40b0272b2ab4785cad298ff2c89cd0765b482e9f85b5a1bd880a863"}  # only when the engine has none
CODE_ZIP = {"url": f"https://github.com/ACE-Music/ACE-Music-V1-Flash/archive/{FLASH_COMMIT}.zip",
            "name": f"acemusic-{FLASH_COMMIT[:8]}.zip", "size": None,  # pinned 22 Dec, the contents too (zip_tree)
            "sha256": "7dff565b2d4f793b5dc73c476402ced1984092e41b2c118b804b66e15cc8a7ad",
            "tree": "07b697a6521dbd58296cf0723e78674680b8b7a4a2db01542435824e704a3836"}
CODE_PARTS = ("acemusic/", "pyproject.toml", "LICENSE", "README.md")  # what runs and its licence; not docs, tests, apps
HF = "https://huggingface.co/"
FLASH_GB = 24  # free space while installing: AMD's files 2 GB, the environment 5 GB, weights 10.6 GB, uv's cache
# Which AMD set a card needs (the gfx name of its chip). AMD's ROCm 10.1 PyTorch has a set for each; only the RX 9070
# (gfx1201) was tested here. The names follow install.py's lists of supported and possible cards.
GFX = [(re.compile(r"RX 9070|R9700", re.I), "gfx1201"),
       (re.compile(r"RX 9060", re.I), "gfx1200"),
       (re.compile(r"RX 7900|W7900|W7800", re.I), "gfx1100"),
       (re.compile(r"RX 7800|RX 7700|W7700", re.I), "gfx1101"),
       (re.compile(r"RX 7600|RX 7650|W7600|W7500", re.I), "gfx1102"),
       (re.compile(r"890M|880M", re.I), "gfx1150"),
       (re.compile(r"8060S|8050S|8040S", re.I), "gfx1151")]
TESTED = ("gfx1201",)

STEPS = ["Check this PC", "Download ACE Music's code", "Download AMD's graphics-card libraries (about 1.6 GB)",
         "Install Flash's Python packages", "Download the weights from ACE Music (10.6 GB)",
         "Test: a short song (the first time takes a few minutes)", "Finish"]


# ---------------------------------------------------------------------------------------------------- for the page
class Status:
    """flash-install.json: what the page shows. Written whole each time (replace), so the page never reads half."""

    def __init__(self):
        self.data = {"state": "running", "step": 0, "steps": len(STEPS), "label": "", "done": 0, "total": 0,
                     "mb_s": 0.0, "eta": None, "error": "", "pid": os.getpid(), "started": time.time()}

    def set(self, **values) -> None:
        self.data.update(values, updated=time.time())
        tmp = STATUS + ".tmp"
        for _ in range(40):  # the page may be reading it right then (Windows refuses the replace): try again
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f)
                os.replace(tmp, STATUS)
                return
            except OSError:
                time.sleep(0.05)


status = Status()


class PageProgress(base.Progress):
    """The engine installer's progress line, written for the page instead of drawn in a window."""

    def draw(self, end: str = "") -> None:
        speed = self.speed()
        left = (self.total - self.done) / speed if speed > 1e5 and self.total else None
        status.set(done=self.done, total=self.total, mb_s=round(speed / 1e6, 1), eta=round(left) if left else None)


def say(text: str) -> None:
    base.log(text)


# ---------------------------------------------------------------------------------------------------- helpers
def load_state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(FLASH, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE)


def ensure_uv() -> None:
    """The engine installer brought uv; someone who chose their own ACE-Step folder has none yet."""
    if os.path.isfile(base.UV):
        return
    archive = base.download(UV_ZIP)
    os.makedirs(os.path.dirname(base.UV), exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(os.path.dirname(base.UV))


def python(version: str) -> str:
    """A Python of exactly this version, in the engine folder only (no PATH, no registry)."""
    base.run_uv(["python", "install", version, "--no-bin", "--no-registry"])
    path = os.path.join(ENGINE, "python", f"cpython-{version}-windows-x86_64-none", "python.exe")
    if not os.path.isfile(path):
        raise base.InstallError(f"Python {version} could not be installed. Try again.")
    return path


def gfx_of(name: str) -> str:
    for pattern, gfx in GFX:
        if pattern.search(name):
            return gfx
    return ""


def amd_files(gfx: str) -> list:
    """AMD's files for this card: the 7 every card shares, then the 4 of its own chip. Biggest first."""
    with open(AMD_SETS, encoding="utf-8") as f:
        sets = json.load(f)
    if gfx not in sets["devices"]:
        raise base.InstallError(f"There is no AMD PyTorch set for this card ({gfx}).")
    files = sets["common"] + sets["devices"][gfx]
    return sorted(({k: f[k] for k in ("name", "url", "size", "sha256", "package")} for f in files),
                  key=lambda f: -f["size"])


def lock_lines(gfx: str) -> list:
    """The whole environment: AMD's files from downloads\\ (each with its sha256), then the PyPI packages."""
    amd = [f"{f['package']} @ {base.file_uri(os.path.join(base.DOWNLOADS, f['name']))} --hash=sha256:{f['sha256']}"
           for f in amd_files(gfx)]
    return amd + base.lock_lines(LOCK, [])


def weight_items() -> list:
    with open(WEIGHTS, encoding="utf-8") as f:
        w = json.load(f)
    return [{"url": f"{HF}{w['repo']}/resolve/{w['revision']}/{urllib.parse.quote(f['path'])}",
             "name": f["path"].rsplit("/", 1)[-1], "size": f["size"], "sha256": f["sha256"],
             "dest": os.path.join(MODELS, *f["path"].split("/"))} for f in w["files"]]


def env_for_flash() -> dict:
    """Exactly as the studio runs it (app/flash.flash_env): the test song builds the kernels the studio then uses."""
    from app.flash import flash_env
    return flash_env(FLASH)


# ---------------------------------------------------------------------------------------------------- the steps
def check(state: dict) -> None:
    build = sys.getwindowsversion().build
    if build < 22000:
        raise base.InstallError("ACE Music Flash here runs on AMD's PyTorch for Windows, which needs Windows 11.")
    gpus = base.read_gpus()
    base.log(f"graphics cards: {gpus}")
    cards = [(g, gfx_of(g["name"])) for g in gpus if base.tier(g["name"]) in ("yes", "maybe")]
    cards = [(g, gfx) for g, gfx in cards if gfx]
    if not cards:
        raise base.InstallError("ACE Music Flash here runs on AMD's PyTorch: it needs an AMD Radeon RX 7000 or "
                                "RX 9000 card. There is no Flash install for other cards in Biniru Music Lab yet.")
    cards.sort(key=lambda c: (c[1] not in TESTED, -(c[0]["vram_gb"] or 0)))
    gpu, gfx = cards[0]
    if gpu["vram_gb"] and gpu["vram_gb"] < 8 and gfx not in ("gfx1150", "gfx1151"):  # those share the PC's memory
        raise base.InstallError(f"ACE Music Flash needs a card with at least 8 GB of video memory; the "
                                f"{gpu['name']} has {gpu['vram_gb']} GB.")
    free = base.free_gb(ENGINE)
    need = max(2, FLASH_GB - base.folder_gb(FLASH))  # a second run: what is already there needs no space again
    if free < need:
        raise base.InstallError(f"Not enough free space: ACE Music Flash needs {need:.0f} GB more while it installs, "
                                f"and there is {free:.0f} GB free on {os.path.splitdrive(ENGINE)[0]}. Make space and "
                                "try again.")
    if state.get("gfx") and state["gfx"] != gfx:  # another card since the last run: its own AMD files
        state.pop("venv", None)
        state.pop("amd", None)
    state["gfx"] = gfx
    say(f"PC: {gpu['name']} ({gfx}{'' if gfx in TESTED else ', not tested by us'}), {free:.0f} GB free")


def get_code(state: dict) -> None:
    if state.get("code") == FLASH_COMMIT and os.path.isfile(os.path.join(CODE, "pyproject.toml")):
        return
    archive = base.download(CODE_ZIP)
    tmp = CODE + ".unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            inner = info.filename.split("/", 1)[1] if "/" in info.filename else ""
            if not inner or info.is_dir() or not any(inner == p or inner.startswith(p) for p in CODE_PARTS):
                continue
            target = os.path.join(tmp, *inner.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    if not os.path.isfile(os.path.join(tmp, "acemusic", "pipeline.py")):
        raise base.InstallError("ACE Music's code arrived without the part that makes songs. Try again.")
    shutil.rmtree(CODE, ignore_errors=True)
    os.replace(tmp, CODE)
    state["code"] = FLASH_COMMIT
    state.pop("venv", None)  # the package is built from this folder: install it again


def get_amd(state: dict) -> None:
    files = amd_files(state["gfx"])
    if state.get("venv") == lock_lines(state["gfx"]) and os.path.isfile(VENV_PY):
        return  # the environment is already there: it needs nothing from these files any more (a repair run)
    if state.get("amd") == state["gfx"] and all(os.path.isfile(os.path.join(base.DOWNLOADS, f["name"]))
                                                for f in files):
        return
    progress = PageProgress(sum(f["size"] for f in files))
    for item in files:
        base.download(item, progress)
    state["amd"] = state["gfx"]


def install_flash(state: dict) -> None:
    """uv pip sync: exactly these packages, each with its sha256; then ACE Music's own package from code\\, offline
    and without dependencies (the sync put them there); then uv pip freeze against the lock."""
    lines = lock_lines(state["gfx"])
    if state.get("venv") == lines and os.path.isfile(VENV_PY):
        return
    status.set(done=0, total=0)
    if not os.path.isfile(VENV_PY):
        base.run_uv(["venv", "--python", python(PY_FLASH), "--no-project", os.path.join(FLASH, "venv")])
    resolved = os.path.join(FLASH, "lock-resolved.txt")
    with open(resolved, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    base.run_uv(base.sync_args() + ["--python", VENV_PY, resolved])
    base.run_uv(["pip", "install", "--no-deps", "--no-build-isolation", "--offline", "--reinstall-package",
                 "acemusic", "--python", VENV_PY, CODE])
    out = subprocess.run([base.UV, "pip", "freeze", "--python", VENV_PY], env=base.uv_env(), cwd=ENGINE,
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    have = base.wanted([x for x in out.stdout.splitlines() if not x.lower().startswith("acemusic")])
    want = base.wanted(lines)
    wrong = sorted(set(have.items()) ^ set(want.items()))
    if not any(x.lower().startswith("acemusic") for x in out.stdout.splitlines()):
        wrong.append(("acemusic", "ACE Music's own package"))
    if wrong:
        base.log(f"freeze differs from the lock: {wrong}")
        raise base.InstallError("The Python packages of ACE Music Flash do not match the tested list. Try again.")
    say(f"{len(want)} packages, exactly the tested versions, plus acemusic {FLASH_COMMIT[:7]}")
    state["venv"] = lines


def get_weights(state: dict) -> None:
    items = weight_items()
    if state.get("weights") and all(os.path.isfile(i["dest"]) and os.path.getsize(i["dest"]) == i["size"]
                                    for i in items):
        return
    progress = PageProgress(sum(i["size"] for i in items))
    for item in items:
        base.download(item, progress)
    state["weights"] = True


def test(state: dict) -> None:
    """The environment sees the card, then a song of 10 seconds as the studio makes it (app/flash_runner.py)."""
    if state.get("tested") == state.get("venv") and state.get("tested"):
        return
    env = env_for_flash()
    out = subprocess.run([VENV_PY, "-I", "-X", "utf8", "-c", "import torch; print('card', torch.cuda.is_available() "
                          "and torch.cuda.get_device_name(0))"], env=env, cwd=FLASH, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=600)
    base.log(f"test card: {out.returncode}\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}")
    if out.returncode or "card AMD" not in out.stdout:
        if "card False" in out.stdout:
            raise base.InstallError("Flash's PyTorch cannot see the graphics card. Update the AMD driver, restart the "
                                    "PC and try again.")
        raise base.InstallError("ACE Music Flash does not start (the log says why: logs\\install-flash.log). "
                                "Try again.")
    say(f"test: {out.stdout.strip().splitlines()[-1]}")
    work = os.path.join(FLASH, "test-song")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    with open(os.path.join(work, "request.json"), "w", encoding="utf-8") as f:
        json.dump({"caption": "Warm acoustic guitar and soft piano, calm instrumental", "lyrics": "", "duration": 10},
                  f)
    t = time.monotonic()
    out = subprocess.run([VENV_PY, "-I", "-X", "utf8", RUNNER, "--request", os.path.join(work, "request.json"),
                          "--models", MODELS, "--out", work, "--seeds", "1", "--stop", os.path.join(work, "STOP")],
                         env=env, cwd=FLASH, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=3600)
    base.log(f"test song: {out.returncode} in {base.duration(time.monotonic() - t)}\n{out.stdout[-6000:]}\n"
             f"{out.stderr[-4000:]}")
    if out.returncode or "[runner] done " not in out.stdout:
        raise base.InstallError("ACE Music Flash could not make its test song (the log says why: "
                                "logs\\install-flash.log). Try again.")
    say(f"test song made in {base.duration(time.monotonic() - t)}")
    shutil.rmtree(work, ignore_errors=True)
    state["tested"] = state.get("venv")


def finish(state: dict) -> None:
    # A settings.json that points to a Flash folder without its environment would keep the studio from this one
    data = settings.file_values()
    old = data.get("flash_home")
    if old and not settings.has_flash(str(old)):
        del data["flash_home"]
        from app.fileutil import write_json
        write_json(settings.FILE, data)
        base.log(f"settings.json: removed flash_home {old} (no Flash there)")
    with open(READY, "w", encoding="utf-8") as f:
        json.dump({"flash": FLASH_COMMIT, "gfx": state.get("gfx"), "weights": weight_revision(),
                   "installed": time.strftime("%Y-%m-%d %H:%M")}, f, indent=1)
    for item in amd_files(state["gfx"]) + [CODE_ZIP]:  # the environment has what it needs from them
        try:
            os.remove(os.path.join(base.DOWNLOADS, item["name"]))
        except OSError:
            pass


def weight_revision() -> str:
    with open(WEIGHTS, encoding="utf-8") as f:
        return json.load(f)["revision"]


ACTIONS = [check, get_code, get_amd, install_flash, get_weights, test, finish]


def own_log() -> None:
    """Everything into logs\\install-flash.log through ONE open file (see install_yue2.own_log)."""
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    log = open(LOG, "ab", buffering=0)
    os.dup2(log.fileno(), 1)
    os.dup2(log.fileno(), 2)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    base._log = sys.stdout
    base.CAPTURE_UV = True


def main() -> int:
    own_log()
    base.log(f"===== {NAME} ACE Music v1 Flash installer, {time.strftime('%Y-%m-%d %H:%M:%S')}, Python "
             f"{sys.version.split()[0]}, {sys.executable}, into {FLASH}")
    status.set()
    lock = None
    current = 0
    try:
        base.prepare_engine()
        lock = base.single_run()
        ensure_uv()
        state = load_state()
        for current, action in enumerate(ACTIONS, 1):
            status.set(step=current, label=STEPS[current - 1], done=0, total=0, mb_s=0.0, eta=None)
            base.log(f"step {current}: {STEPS[current - 1]}")
            t = time.monotonic()
            action(state)
            save_state(state)
            base.log(f"step {current} done in {base.duration(time.monotonic() - t)}")
    except base.InstallError as e:
        base.log(f"stopped in step {current}: {e}")
        status.set(state="error", error=str(e))
        return 1
    except Exception as e:  # noqa: BLE001  the whole story in the log, a short one on the page
        base.log(traceback.format_exc())
        status.set(state="error", error=f"Something unexpected went wrong in step {current}: {e!r}. Try again; the log "
                                       "says what it was (logs\\install-flash.log).")
        return 1
    finally:
        if lock:
            lock.close()
    status.set(state="done", step=len(STEPS), label="Done", done=0, total=0, eta=None)
    base.log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
