"""M11 (18 dec): the launcher for real, on Windows: start, a second start, Restart and Quit from the page, a crash, a
start that fails, a port that is taken, and NO new visible window. Message boxes go to the log
(MUSICLAB_LAUNCHER_TEST), no browser opens. The launcher is started the way Start-BiniruMusicLab.bat does it: the
real pythonw.exe of the base Python, told the venv with __PYVENV_LAUNCHER__ (a uv venv's own pythonw.exe is a console
program: it showed a black window that these tests did not see, 18 Dec).

Needs a COPY of a library (never your own songs) and a free port:

  set MUSICLAB_LIBRARY=<a copy>  &  set MUSICLAB_MODELS=<an empty folder>  &  set MUSICLAB_LORAS=<a copy>
  <ACE-Step-1.5>\\venv_rocm\\Scripts\\python.exe -m tests.e2e_launcher       (from the studio folder)
"""
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes

from app import launcher

PORT = int(os.environ.get("MUSICLAB_TEST_PORT", "7871"))
OK = []
user32 = ctypes.WinDLL("user32")
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def launcher_cmd() -> tuple:
    """Like Start-BiniruMusicLab.bat: (pythonw.exe, extra environment)."""
    base = os.path.join(sys.base_prefix, "pythonw.exe")
    if sys.prefix != sys.base_prefix and os.path.isfile(base):
        return base, {"__PYVENV_LAUNCHER__": os.path.join(sys.prefix, "Scripts", "pythonw.exe")}
    return os.path.join(os.path.dirname(sys.executable), "pythonw.exe"), {}


def visible_windows() -> dict:
    """Every visible top-level window: handle -> (class, title)."""
    out = {}

    def one(h, _):
        if user32.IsWindowVisible(h):
            cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, cls, 256)
            user32.GetWindowTextW(h, title, 256)
            out[h] = (cls.value, title.value)
        return True
    user32.EnumWindows(_ENUM(one), 0)
    return out


def check(what: str, good: bool, extra: str = "") -> None:
    OK.append(good)
    print(f"{'OK  ' if good else 'FOUT'} {what}" + (f"  ({extra})" if extra else ""), flush=True)


def studio(port: int = PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/studio", timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def post(path: str) -> None:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json", "X-Music-Lab": "1"})
    urllib.request.urlopen(req, timeout=5).close()


def until(test, seconds: float):
    end = time.time() + seconds
    while time.time() < end:
        v = test()
        if v:
            return v
        time.sleep(0.5)
    return None


def listener(port: int):
    """PID of the process that listens on the port, or None."""
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def start(answer: str, port: int = PORT, **env) -> subprocess.Popen:
    exe, extra = launcher_cmd()
    e = dict(os.environ, MUSICLAB_PORT=str(port), MUSICLAB_LAUNCHER_TEST=answer, **extra, **env)
    return subprocess.Popen([exe, "-m", "app.launcher"], cwd=launcher.STUDIO, env=e)


def log() -> str:
    with open(launcher.LOG, encoding="utf-8", errors="replace") as f:
        return f.read()


