"""Biniru Music Lab without a black window (M11): starts the studio in the background and puts an icon by the clock, like
Folding@home. Start-BiniruMusicLab.bat runs this with pythonw.exe (no console). Standard library + ctypes only: pystray
is LGPL, and an icon with a menu is all this needs. Windows only, like the rest of the studio.

The studio itself (app.server) runs as a child process without a window. Everything it prints goes to
logs/music-lab.log; the page has "Copy log". Its exit code says what comes next: 0 = Quit, 3 = Restart, 4 = the port
is taken, anything else = it stopped by itself (then a message with the last lines of the log).

Every process the studio starts (YuE2, downloads, ffmpeg) runs in one Windows job object: Quit and Restart end those
too, and nothing keeps running on the graphics card once the icon is gone.
"""
import ctypes
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from ctypes import wintypes

from . import NAME, VERSION
from .settings import STUDIO, load

QUIT, RESTART, PORT_TAKEN = 0, 3, 4  # exit codes of app.server (server.main)
LOGS = os.path.join(STUDIO, "logs")
LOG = os.path.join(LOGS, "music-lab.log")
PREVIOUS = os.path.join(LOGS, "music-lab.previous.log")
ICON = os.path.join(STUDIO, "web", "icon.ico")
CLASS = "BiniruMusicLabTray"
# The launcher test (tests/e2e_launcher.py): message boxes go to the log with an answer, no browser opens
TEST = os.environ.get("MUSICLAB_LAUNCHER_TEST", "")  # "" or the answer to every message: "yes" / "no"

# ------------------------------------------------------------------------------------------------ Windows, via ctypes
user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
WM_NULL, WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_LBUTTONUP, WM_RBUTTONUP = 0x0000, 0x0002, 0x0010, 0x0111, 0x0202, 0x0205
WM_TRAY, WM_OPEN = 0x8001, 0x8002  # WM_APP + n: a click on the icon; "open the page" from a second start
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x80, 0x100
MB_YESNO, MB_ICONERROR, MB_ICONWARNING, MB_SETFOREGROUND, MB_TOPMOST = 0x4, 0x10, 0x30, 0x10000, 0x40000
IDYES = 6
CREATE_NO_WINDOW = 0x08000000
ERROR_ALREADY_EXISTS = 183
OPEN, RESTART_ITEM, SHOW_LOG, QUIT_ITEM = 1, 2, 3, 4  # menu items


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                   "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
PROCESS_SET_QUOTA, PROCESS_TERMINATE = 0x0100, 0x0001


def _sig(fn, restype, *argtypes):
    fn.restype, fn.argtypes = restype, list(argtypes)


