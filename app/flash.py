"""ACE Music v1 Flash (v1.2, 22 Dec 2026): a third music model, next to ACE-Step and YuE2.

Written permission from ACE Music (21 Dec 2026, under section 4.3 of
the ACE Music v1 Flash Community License), on four conditions: Biniru Music Lab stays free, open source and
non-commercial; everything runs on the user's own PC, no hosted service or API; users download the weights themselves
from ACE Music's own Hugging Face page and accept the Community License and its Acceptable Use Policy; and "ACE Music"
with a link to acemusic.ai is shown where music is made, on the about page and in the README. The permission is for
Biniru Music Lab, not for forks (THIRD-PARTY-NOTICES.md).

Flash lives in its own folder (flash_home, installed from the page by install\\install_flash.py), with its own Python
(3.14, AMD's ROCm 10.1 PyTorch) and runs here as a subprocess (app/flash_runner.py), like YuE2: one process per job,
every version of the job in it (the models load once, about 25 s on the RX 9070).
"""
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import settings
from .settings import load as _load_settings
from .procjob import ProcessJob
from .stop import Stopped

SETTINGS = _load_settings()
FLASH_HOME = SETTINGS["flash_home"]
FLASH_PY = os.path.join(FLASH_HOME, "venv", "Scripts", "python.exe")
MODELS = os.path.join(FLASH_HOME, "models")
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flash_runner.py")
MAX_SECONDS = 600  # Flash writes at most 10 minutes (acemusic.lm.contract.MAX_DURATION_SECONDS)
CREDIT = "ACE Music"
CREDIT_URL = "https://acemusic.ai"
HF_REPO = "ACE-Music/ACE-Music-V1-Flash"  # the weights: only from ACE Music's own page (their condition 3)
HF_REVISION = "24af681c6be59f85cca8213a898de2e0b854ea04"  # 12 Dec 2026, unchanged on 22 Dec; install\flash-files.json
STOPPED = 3  # the runner's exit code after a stop
STOP_GRACE = 15  # seconds the runner gets to stop by itself; then it is ended with everything it started
LEFTOVER_GRACE = 5  # after the runner exits: seconds before what it left running is ended
CREATE_NO_WINDOW = 0x08000000
ProgressFn = Callable[[str], None]

# What the page says, per step of the runner (jobs.SEGMENT_OF: loading = "load", the rest = "flash"). Flash writes
# and renders at the same time (streaming), so after the plan there is one label, not two that flicker.
LOADING, PLANNING, MAKING = "Loading ACE Music Flash", "Flash writes a plan", "Flash makes the song"


@dataclass
class FlashRequest:
    """A new song with ACE Music v1 Flash. duration None = Flash decides how long the song is."""
    caption: str
    lyrics: str
    seeds: list
    duration: Optional[float] = None
    bpm: Optional[int] = None
    keyscale: str = ""
    expected: float = 180.0  # seconds of audio per version, for the time bar only
    abc: bool = False        # write a score (melody and chords in ABC) first
    extra: dict = field(default_factory=dict)


def available() -> bool:
    """The files are there, and in the engine folder also installed.txt, which install_flash.py writes last, after its
    test song. 22 Dec (found during a real install): the environment and the weights are there after step 5 of 7, so
    the page said "✓ Installed" while the test song was still running, and a failed test would have kept saying it."""
    files = all(os.path.isfile(p) for p in (FLASH_PY, RUNNER)) and all(
        os.path.isfile(os.path.join(MODELS, d, "config.json")) for d in ("lm", "dit", "decoder"))
    if not files:
        return False
    if os.path.normcase(os.path.abspath(FLASH_HOME)) == os.path.normcase(os.path.abspath(settings.ENGINE_FLASH)):
        return os.path.isfile(settings.ENGINE_FLASH_READY)
    return True  # a folder of your own (flash_home in settings.json): its files are enough


def ascii_dir(path: str, name: str) -> str:
    """A folder for programs that read their paths as bytes (Triton's and AMD's own C++ code): the same folder when
    its path is plain ASCII, else its short Windows name (8.3), else one in this user's private folder under
    ProgramData (_private_root).
    Measured 22 Dec in a test folder "flash-proef-Zoë": Triton read TRITON_CACHE_DIR with its own getenv and stopped
    ("'utf-8' codec can't decode byte 0xeb"), and with a user folder like that MIOpen stopped too
    (miopenStatusInternalError, its database is in the user folder by default). A user named Zoë has both."""
    if path.isascii():
        os.makedirs(path, exist_ok=True)
        return path
    os.makedirs(path, exist_ok=True)
    short = _short_name(path)
    if short:
        return short
    out = os.path.join(_private_root(os.path.dirname(path)), name)
    os.makedirs(out, exist_ok=True)  # inside the private folder: it gets that folder's rights
    return out


