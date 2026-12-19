"""YuE2 + SheetSage2 for Biniru Music Lab: Cover, and songs from lyrics with YuE2.

Started from the page (Models & settings > Models > YuE2 > Install) by app/yue_install.py, with the studio's own
Python (python -I). It puts an exact copy of the YuE2 that works on the test PC (6 Dec 2026) in the engine folder
(%LOCALAPPDATA%\\BiniruMusicLab\\yue2), in the layout app/cover.py expects:

  YuE\\                the YuE code, commit 1116bea (Apache-2.0)
  venv\\               Python 3.12.13, AMD's ROCm PyTorch (the same 5 files as the engine) and YuE: lock-yue2.txt
  venv-ss2\\           Python 3.11.15, PyTorch 2.8.0 for the processor and SheetSage2's packages: lock-sheetsage2.txt
  hf\\                 YuE2-3B and YuE2-Vae, and in hf\\hub MERT-v2-FullSong, in HuggingFace's own cache layout
                     (MERT at the revision SheetSage2's config.json names, base_model_revision d8ba1c7: not "main";
                     the first real test read nothing with main, 19 Dec)
  models\\SheetSage2   SheetSage2's code and weights

The weights are CC BY-NC 4.0: the page shows that before this starts. Every file has a pinned size and sha256
(yue2-files.json, taken from the test PC's working copies). The same downloader as the engine installer (install.py):
Range resume, steps that check their own result first, a log (logs\\install-yue2.log). The page reads its progress
from logs\\yue2-install.json in the studio folder.
"""
import importlib.util
import json
import os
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
YUE = settings.ENGINE_YUE
READY = settings.ENGINE_YUE_READY
STATUS = os.path.join(STUDIO, "logs", "yue2-install.json")  # for the page (app/yue_install.py). Not in the engine
# folder: the page writes it first, and the engine folder must hold nothing of ours before its marker (19 Dec)
STATE = os.path.join(YUE, "state.json")
LOG = os.path.join(STUDIO, "logs", "install-yue2.log")
MANIFEST = os.path.join(HERE, "yue2-files.json")
LOCK_YUE = os.path.join(HERE, "lock-yue2.txt")
LOCK_SS2 = os.path.join(HERE, "lock-sheetsage2.txt")
VENV_PY = os.path.join(YUE, "venv", "Scripts", "python.exe")
SS2_PY = os.path.join(YUE, "venv-ss2", "Scripts", "python.exe")

YUE_COMMIT = "1116bea76032bee5668e5f097294d082fa0b84f0"  # YuE as on the test PC (1 Nov: with the fix for AMD cards)
PY_YUE, PY_SS2 = "3.12.13", "3.11.15"
UV_ZIP = {"url": "https://github.com/astral-sh/uv/releases/download/0.11.4/uv-x86_64-pc-windows-msvc.zip",
          "name": "uv-0.11.4.zip", "size": 23315568,
          "sha256": "26d84455a40b0272b2ab4785cad298ff2c89cd0765b482e9f85b5a1bd880a863"}  # only when the engine has none
YUE_ZIP = {"url": f"https://github.com/multimodal-art-projection/YuE/archive/{YUE_COMMIT}.zip",
           "name": f"yue-{YUE_COMMIT[:8]}.zip", "size": None,  # pinned 19 Dec, the contents too (install.zip_tree)
           "sha256": "0f56a66d74a0cd1372fd542f97d273aa5f4a09465ecc0937cbcde4841fd8d7d4",
           "tree": "76b1899f8f68467f9ddd797b4b5e1bbf0bcc2c48a3e5842e9915b0429cac44ad"}
CPU_TORCH = "https://download.pytorch.org/whl/cpu/"
TORCH_CPU = [  # sha256 = what PyTorch's own index publishes for them (checked 19 Dec)
    {"url": CPU_TORCH + "torch-2.8.0%2Bcpu-cp311-cp311-win_amd64.whl", "name": "torch-2.8.0+cpu-cp311-cp311-win_amd64.whl",
     "size": 619392861, "sha256": "7631ef49fbd38d382909525b83696dc12a55d68492ade4ace3883c62b9fc140f"},
    {"url": CPU_TORCH + "torchaudio-2.8.0%2Bcpu-cp311-cp311-win_amd64.whl",
     "name": "torchaudio-2.8.0+cpu-cp311-cp311-win_amd64.whl", "size": 2501032,
     "sha256": "db37df7eee906f8fe0a639fdc673f3541cb2e173169b16d4133447eb922d1938"},
]
AMD_NAMES = ("rocm_sdk_devel", "torch-2.9.1", "rocm_sdk_core", "rocm_sdk_libraries_custom", "rocm-7.2.0")
AMD_FILES = [f for f in base.AMD_FILES if f["name"].startswith(AMD_NAMES)]  # no torchvision/torchaudio for YuE2
YUE_GB = 32  # free space while installing: downloads 4 GB, weights 10.6 GB, two environments, uv's cache
HF = "https://huggingface.co/"