H, P = wintypes.HANDLE, ctypes.c_void_p
_sig(kernel32.CreateJobObjectW, H, P, wintypes.LPCWSTR)
_sig(kernel32.SetInformationJobObject, wintypes.BOOL, H, ctypes.c_int, P, wintypes.DWORD)
_sig(kernel32.AssignProcessToJobObject, wintypes.BOOL, H, H)
_sig(kernel32.TerminateJobObject, wintypes.BOOL, H, wintypes.UINT)
_sig(kernel32.OpenProcess, H, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_sig(kernel32.CloseHandle, wintypes.BOOL, H)
_sig(kernel32.CreateMutexW, H, P, wintypes.BOOL, wintypes.LPCWSTR)
_sig(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
_sig(user32.DefWindowProcW, LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.RegisterClassW, wintypes.ATOM, ctypes.POINTER(WNDCLASSW))
_sig(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, P)
_sig(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.FindWindowW, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
_sig(user32.PostMessageW, wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.GetMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
_sig(user32.TranslateMessage, wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wintypes.MSG))
_sig(user32.PostQuitMessage, None, ctypes.c_int)
_sig(user32.RegisterWindowMessageW, wintypes.UINT, wintypes.LPCWSTR)
_sig(user32.LoadImageW, H, wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
     wintypes.UINT)
_sig(user32.LoadIconW, wintypes.HICON, wintypes.HINSTANCE, P)
_sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_sig(user32.CreatePopupMenu, wintypes.HMENU)
_sig(user32.AppendMenuW, wintypes.BOOL, wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
_sig(user32.SetMenuDefaultItem, wintypes.BOOL, wintypes.HMENU, wintypes.UINT, wintypes.UINT)
_sig(user32.TrackPopupMenu, ctypes.c_int, wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     wintypes.HWND, P)
_sig(user32.DestroyMenu, wintypes.BOOL, wintypes.HMENU)
_sig(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
_sig(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.MessageBoxW, ctypes.c_int, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
_sig(shell32.Shell_NotifyIconW, wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))


def message(text: str, flags: int = 0) -> int:
    """A Windows message box on top of everything (there is no window of ours to put it on)."""
    if TEST:
        with open(LOG, "ab") as f:
            f.write(("=== MESSAGE: " + text.replace("\n", " | ") + " ===\n").encode("utf-8"))
        return IDYES if TEST == "yes" else 7
    return user32.MessageBoxW(None, text, NAME, flags | MB_SETFOREGROUND | MB_TOPMOST)


def browse(url: str) -> None:
    if not TEST:
        webbrowser.open(url)


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # colour codes some libraries print, also into a file


def log_tail(lines: int = 14) -> str:
    """The last lines the studio printed in its last start (not the launcher's own === lines), for a message box."""
    try:
        with open(LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16000))
            text = ANSI.sub("", f.read().decode("utf-8", "replace"))
    except OSError:
        return "(no log)"
    text = text.rsplit(f"=== {NAME} ", 1)[-1].split("\n", 1)[-1] if f"=== {NAME} " in text else text
    rows = [r.rstrip() for r in text.splitlines() if r.strip() and not r.startswith("=== ")][-lines:]
    return "\n".join(r if len(r) <= 160 else r[:159] + "…" for r in rows) or "(the studio printed nothing)"


def show_log() -> None:
    """The log in Notepad (or what opens .log files here)."""
    if not TEST and os.path.isfile(LOG):
        os.startfile(LOG)


# ---------------------------------------------------------------------------------------------------- the launcher
class Launcher:
    def __init__(self):
        self.port = load()["port"]
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc = None
        self.job = None
        self.log = None
        self.ready = False
        self.open_when_ready = True
        self.cls = f"{CLASS}{self.port}"  # one launcher per port: a second studio on another port is its own
        self.stopping = None  # QUIT or RESTART: what the icon asked for
        self.hwnd = None
        self.icon = None
        self._lock = threading.Lock()
        self._last_open = 0.0
        self._proc_ref = WNDPROC(self._wndproc)  # kept: ctypes must not free the callback
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

    # ---------------------------------------------------------------- the studio process
    def _python(self) -> tuple:
        """(program, extra environment) for the studio: the same Python environment as this launcher, as a console
        program (its console stays hidden: CREATE_NO_WINDOW below). In a venv that is the real python.exe of the
        Python the venv was made from, told which venv to use (__PYVENV_LAUNCHER__, what the venv's own launcher
        does): the venv's own python.exe is only a launcher, and a launcher without a console gave its child a new,
        visible one (18 Dec, uv-made venvs)."""
        base = os.path.join(sys.base_prefix, "python.exe")
        venv_py = os.path.join(sys.prefix, "Scripts", "python.exe")
        if sys.prefix != sys.base_prefix and os.path.isfile(base) and os.path.isfile(venv_py):
            return base, {"__PYVENV_LAUNCHER__": venv_py}
        here = os.path.dirname(sys.executable)
        for name in ("python.exe", os.path.basename(sys.executable)):
            if os.path.isfile(os.path.join(here, name)):
                return os.path.join(here, name), {}
        return sys.executable, {}

    def _write(self, line: str) -> None:
        if self.log:
            self.log.write((line + "\n").encode("utf-8"))

    def _start(self) -> None:
        self._write(f"=== {NAME} {VERSION} · {time.strftime('%Y-%m-%d %H:%M:%S')} · Python {platform.python_version()}"
                    f" · Windows {platform.version()} ===")
        program, extra = self._python()
        env = {k: v for k, v in os.environ.items() if k != "__PYVENV_LAUNCHER__"}
        env.update(extra, MUSICLAB_SUPERVISED="1", MUSICLAB_LOG=LOG, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
                   NO_COLOR="1", LOGURU_COLORIZE="NO")
        self.proc = subprocess.Popen([program, "-u", "-m", "app.server"], cwd=STUDIO, env=env,
                                     stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                                     creationflags=CREATE_NO_WINDOW)
        # One job object per run: ending it ends the studio and everything it started
        self.job = kernel32.CreateJobObjectW(None, None)
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(self.job, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                         ctypes.sizeof(info))
        handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, self.proc.pid)
        if handle:
            kernel32.AssignProcessToJobObject(self.job, handle)
            kernel32.CloseHandle(handle)

    def _end_job(self, job=None) -> None:
        """Whatever the studio left running (a YuE2 render, a download) ends with it. With a job: only when that run
        is still the current one (a restart may have started the next run already)."""
        with self._lock:
            if self.job and (job is None or self.job == job):
                kernel32.TerminateJobObject(self.job, 1)
                kernel32.CloseHandle(self.job)
                self.job = None

    def _answers(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/api/studio", timeout=2) as r:
                return json.loads(r.read().decode("utf-8")).get("name") == NAME
        except Exception:  # noqa: BLE001  not (yet) listening
            return False

    def _wait_ready(self) -> bool:
        """True as soon as the studio answers; False when it ended before that."""
        while self.proc.poll() is None:
            if self._answers():
                return True
            time.sleep(0.5)
        return False

    def supervise(self) -> None:
        """Runs in its own thread: start, wait, restart when asked, report when it stops by itself."""
        try:
            while True:
                self.ready = False
                self._tip(f"{NAME} · starting…")
                self._start()
                if self._wait_ready():
                    self.ready = True
                    self._write("=== running ===")
                    self._tip(f"{NAME} · running")
                    if self.open_when_ready:
                        self.open_when_ready = False
                        browse(self.url)
                code = self.proc.wait()
                self._end_job()
                asked, self.stopping = self.stopping, None
                if asked == RESTART or (asked is None and code == RESTART):
                    self._write(f"=== restart ({'icon' if asked else 'page'}) ===")
                    continue
                if asked == QUIT or code == QUIT:
                    self._write("=== quit ===")
                    break
                self._write(f"=== the studio stopped by itself (exit code {code}) ===")
                if code == PORT_TAKEN:
                    message(f"Port {self.port} is used by another program, so {NAME} cannot start.\n\n"
                            f"Close that program, or give {NAME} another port: \"port\": {self.port + 1} in settings.json "
                            f"in the studio folder.", MB_ICONERROR)
                    break
                if not self.ready:
                    if message(f"{NAME} could not start.\n\nThe last lines of the log:\n\n{log_tail()}\n\n"
                               f"Open the whole log?", MB_YESNO | MB_ICONERROR) == IDYES:
                        show_log()
                    break
                if message(f"{NAME} stopped unexpectedly.\n\nThe last lines of the log:\n\n{log_tail()}\n\n"
                           f"The whole log: logs\\music-lab.log in the studio folder.\n\nStart it again?",
                           MB_YESNO | MB_ICONERROR) != IDYES:
                    break
        except Exception as e:  # noqa: BLE001  never vanish without a word
            self._write(f"=== launcher error: {e!r} ===")
            message(f"{NAME}: the launcher failed.\n\n{e!r}", MB_ICONERROR)
            self._end_job()
        finally:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _queue(self) -> tuple:
        """(running, waiting) jobs, for the question before Quit or Restart."""
        try:
            with urllib.request.urlopen(self.url + "/api/queue", timeout=3) as r:
                q = json.loads(r.read().decode("utf-8"))
            return (sum(j.get("state") == "running" for j in q), sum(j.get("state") == "queued" for j in q))
        except Exception:  # noqa: BLE001
            return (0, 0)

    def stop(self, code: int) -> None:
        """Quit or Restart from the icon. Asks the studio first (it saves the line of jobs), ends it after 20 s."""
        if self.stopping is not None or self.proc is None:
            return
        word = "Quit" if code == QUIT else "Restart"
        running, waiting = self._queue()
        if running:
            later = "next time you start it" if code == QUIT else "after the restart"
            text = (f"A song is being made right now. It starts again from the beginning {later}"
                    + (f"; the {waiting} waiting stay in line." if waiting else ".") + f"\n\n{word} anyway?")
            if message(text, MB_YESNO | MB_ICONWARNING) != IDYES:
                return
        self.stopping = code
        # Final review A3 (19 Dec): Restart from the icon ended the NEW studio after 20 s. The loop below watched
        # self.proc, and supervise() puts the new run there as soon as the old one has stopped. So: this run only.
        proc, job = self.proc, self.job
        self._tip(f"{NAME} · {'stopping' if code == QUIT else 'restarting'}…")
        try:
            req = urllib.request.Request(self.url + ("/api/studio/quit" if code == QUIT else "/api/studio/restart"),
                                         data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json", "X-Music-Lab": "1"})
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:  # noqa: BLE001  it does not answer: end it below
            pass
        deadline = time.time() + 20
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if proc.poll() is None:
            self._end_job(job)

    # ---------------------------------------------------------------- the icon by the clock
    def _tip(self, text: str) -> None:
        if self.hwnd:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid(text)))

    def _nid(self, tip: str = NAME) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID = self.hwnd, 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage, nid.hIcon = WM_TRAY, self.icon
        nid.szTip = tip[:127]
        return nid

    def _menu(self) -> None:
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, OPEN, f"Open {NAME}")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, RESTART_ITEM, "Restart")
        user32.AppendMenuW(menu, MF_STRING, SHOW_LOG, "Show the log")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, QUIT_ITEM, "Quit")
        user32.SetMenuDefaultItem(menu, OPEN, 0)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # else the menu does not close when you click elsewhere
        choice = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD, pt.x, pt.y, 0,
                                       self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        self._do(choice)

    def _do(self, choice: int) -> None:
        """A menu item. Also reachable as WM_COMMAND (tests/e2e_launcher.py uses that for Restart)."""
        if choice == OPEN:
            self.open_page()
        elif choice == RESTART_ITEM:
            threading.Thread(target=self.stop, args=(RESTART,), daemon=True).start()
        elif choice == SHOW_LOG:
            show_log()
        elif choice == QUIT_ITEM:
            threading.Thread(target=self.stop, args=(QUIT,), daemon=True).start()

    def open_page(self) -> None:
        if time.time() - self._last_open < 1.5:  # a double-click on the icon is two clicks: one tab
            return
        self._last_open = time.time()
        if self.ready:
            browse(self.url)
        else:
            self.open_when_ready = True  # still starting: it opens by itself in a moment

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam == WM_LBUTTONUP:
                self.open_page()
            elif lparam == WM_RBUTTONUP:
                self._menu()
            return 0
        if msg == WM_OPEN:
            self.open_page()
            return 0
        if msg == WM_COMMAND:
            self._do(wparam & 0xFFFF)
            return 0
        if msg == self._taskbar_created:  # Explorer restarted: the icon has to be added again
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid()))
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._proc_ref, hinst, self.cls
        user32.RegisterClassW(ctypes.byref(wc))
        # A hidden ordinary window, not a message-only one: those miss "TaskbarCreated"
        self.hwnd = user32.CreateWindowExW(0, self.cls, NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
        size = user32.GetSystemMetrics(49)  # SM_CXSMICON: 16 at 100 %, 24 at 150 %
        self.icon = user32.LoadImageW(None, ICON, 1, size, size, 0x10) if os.path.isfile(ICON) else None
        if not self.icon:
            self.icon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid(f"{NAME} · starting…")))
        os.makedirs(LOGS, exist_ok=True)
        if os.path.isfile(LOG):
            os.replace(LOG, PREVIOUS)  # one run back stays readable
        self.log = open(LOG, "ab", buffering=0)
        self._write(f"=== icon by the clock: {'yes' if added else 'FAILED'} ===")
        threading.Thread(target=self.supervise, name="supervise", daemon=True).start()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._end_job()
        self.log.close()


