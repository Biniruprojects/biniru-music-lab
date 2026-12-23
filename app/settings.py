"""Where everything is (bouwplan M3). settings.json next to Start-BiniruMusicLab.bat, written by the Settings page.

Order: environment variable (MUSICLAB_*) > settings.json > the default next to the studio. Read before torch is
imported (rocm_env uses ace_root), so nothing heavy is imported here. settings.json is personal: never in git.
The old names (ACE_STUDIO_*, from before the studio was called Biniru Music Lab) still work.
"""
import json
import os

STUDIO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(STUDIO, "settings.json")


def env(name: str, default: str = "") -> str:
    """MUSICLAB_<name>, or the old ACE_STUDIO_<name>."""
    return os.environ.get("MUSICLAB_" + name) or os.environ.get("ACE_STUDIO_" + name) or default


# The engine (19 Dec): what install\install.py puts down when there is no ACE-Step yet. Python, ACE-Step 1.5 with its
# environment in ace\.venv, ffmpeg. Not next to the studio: the deepest file in that environment lies 176 characters
# below it, and a zip unpacked in Downloads would push it past Windows' 260 (most PCs do not allow longer paths).
# Short names on purpose: with the longest user name Windows allows (20) that file is 245 characters.
# Start-BiniruMusicLab.bat works the folder out the same way; MUSICLAB_ENGINE_DIR is for the installer's own test.
ENGINE_DIR = env("ENGINE_DIR") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                                               "BiniruMusicLab")
ENGINE_READY = os.path.join(ENGINE_DIR, "installed.txt")  # written last, after the graphics-card test passed
ENGINE_ACE = os.path.join(ENGINE_DIR, "ace")


def has_ace_python(root: str) -> bool:
    """An ACE-Step folder the start file can use: its code AND a Python environment (venv_rocm, .venv or the portable
    package's python_embedded, as Start-BiniruMusicLab.bat looks for them). 19 Dec review: a folder with only the code
    (an install by hand that stopped halfway) made every start run the installer again."""
    pythons = (("venv_rocm", "Scripts", "pythonw.exe"), (".venv", "Scripts", "pythonw.exe"),
               ("python_embedded", "pythonw.exe"))
    return os.path.isdir(os.path.join(root, "acestep")) and any(
        os.path.isfile(os.path.join(root, *p)) for p in pythons)


def has_yue(home: str) -> bool:
    """A YuE2 folder with both its environments (YuE2's and SheetSage2's)."""
    return all(os.path.isfile(os.path.join(home, v, "Scripts", "python.exe")) for v in ("venv", "venv-ss2"))


def default_ace_root() -> str:
    """ACE-Step next to the studio when it is there (how it was before the installer), else the installed engine,
    else next to the studio again (the start file then offers to install it)."""
    beside = os.path.join(STUDIO, "ACE-Step-1.5")
    if not has_ace_python(beside) and os.path.isfile(ENGINE_READY):
        return ENGINE_ACE
    return beside


# YuE2 + SheetSage2, installed from the page (install\install_yue2.py): in the engine folder too, for the same reason
# (its environment has the same AMD files). installed.txt there is written last.
ENGINE_YUE = os.path.join(ENGINE_DIR, "yue2")
ENGINE_YUE_READY = os.path.join(ENGINE_YUE, "installed.txt")


def default_yue_home() -> str:
    """YuE2 next to the studio when it is there, else the one the page installed, else next to the studio (the page
    then offers to install it)."""
    beside = os.path.join(STUDIO, "yue2")
    if not has_yue(beside) and os.path.isfile(ENGINE_YUE_READY):
        return ENGINE_YUE
    return beside


# ACE Music v1 Flash (v1.2, 22 Dec 2026), installed from the page (install\install_flash.py): in the engine folder as
# well. Its environment's deepest file lies 182 characters below venv\ (AMD's hipBLASLt tables): with the longest user
# name Windows allows that is 252 characters, under Windows' 260.
ENGINE_FLASH = os.path.join(ENGINE_DIR, "flash")
ENGINE_FLASH_READY = os.path.join(ENGINE_FLASH, "installed.txt")


def has_flash(home: str) -> bool:
    """A Flash folder with its environment."""
    return os.path.isfile(os.path.join(home, "venv", "Scripts", "python.exe"))


def default_flash_home() -> str:
    """Flash next to the studio when it is there, else the one the page installed (the page offers to install it)."""
    beside = os.path.join(STUDIO, "flash")
    if not has_flash(beside) and os.path.isfile(ENGINE_FLASH_READY):
        return ENGINE_FLASH
    return beside if has_flash(beside) else ENGINE_FLASH