STEPS = ["Check this PC", "Download the YuE code", "Download AMD's graphics-card libraries (3.4 GB)",
         "Install YuE2's Python packages", "Install SheetSage2's Python packages (0.6 GB)",
         "Download the weights (10.6 GB)", "Test", "Finish"]


# ---------------------------------------------------------------------------------------------------- for the page
class Status:
    """yue2-install.json: what the page shows. Written whole each time (replace), so the page never reads half."""

    def __init__(self):
        self.data = {"state": "running", "step": 0, "steps": len(STEPS), "label": "", "done": 0, "total": 0,
                     "mb_s": 0.0, "eta": None, "error": "", "pid": os.getpid(), "started": time.time()}

    def set(self, **values) -> None:
        self.data.update(values, updated=time.time())
        tmp = STATUS + ".tmp"
        for _ in range(40):  # the page may be reading it right then (Windows refuses the replace): try again a moment
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f)
                os.replace(tmp, STATUS)
                return
            except OSError:
                time.sleep(0.05)  # 19 Dec review: the last one (done or error) has no next write to make up for it


status = Status()


class PageProgress(base.Progress):
    """The engine installer's progress line, written for the page instead of drawn in a window."""

    def draw(self, end: str = "") -> None:
        speed = self.speed()
        left = (self.total - self.done) / speed if speed > 1e5 and self.total else None
        status.set(done=self.done, total=self.total, mb_s=round(speed / 1e6, 1), eta=round(left) if left else None)


def say(text: str) -> None:
    base.log(text)  # the log is stdout too (own_log): once is enough


# ---------------------------------------------------------------------------------------------------- helpers
def load_state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(YUE, exist_ok=True)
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
    # Where uv 0.11.4 puts it. 19 Dec review: reading it from "uv python find" decoded a user folder with an
    # accented letter wrongly, and the install could never finish.
    path = os.path.join(ENGINE, "python", f"cpython-{version}-windows-x86_64-none", "python.exe")
    if not os.path.isfile(path):
        raise base.InstallError(f"Python {version} could not be installed. Try again.")
    return path


def weight_items() -> list:
    """Every file of the 4 weight repositories, with its URL at the pinned revision and its place on disk."""
    with open(MANIFEST, encoding="utf-8") as f:
        repos = json.load(f)
    items = []
    for r in repos:
        kind, where = r["layout"].split(":", 1)
        if kind == "cache":  # HuggingFace's cache: <cache>\models--org--name\snapshots\<revision>\<file>
            root = os.path.join(YUE, where, "models--" + r["repo"].replace("/", "--"), "snapshots", r["revision"])
        else:
            root = os.path.join(YUE, where)
        for f in r["files"]:
            items.append({"url": f"{HF}{r['repo']}/resolve/{r['revision']}/{urllib.parse.quote(f['path'])}",
                          "name": f["path"].rsplit("/", 1)[-1], "size": f["size"], "sha256": f["sha256"],
                          "dest": os.path.join(root, *f["path"].split("/")), "repo": r["repo"]})
    return items


def write_refs() -> None:
    """refs\\main: the studio loads the models offline by name ("m-a-p/YuE2-3B"), and HuggingFace looks up which
    snapshot "main" is in this file."""
    with open(MANIFEST, encoding="utf-8") as f:
        repos = json.load(f)
    for r in repos:
        kind, where = r["layout"].split(":", 1)
        if kind == "cache":
            refs = os.path.join(YUE, where, "models--" + r["repo"].replace("/", "--"), "refs")
            os.makedirs(refs, exist_ok=True)
            with open(os.path.join(refs, "main"), "w", encoding="utf-8") as f:
                f.write(r["revision"])