_MUTEX = None  # held until this process ends


def _already_running(launcher: "Launcher") -> bool:
    """A launcher runs already (a second double-click): ask it to open the page, then stop here."""
    global _MUTEX
    _MUTEX = kernel32.CreateMutexW(None, False, f"Local\\BiniruMusicLab{launcher.port}")
    if ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
        return False
    for _ in range(50):  # the first one may still be making its window
        hwnd = user32.FindWindowW(launcher.cls, None)
        if hwnd:
            user32.PostMessageW(hwnd, WM_OPEN, 0, 0)
            return True
        time.sleep(0.1)
    browse(launcher.url)
    return True


def remember_picked() -> str:
    """The ACE-Step folder chosen in the start file's folder window (final review I2): kept in settings.json, so the
    next start finds it by itself. Checked like the Settings page does (app/settings.py). Returns why not, or ""."""
    picked = os.environ.pop("MUSICLAB_PICKED_ACE", "")
    if not picked:
        return ""
    from . import settings
    why = settings.check("ace_root", os.path.normpath(picked))
    if why:
        return why
    try:
        settings.save({"ace_root": picked})
    except (OSError, ValueError) as e:
        return str(e)
    return ""


def main() -> None:
    try:
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # sharp icon and messages
    except (AttributeError, OSError):
        pass
    why = remember_picked()
    if why:  # it runs this time from the folder chosen; it is only not remembered
        message(f"{NAME} starts from the folder you chose, but cannot remember it for next time:\n\n{why}",
                MB_ICONWARNING)
    launcher = Launcher()
    if _already_running(launcher):
        return
    try:
        with urllib.request.urlopen(launcher.url + "/api/status", timeout=2):
            pass
        # Something answers on the port without a launcher: a studio started by hand. Just open the page.
        browse(launcher.url)
        return
    except Exception:  # noqa: BLE001  the port is free (or something else holds it: the studio says so)
        pass
    launcher.run()


if __name__ == "__main__":
    main()