def main():
    lib = os.environ.get("MUSICLAB_LIBRARY") or os.environ.get("ACE_STUDIO_LIBRARY")
    if not lib or os.path.abspath(lib) == os.path.join(launcher.STUDIO, "library"):
        sys.exit("Set MUSICLAB_LIBRARY to a COPY of a library first.")
    if studio() or listener(PORT):
        sys.exit(f"Port {PORT} is in use: stop that first.")

    print("— 1. start, second start, Restart, crash, Quit")
    before = visible_windows()
    first = start("yes")
    seen = {}

    def answers():
        for h, v in visible_windows().items():  # also a window that only flashes
            if h not in before:
                seen[h] = v
        return studio()
    end = time.time() + 180
    s = None
    while time.time() < end and not s:
        s = answers()
        time.sleep(0.1)
    for _ in range(50):  # 5 s more: the studio runs, helpers may start
        answers()
        time.sleep(0.1)
    check("the studio answers", bool(s), s and f"version {s['version']}, boot {s['boot']}")
    check("no new visible window (no black window)", not seen, "; ".join(f"{c} '{t}'" for c, t in seen.values()))
    if not s:
        first.kill()
        return
    check("supervised: Restart is possible", s["supervised"] and s["log"])
    text = log()
    check("log: header, icon, server line", "=== Biniru Music Lab" in text and "icon by the clock: yes" in text
          and "Biniru Music Lab 1." in text and "torch" in text)
    second = start("yes")
    try:
        second.wait(15)
        check("a second start ends by itself", second.returncode == 0, f"exit {second.returncode}")
    except subprocess.TimeoutExpired:
        second.kill()
        check("a second start ends by itself", False, "still running after 15 s")
    check("the first one still runs", first.poll() is None and studio() and studio()["boot"] == s["boot"])

    old = listener(PORT)
    post("/api/studio/restart")
    s2 = until(lambda: (studio() or {}).get("boot") not in (None, s["boot"]) and studio(), 180)
    check("Restart from the page: a new studio", bool(s2), s2 and f"boot {s2['boot']}")
    check("the old studio process is gone", old is not None and not alive(old), f"pid {old}")
    check("log: restart (page)", "=== restart (page) ===" in log())

    # Final review A3 (19 Dec): Restart from the ICON ended the new studio 20 s later. The menu item, sent the way
    # Windows sends a command to the icon's hidden window; then the new studio has to live past those 20 s.
    until(lambda: log().count("=== running ===") >= 2, 30)
    hwnd = user32.FindWindowW(f"{launcher.CLASS}{PORT}", None)
    old = listener(PORT)
    user32.PostMessageW(hwnd, 0x0111, launcher.RESTART_ITEM, 0)  # WM_COMMAND, as if Restart was clicked
    s_icon = until(lambda: (studio() or {}).get("boot") not in (None, s2 and s2["boot"]) and studio(), 180)
    check("Restart from the icon: a new studio", bool(hwnd) and bool(s_icon), s_icon and f"boot {s_icon['boot']}")
    check("log: restart (icon)", "=== restart (icon) ===" in log())
    time.sleep(25)
    later = studio()
    check("the new studio still runs 25 s later", bool(later) and s_icon and later["boot"] == s_icon["boot"]
          and old is not None and not alive(old), later and f"boot {later['boot']}")
    s2 = s_icon or s2

    until(lambda: log().count("=== running ===") >= 3, 30)  # the launcher has seen it run (else: "could not start")
    pid = listener(PORT)
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)  # a crash
    s3 = until(lambda: (studio() or {}).get("boot") not in (None, s2 and s2["boot"]) and studio(), 180)
    text = log()
    check("crash: the message, then started again (answer yes)", bool(s3) and "stopped unexpectedly" in text,
          s3 and f"boot {s3['boot']}")

    pid = listener(PORT)
    post("/api/studio/quit")
    try:
        first.wait(30)
        check("Quit from the page: the launcher ends", first.returncode == 0, f"exit {first.returncode}")
    except subprocess.TimeoutExpired:
        first.kill()
        check("Quit from the page: the launcher ends", False, "still running after 30 s")
    check("the port is free and the studio process is gone", listener(PORT) is None and not alive(pid))
    check("log: quit", "=== quit ===" in log())

    print("— 2. a start that fails (no ACE-Step in the folder)")
    empty = tempfile.mkdtemp(prefix="ace_no_acestep_")
    p = start("no", MUSICLAB_ACE_ROOT=empty)
    try:
        p.wait(120)
        text = log()
        check("the launcher ends", True, f"exit {p.returncode}")
        check("message 'could not start' with the error in it",
              "could not start" in text and "acestep" in text.split("could not start", 1)[1])
    except subprocess.TimeoutExpired:
        p.kill()
        check("the launcher ends", False, "still running after 120 s")

    print("— 3. the port is taken by another program")
    other = PORT + 1
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", other))
        taken.listen(1)  # listens, never answers
        p = start("no", port=other)
        try:
            p.wait(120)
            check("the launcher ends", True, f"exit {p.returncode}")
            check("message: the port is used by another program", f"Port {other} is used by another program" in log())
        except subprocess.TimeoutExpired:
            p.kill()
            check("the launcher ends", False, "still running after 120 s")
    print(f"\n{sum(OK)}/{len(OK)} OK")


if __name__ == "__main__":
    main()
