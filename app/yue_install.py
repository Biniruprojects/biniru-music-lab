"""YuE2 + SheetSage2 from the page (19 Dec 2026). "Aangezien dat we heel de ui gebouwd hebben voor ace en yue2, vind
ik wel dat die er alle 2 in zouden moeten": until then YuE2 was a separate install by hand (README).

Starts install\\install_yue2.py in its own process (one at a time), shows how far it is (logs\\yue2-install.json, written
by that script) and stops it at once, with everything it started (uv, Python). What came in
is kept: Install again continues. When it is done the studio needs a restart: YuE2's folder is read at start-up.
"""
import json
import os
import subprocess
import sys
import threading
import time
from typing import Optional

from . import cover, settings
from .settings import STUDIO

SCRIPT = os.path.join(STUDIO, "install", "install_yue2.py")
STATUS = os.path.join(STUDIO, "logs", "yue2-install.json")  # not in the engine folder: see install_yue2.py
LOG = os.path.join(STUDIO, "logs", "install-yue2.log")
CREATE_NO_WINDOW = 0x08000000
FIELDS = ("state", "step", "steps", "label", "done", "total", "mb_s", "eta", "error")


class YueInstall:
    """One model installed from the page. YuE2 is the first; ACE Music v1 Flash (app/flash_install.py) is the same
    button with its own script, status file and folder."""
    name = "YuE2"
    log_name = "install-yue2.log"
    steps = 8

    @staticmethod
    def ready_file() -> str:
        return settings.ENGINE_YUE_READY

    @staticmethod
    def is_available() -> bool:
        return cover.available()

    def __init__(self, script: str = SCRIPT, status: str = STATUS):
        self.script, self.status = script, status
        self.proc: Optional[subprocess.Popen] = None
        self.stopping = False
        self._lock = threading.Lock()  # 19 Dec review: a double click started two installers (the routes run in threads)

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _read(self) -> dict:
        try:
            with open(self.status, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def view(self) -> dict:
        """state: idle, running, done, error or stopped; installed: the files are there (a restart uses them);
        available: the studio uses YuE2 now."""
        data = self._read()
        state = data.get("state") or "idle"
        if state == "running" and not self.running():
            if self.proc is None or self.stopping:
                state = "stopped"  # stopped here, or the studio restarted (Quit ends the installer too)
            else:
                state = "error"
                data["error"] = data.get("error") or (f"The installation stopped (exit code {self.proc.returncode}). "
                                                      f"Try again; logs\\{self.log_name} says why.")
        out = {k: data.get(k) for k in FIELDS}
        out.update(state=state, installed=os.path.isfile(self.ready_file()), available=self.is_available(),
                   stopping=self.stopping and self.running())
        return out

    def start(self) -> dict:
        with self._lock:
            return self._start()

    def _start(self) -> dict:
        if self.running():
            raise ValueError(f"{self.name} is already being installed.")
        if self.is_available():
            raise ValueError(f"{self.name} is already installed.")
        self.stopping = False
        os.makedirs(os.path.dirname(self.status), exist_ok=True)
        with open(self.status, "w", encoding="utf-8") as f:  # no old error or old progress in the page meanwhile
            json.dump({"state": "running", "step": 0, "steps": self.steps, "label": "Starting",
                       "updated": time.time()}, f)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
        # Its output goes to logs\\install-yue2.log, which it opens itself (install_yue2.own_log): a second opening
        # here wrote over its lines (19 Dec).
        self.proc = subprocess.Popen([sys.executable, "-I", "-X", "utf8", self.script], cwd=STUDIO, env=env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=CREATE_NO_WINDOW)
        return self.view()

    def stop(self) -> dict:
        if self.running():
            self.stopping = True
            # /T: uv and the Pythons it started go too (the studio's job object would only end them at Quit)
            taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run([taskkill, "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        return self.view()