# 1.2.1 (review 23 Dec, H1): the fallback was C:\ProgramData\BiniruMusicLab, a folder every Windows account may create
# and write to. Triton loads the kernels in its cache as native code, so another account on the same PC could have put
# its own code there. Now: a folder of this user only, with a name nobody can guess, made in one step with its rights
# already on (this user, SYSTEM, Administrators; nothing inherited), and checked at every start. Its path is kept in
# <flash home>\home\ascii-folder.txt, so the kernels stay between runs; Uninstall.bat removes it.
PRIVATE_SDDL = "D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"  # P: nothing inherited; OW: its owner (this user)
REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: a junction or link, never followed here


def _short_name(path: str) -> str:
    """The Windows short name (8.3) of a folder, when it is plain ASCII; "" when there is none."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf)) and buf.value.isascii():
            return buf.value
    except (AttributeError, OSError):
        pass
    return ""


def _make_private(path: str) -> None:
    """Make a new folder that only its owner, SYSTEM and Administrators can use. Fails when it exists already: then
    someone else may have made it."""
    import ctypes
    from ctypes import wintypes
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    k32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(PRIVATE_SDDL, 1, ctypes.byref(sd), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        sa = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd, False)
        if not k32.CreateDirectoryW(path, ctypes.byref(sa)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k32.LocalFree(sd)


def _owned_by_me(path: str) -> bool:
    """True when the folder belongs to the Windows user this studio runs as (and is no junction or link)."""
    try:
        if os.lstat(path).st_file_attributes & REPARSE:
            return False
        import ctypes
        from ctypes import wintypes
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                              ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_void_p,
                                              ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        adv.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        owner, sd = ctypes.c_void_p(), ctypes.c_void_p()
        if adv.GetNamedSecurityInfoW(path, 1, 1, ctypes.byref(owner), None, None, None, ctypes.byref(sd)) != 0:
            return False  # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION
        try:
            token = wintypes.HANDLE()
            if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
                return False
            try:
                size = wintypes.DWORD()
                adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
                buf = ctypes.create_string_buffer(size.value)
                if not adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
                    return False
                me = ctypes.c_void_p.from_buffer(buf).value  # TOKEN_USER.User.Sid
                return bool(adv.EqualSid(owner, me))
            finally:
                k32.CloseHandle(token)
        finally:
            k32.LocalFree(sd)
    except (AttributeError, OSError):
        return False


def _private_root(home: str) -> str:
    """This user's own ASCII folder under ProgramData (see above), the same one at every start while it is still his."""
    note = os.path.join(home, "ascii-folder.txt")
    try:
        with open(note, encoding="utf-8") as f:
            kept = f.read().strip()
    except OSError:
        kept = ""
    base = os.environ.get("ProgramData") or "C:\\ProgramData"
    if kept and kept.isascii() and os.path.isdir(kept) and _owned_by_me(kept):
        return kept
    import secrets
    for _ in range(5):
        root = os.path.join(base, f"BiniruMusicLab-{secrets.token_hex(8)}")
        try:
            _make_private(root)
        except FileExistsError:
            continue
        with open(note, "w", encoding="utf-8") as f:
            f.write(root)
        return root
    raise OSError("No private folder for Flash's graphics-card caches could be made under ProgramData.")