def sync(venv_py: str, lines: list, name: str) -> None:
    """uv pip sync: exactly these packages, each with its sha256, then uv pip freeze against the lock (demand 3).
    An -e line (the YuE code) goes after it: uv's hash check takes no folder. It is installed offline, without its
    dependencies (the sync put them there) and built with the environment's own setuptools from the lock."""
    resolved = os.path.join(YUE, f"lock-resolved-{name}.txt")
    with open(resolved, "w", encoding="utf-8") as f:
        f.write("\n".join(line for line in lines if not line.startswith("-e ")) + "\n")
    base.run_uv(base.sync_args() + ["--python", venv_py, resolved])
    editable = [line for line in lines if line.startswith("-e ")]
    if editable:
        code = os.path.join(YUE, f"lock-resolved-{name}-code.txt")
        with open(code, "w", encoding="utf-8") as f:
            f.write("\n".join(editable) + "\n")
        base.run_uv(["pip", "install", "--no-deps", "--no-build-isolation", "--offline", "--python", venv_py,
                     "-r", code])
    out = subprocess.run([base.UV, "pip", "freeze", "--python", venv_py], env=base.uv_env(), cwd=ENGINE,
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    have, want = base.wanted(out.stdout.splitlines()), base.wanted(lines)
    wrong = sorted(set(have.items()) ^ set(want.items()))
    if editable and not [line for line in out.stdout.splitlines() if line.startswith("-e ")]:
        wrong.append(("-e", "the YuE code"))
    if wrong:
        base.log(f"{name}: freeze differs from the lock: {wrong}")
        raise base.InstallError(f"The Python packages of {name} do not match the tested list. Try again.")
    say(f"{name}: {len(want)} packages, exactly the tested versions")


# ---------------------------------------------------------------------------------------------------- the steps
def check(state: dict) -> None:
    build = sys.getwindowsversion().build
    if build < 22000:
        raise base.InstallError("YuE2 here runs on AMD's PyTorch for Windows, which needs Windows 11.")
    gpus = base.read_gpus()
    base.log(f"graphics cards: {gpus}")
    amd = [g for g in gpus if base.tier(g["name"]) in ("yes", "maybe")]
    if not amd:
        raise base.InstallError("YuE2 here runs on AMD's PyTorch: it needs an AMD Radeon RX 7000 or RX 9000 card. "
                                "There is no YuE2 install for other cards yet.")
    free = base.free_gb(ENGINE)
    need = max(2, YUE_GB - base.folder_gb(YUE))  # a second run: what is already there needs no space again
    if free < need:
        raise base.InstallError(f"Not enough free space: YuE2 needs {need:.0f} GB more while it installs, and there "
                                f"is {free:.0f} GB free on {os.path.splitdrive(ENGINE)[0]}. Make space and try again.")
    say(f"PC: {amd[0]['name']}, {free:.0f} GB free")


def get_code(state: dict) -> None:
    abc = os.path.join(YUE, "YuE", "skills", "yue2-music", "scripts", "abc_tools.py")
    if state.get("code") == YUE_COMMIT and os.path.isfile(abc):
        return
    archive = base.download(YUE_ZIP)
    if os.path.isdir(os.path.join(YUE, "venv")):  # a run before this one got further: keep its environment
        keep = os.path.join(YUE, "venv.keep")
        os.replace(os.path.join(YUE, "venv"), keep)
        base.unpack(archive, os.path.join(YUE, "YuE"))
        os.replace(keep, os.path.join(YUE, "venv"))
    else:
        base.unpack(archive, os.path.join(YUE, "YuE"))
    if not os.path.isfile(abc):
        raise base.InstallError("The YuE code arrived without the part Cover needs. Try again.")
    state["code"] = YUE_COMMIT


def yue_lines() -> list:
    """YuE2's lock as it is installed: AMD's files from downloads\\, the YuE code from its folder."""
    return [line if line != "-e ./YuE" else "-e " + base.file_uri(os.path.join(YUE, "YuE"))
            for line in base.lock_lines(LOCK_YUE, AMD_FILES)]


def get_amd(state: dict) -> None:
    if state.get("venv") == yue_lines() and os.path.isfile(VENV_PY):
        return  # the environment is already there: it needs nothing from these files any more (a repair run)
    if state.get("amd") and all(os.path.isfile(os.path.join(base.DOWNLOADS, f["name"])) for f in AMD_FILES):
        return
    progress = PageProgress(sum(f["size"] for f in AMD_FILES))
    times = base.load_state().get("amd_mtime_ns", {})  # the engine installer's (install.py, get_amd)
    for item in AMD_FILES:
        path = base.download(item, progress)
        if item["name"] in times:  # same file, same time (to the 100 ns): uv links it from its cache (install.py)
            os.utime(path, ns=(times[item["name"]], times[item["name"]]))
    state["amd"] = True


def install_yue(state: dict) -> None:
    lines = yue_lines()
    if state.get("venv") == lines and os.path.isfile(VENV_PY):
        return
    if not os.path.isfile(VENV_PY):
        base.run_uv(["venv", "--python", python(PY_YUE), "--no-project", os.path.join(YUE, "venv")])
    sync(VENV_PY, lines, "YuE2")
    state["venv"] = lines


def install_ss2(state: dict) -> None:
    lines = base.lock_lines(LOCK_SS2, TORCH_CPU)
    if state.get("venv-ss2") == lines and os.path.isfile(SS2_PY):
        return
    progress = PageProgress(sum(f["size"] for f in TORCH_CPU))
    for item in TORCH_CPU:
        base.download(item, progress)
    if not os.path.isfile(SS2_PY):
        base.run_uv(["venv", "--python", python(PY_SS2), "--no-project", os.path.join(YUE, "venv-ss2")])
    status.set(done=0, total=0)
    sync(SS2_PY, lines, "SheetSage2")
    state["venv-ss2"] = lines


def get_weights(state: dict) -> None:
    items = weight_items()
    if state.get("weights") and all(os.path.isfile(i["dest"]) and os.path.getsize(i["dest"]) == i["size"]
                                    for i in items):
        return
    progress = PageProgress(sum(i["size"] for i in items))
    for item in items:
        base.download(item, progress)
    write_refs()
    state["weights"] = True


def test(state: dict) -> None:
    """Both environments start and import what the studio runs in them; YuE2's sees the graphics card. (A real song
    takes minutes on the card: that is for the first Cover.)"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
    env.update(HF_HOME=os.path.join(YUE, "hf"), HF_HUB_OFFLINE="1", PYTHONUTF8="1")
    checks = [
        ("YuE2", [VENV_PY, "-I", "-X", "utf8", "-c", "import torch; from yue2 import YuE2Pipeline; "
                  "print('card', torch.cuda.is_available() and torch.cuda.get_device_name(0))"], "card AMD"),
        ("SheetSage2", [SS2_PY, "-I", "-X", "utf8", "-c", "import torch, transformers, mir_eval, pretty_midi, scipy; "
                        "print('cpu', torch.__version__)"], "cpu 2.8.0"),
    ]
    for name, cmd, expect in checks:
        out = subprocess.run(cmd, env=env, cwd=YUE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=600)
        base.log(f"test {name}: {out.returncode}\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}")
        if out.returncode or expect not in out.stdout:
            if name == "YuE2" and "card False" in out.stdout:
                raise base.InstallError("YuE2's PyTorch cannot see the graphics card. Update the AMD driver, restart "
                                        "the PC and try again.")
            raise base.InstallError(f"{name} does not start (the log says why: logs\\install-yue2.log). Try again.")
        say(f"test {name}: {out.stdout.strip().splitlines()[-1]}")
    infer = os.path.join(YUE, "models", "SheetSage2", "infer.py")
    # As app/cover.py runs it: without -I, so infer.py finds its own modules next to it
    out = subprocess.run([SS2_PY, "-X", "utf8", infer, "--help"], env=env, cwd=os.path.dirname(infer),
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    base.log(f"test SheetSage2 infer --help: {out.returncode}\n{out.stdout[-1500:]}\n{out.stderr[-3000:]}")
    if out.returncode:
        raise base.InstallError("SheetSage2 does not start (the log says why: logs\\install-yue2.log). Try again.")


def finish(state: dict) -> None:
    # A settings.json that points to a YuE2 folder without its environment would keep the studio from this one
    data = settings.file_values()
    old = data.get("yue_home")
    if old and not settings.has_yue(str(old)):
        del data["yue_home"]
        from app.fileutil import write_json
        write_json(settings.FILE, data)
        base.log(f"settings.json: removed yue_home {old} (no YuE2 there)")
    with open(READY, "w", encoding="utf-8") as f:
        json.dump({"yue": YUE_COMMIT, "installed": time.strftime("%Y-%m-%d %H:%M")}, f, indent=1)
    for item in AMD_FILES + TORCH_CPU + [YUE_ZIP]:  # the environments have what they need from them
        try:
            os.remove(os.path.join(base.DOWNLOADS, item["name"]))
        except OSError:
            pass


ACTIONS = [check, get_code, get_amd, install_yue, install_ss2, get_weights, test, finish]


def own_log() -> None:
    """Everything into logs\\install-yue2.log through ONE open file: this script's lines and what uv and the
    Pythons it starts print (they inherit stdout and stderr). Two openings of one file each kept their own place
    in it and wrote over each other's lines (19 Dec, the first real run lost its checksums that way)."""
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    log = open(LOG, "ab", buffering=0)
    os.dup2(log.fileno(), 1)  # also Windows' own standard handles: what this script starts inherits them
    os.dup2(log.fileno(), 2)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    base._log = sys.stdout
    base.CAPTURE_UV = True  # uv's output through private() into the log (19 Dec review: it held the user folder)


def main() -> int:
    own_log()
    base.log(f"===== {NAME} YuE2 installer, {time.strftime('%Y-%m-%d %H:%M:%S')}, Python {sys.version.split()[0]}, "
             f"{sys.executable}, into {YUE}")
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
                                       "says what it was (logs\\install-yue2.log).")
        return 1
    finally:
        if lock:
            lock.close()
    status.set(state="done", step=len(STEPS), label="Done", done=0, total=0, eta=None)
    base.log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