def add_engine_tools() -> None:
    """ffmpeg and ffprobe from the engine come first: every part of the studio finds them on the PATH (and so do the
    programs it starts). One on the PC already still works when the engine has none."""
    tools = os.path.join(ENGINE_DIR, "ffmpeg", "bin")
    if os.path.isfile(os.path.join(tools, "ffmpeg.exe")):
        path = os.environ.get("PATH", "")
        if tools.lower() not in [p.lower() for p in path.split(os.pathsep)]:
            os.environ["PATH"] = tools + os.pathsep + path


DEFAULTS = {
    "ace_root": default_ace_root(),                     # the ACE-Step 1.5 install (code + its Python environment)
    "yue_home": default_yue_home(),                     # YuE2 + SheetSage2, each with their own environment
    "flash_home": default_flash_home(),                 # ACE Music v1 Flash with its own environment and weights
    "models_root": os.path.join(STUDIO, "models"),      # models live in its "checkpoints" folder (ACE-Step's layout)
    "loras_dir": os.path.join(STUDIO, "loras"),         # one folder per LoRA/LoKr
    "library": os.path.join(STUDIO, "library"),         # everything you make
    "port": 7870,
    "loras": [],  # LoRA/LoKr folders elsewhere on the PC: [{"path", "label", "key"?, "fits": ["2b"|"xl"]}]
}
ENV = {"ace_root": "ACE_ROOT", "yue_home": "YUE_HOME", "flash_home": "FLASH_HOME", "models_root": "MODELS",
       "loras_dir": "LORAS", "library": "LIBRARY", "port": "PORT"}  # MUSICLAB_ + this
EDITABLE = ("ace_root", "yue_home", "models_root", "loras_dir", "library")  # the paths on the Settings page


def file_values() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load() -> dict:
    s = dict(DEFAULTS)
    s.update({k: v for k, v in file_values().items() if k in DEFAULTS})
    for key, name in ENV.items():
        if env(name):
            s[key] = env(name)
    s["port"] = int(s["port"])
    return s


def overridden() -> list:
    """Keys an environment variable sets: the page shows them but cannot change them."""
    return [k for k, name in ENV.items() if env(name)]


# Characters that Windows allows in a folder name but that break a .bat line (or, before 19 Dec, ran a command
# through it): a path with one of them is refused, with a word on what to do.
BAD_CHARS = '&|<>^"%!'
INSTALLS = ("ace_root", "yue_home")  # these must be there already; the others the studio makes itself


def check(key: str, path: str) -> str:
    """'' when this folder may be saved; else, in plain words, why not (final review A2, 19 Dec 2026).
    Only full local paths: a network path would put another PC's code first in Python's import path."""
    drive = os.path.splitdrive(path)[0]
    if len(drive) != 2 or drive[1] != ":" or not drive[0].isalpha() or not os.path.isabs(path):
        return "Use a full folder path on this PC, starting with a drive letter, like D:\\AI\\ACE-Step-1.5."
    bad = "".join(c for c in BAD_CHARS if c in path)
    if bad:
        return f"The folder name may not contain {' '.join(bad)} (the start file cannot use it). Rename the folder."
    if key in INSTALLS and not os.path.isdir(path):
        return "That folder does not exist."
    if key == "ace_root" and not os.path.isdir(os.path.join(path, "acestep")):
        return "That is not an ACE-Step 1.5 folder: it has no acestep folder inside."
    if key not in INSTALLS and not os.path.isdir(path) and not os.path.isdir(os.path.dirname(path)):
        return "Neither that folder nor the folder it would go in exists."
    return ""


def save(changes: dict) -> dict:
    """Write the editable paths that changed. They take effect after a restart (the models and the library are opened
    at start-up). Returns the new file values. A path that does not pass check() raises ValueError {key: why}, and
    then nothing is written. A path that is the same as now is not checked again (an old folder with & in it)."""
    data = file_values()
    now = {**{k: DEFAULTS[k] for k in EDITABLE}, **data}
    refused = {}
    for key in EDITABLE:
        if key in changes and isinstance(changes[key], str) and changes[key].strip():
            path = os.path.normpath(changes[key].strip())
            if path == os.path.normpath(str(now.get(key) or "")):
                continue
            why = check(key, path)
            if why:
                refused[key] = why
            else:
                data[key] = path
    if refused:
        raise ValueError(refused)
    from .fileutil import write_json
    write_json(FILE, data)
    return data


SETTINGS = load()  # what this run of the studio uses
add_engine_tools()  # here, so the launcher, the studio and everything they start all see the same ffmpeg