def flash_env(flash_home: str) -> dict:
    """How Flash runs, from the studio and from the installer's test song. Everything it writes stays in its own folder
    (its settings, Triton's kernels, MIOpen's tuning). Offline: the weights are in <flash_home>\\models. No PYTHON* of
    the studio's own Python."""
    home = os.path.join(flash_home, "home")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
    env.update(XDG_CONFIG_HOME=os.path.join(home, "config"), XDG_DATA_HOME=os.path.join(home, "data"),
               HF_HOME=os.path.join(home, "hf"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1",
               PYTHONIOENCODING="utf-8", MIOPEN_FIND_MODE="FAST",
               TRITON_CACHE_DIR=ascii_dir(os.path.join(home, "triton"), "flash-triton"),
               MIOPEN_USER_DB_PATH=ascii_dir(os.path.join(home, "miopen"), "flash-miopen"),
               MIOPEN_CUSTOM_CACHE_DIR=ascii_dir(os.path.join(home, "miopen-cache"), "flash-miopen-cache"))
    return env


def _env() -> dict:
    return flash_env(FLASH_HOME)


def expected_seconds(duration: Optional[float], lyrics: str, line_s: float) -> float:
    """Seconds of audio to expect, for the time bar: the length asked for, else a guess from the sung lines."""
    if duration:
        return float(min(duration, MAX_SECONDS))
    lines = [x for x in (lyrics or "").splitlines() if x.strip() and not x.strip().startswith("[")]
    return float(min(MAX_SECONDS, max(60.0, len(lines) * line_s))) if lines else 120.0


def make_song(req: FlashRequest, out_dir: str, progress: Optional[ProgressFn] = None,
              stop: Optional[threading.Event] = None, on_tokens: Optional[Callable[[int, int, int], None]] = None,
              python: Optional[str] = None, runner: Optional[str] = None, timeout: int = 4 * 3600) -> list:
    """Every version of the request in one Flash process. Returns [{"path", "seed", "seconds", "duration", "plan"}].
    stop: when set, the runner is asked to stop (a stop file); after STOP_GRACE seconds it is ended, with everything it
    started (app/procjob.py). on_tokens(version, current, total): how far the song is written."""
    os.makedirs(out_dir, exist_ok=True)
    req_path = os.path.join(out_dir, "request.json")
    with open(req_path, "w", encoding="utf-8") as f:
        json.dump({"caption": req.caption, "lyrics": req.lyrics, "duration": req.duration, "bpm": req.bpm,
                   "keyscale": req.keyscale, "abc": req.abc}, f, ensure_ascii=False)
    stop_file = os.path.join(out_dir, "STOP")
    say = progress or (lambda _label: None)
    say(LOADING)
    cmd = [python or FLASH_PY, "-I", runner or RUNNER, "--request", req_path, "--models", MODELS, "--out", out_dir,
           "--seeds", ",".join(str(int(s)) for s in req.seeds), "--stop", stop_file]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=_env(), text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
    job = ProcessJob(proc)
    started = awake_seconds()

    def watch():
        """Stop: ask, then end it. And when the runner is gone but something it started still holds the output (a
        model process), end that too: otherwise the read below waits for it."""
        asked = None
        while True:
            if proc.poll() is not None:
                time.sleep(LEFTOVER_GRACE)
                job.end()
                return
            if awake_seconds() - started > timeout:
                job.end()
                return
            if stop is None or not stop.wait(0.3):
                time.sleep(0.3 if stop is None else 0)
                continue
            if asked is None:
                asked = time.time()
                with open(stop_file, "w", encoding="utf-8") as f:
                    f.write("stop")
            elif time.time() - asked > STOP_GRACE:
                job.end()
            time.sleep(0.3)

    threading.Thread(target=watch, name="flash-watch", daemon=True).start()
    lines, done, version = [], [], 0
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            lines.append(line)
            del lines[:-400]
            if not line.startswith("[runner] "):
                continue
            kind, _, data = line[len("[runner] "):].partition(" ")
            try:
                info = json.loads(data) if data else {}
            except ValueError:  # 1.2.1 (review C10): one broken line is no reason to lose the versions made so far
                continue
            if not isinstance(info, dict):
                continue
            if kind == "version":
                version = int(info.get("index") or 1)
                say(PLANNING)
            elif kind == "event" and info.get("event") == "stage_end" and info.get("stage") == "plan":
                say(MAKING)
            elif kind == "progress":
                say(MAKING)  # also when the plan's end was not reported
                if on_tokens and info.get("stage") in ("music", "first_window"):
                    on_tokens(version, int(info.get("current") or 0), int(info.get("total") or 0))
            elif kind == "done":
                done.append(info)
        proc.wait(timeout=60)
    finally:
        job.end()  # whatever is left: the card is free when this returns
        proc.stdout.close()
    if stop is not None and stop.is_set():
        raise Stopped()
    if proc.returncode != 0:
        _log_failure(lines, out_dir)  # 1.2.1 (review C4): also when some versions came out ("the log says why")
    if awake_seconds() - started > timeout and not done:
        raise TimeoutError("ACE Music Flash took longer than 4 hours and was stopped.")
    if proc.returncode != 0 and not done:
        tail = [x for x in lines if not x.startswith("[runner] progress")][-12:]
        raise RuntimeError("ACE Music Flash made no version:\n" + "\n".join(tail))
    return done


def _log_failure(lines: list, out_dir: str) -> None:
    """What the runner and the model processes said, into the studio's log (Settings › Copy log): the model processes
    write their own logs in the job's folder, and that folder is removed when the job ends (review C4)."""
    print("[flash] the runner stopped with an error; its last lines:", flush=True)
    for x in [x for x in lines if not x.startswith("[runner] progress")][-30:]:
        print(f"[flash]   {x}", flush=True)
    logs = os.path.join(out_dir, "logs")
    try:
        names = sorted(n for n in os.listdir(logs) if n.endswith(".log"))
    except OSError:
        return
    for name in names:
        try:
            with open(os.path.join(logs, name), encoding="utf-8", errors="replace") as f:
                tail = f.read().splitlines()[-40:]
        except OSError:
            continue
        print(f"[flash] {name}, last lines:", flush=True)
        for x in tail:
            print(f"[flash]   {x}", flush=True)


def awake_seconds() -> float:
    """Seconds the PC was awake (1.2.1, review C5): the 4-hour limit does not count the hours it slept. Windows'
    unbiased interrupt time leaves out sleep and hibernation; elsewhere the monotonic clock."""
    try:
        import ctypes
        t = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(t)):
            return t.value / 1e7  # 100 ns units
    except (AttributeError, OSError):
        pass
    return time.monotonic()
