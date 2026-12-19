"""Bouwplan M8a: what this PC is, and what its graphics card is doing while the studio works.

Only sources that answer reliably, and nothing to install: everything goes through ctypes to DLLs that Windows and the
AMD driver already bring.
- torch: the card's name, architecture, total video memory, the HIP (ROCm) version.
- AMD ADL (atiadlxx.dll, part of every AMD driver; the header layout is MIT): load, temperatures, power, fan, clock.
  Measured 17 Dec on the RX 9070: it follows the load within 0.5 s (12 s of matrix work: 39 -> 245 W, hotspot
  46 -> 68 °C, 2560 MHz). ADL also lists the processor's own graphics (adapters 0-4 at bus 119 on the test PC), so the
  card is picked by the PCI bus that torch reports for it.
- Windows GPU counters (pdh.dll, the source of Task Manager): video memory per program, and the load when there is no
  ADL (an NVIDIA card, for instance). 17 Dec: they see ROCm's compute work (engine "Compute 0" at 99 %).
- Windows itself: processor name (registry), memory (GlobalMemoryStatusEx), processor load (GetSystemTimes).
What has no source on a PC is left out, never guessed: the page then says "not available".
"""
import collections
import ctypes as C
import os
import platform
import re
import sys
import threading
import time
from ctypes import wintypes as W
from typing import Callable, Optional

from . import NAME, VERSION

GB = 2 ** 30  # like Task Manager: the "16 GB" of a 16 GiB card
IS_WINDOWS = sys.platform == "win32"


# ======================================================================================== AMD ADL (the driver)
ADL_MAX_PATH = 256
# ADL_PMLOG sensor numbers (adl_defines.h, ADLSensorType)
ADL_SENSORS = {"clock": 1, "mem_clock": 2, "temp_edge": 8, "temp_mem": 9, "fan_rpm": 14, "fan_pct": 15, "load": 19,
               "mem_load": 20, "power_asic": 23, "temp_hotspot": 27, "power": 73}


class _AdapterInfo(C.Structure):
    _fields_ = [("iSize", C.c_int), ("iAdapterIndex", C.c_int), ("strUDID", C.c_char * ADL_MAX_PATH),
                ("iBusNumber", C.c_int), ("iDeviceNumber", C.c_int), ("iFunctionNumber", C.c_int),
                ("iVendorID", C.c_int), ("strAdapterName", C.c_char * ADL_MAX_PATH),
                ("strDisplayName", C.c_char * ADL_MAX_PATH), ("iPresent", C.c_int), ("iExist", C.c_int),
                ("strDriverPath", C.c_char * ADL_MAX_PATH), ("strDriverPathExt", C.c_char * ADL_MAX_PATH),
                ("strPNPString", C.c_char * ADL_MAX_PATH), ("iOSDisplayIndex", C.c_int)]


class _Sensor(C.Structure):
    _fields_ = [("supported", C.c_int), ("value", C.c_int)]


class _PMLog(C.Structure):
    _fields_ = [("size", C.c_int), ("sensors", _Sensor * 256)]


class _Versions(C.Structure):
    _fields_ = [("driver", C.c_char * ADL_MAX_PATH), ("catalyst", C.c_char * ADL_MAX_PATH),
                ("crimson", C.c_char * ADL_MAX_PATH), ("link", C.c_char * ADL_MAX_PATH)]


_ADL_ALLOC = C.CFUNCTYPE(C.c_void_p, C.c_int)
_adl_buffers = []  # ADL asks for memory through this callback (rarely); the buffers must outlive the call


@_ADL_ALLOC
def _adl_alloc(size):
    buf = C.create_string_buffer(size)
    _adl_buffers.append(buf)
    return C.addressof(buf)


class Adl:
    """One AMD card through the driver's ADL. Raises OSError without an AMD driver, LookupError if the card is not
    found on that PCI bus."""

    def __init__(self, bus: int):
        self.dll = C.CDLL("atiadlxx.dll")
        self.ctx = C.c_void_p()
        if self.dll.ADL2_Main_Control_Create(_adl_alloc, 1, C.byref(self.ctx)) != 0:
            raise OSError("ADL did not start")
        n = C.c_int()
        self.dll.ADL2_Adapter_NumberOfAdapters_Get(self.ctx, C.byref(n))
        infos = (_AdapterInfo * max(1, n.value))()
        self.dll.ADL2_Adapter_AdapterInfo_Get(self.ctx, infos, C.sizeof(infos))
        found = [a for a in infos[:n.value] if a.iVendorID == 1002 and a.iBusNumber == bus and a.iPresent]
        if not found:
            raise LookupError(f"no AMD card on PCI bus {bus}")
        self.index = found[0].iAdapterIndex
        self.name = found[0].strAdapterName.decode(errors="replace").strip()
        self.lock = threading.Lock()
        self.supported = set(self.read())

    def read(self) -> dict:
        out = _PMLog()
        out.size = C.sizeof(out)
        with self.lock:
            if self.dll.ADL2_New_QueryPMLogData_Get(self.ctx, self.index, C.byref(out)) != 0:
                return {}
        return {k: out.sensors[i].value for k, i in ADL_SENSORS.items() if out.sensors[i].supported}

    def driver(self) -> str:
        v = _Versions()
        with self.lock:
            if self.dll.ADL2_Graphics_VersionsX2_Get(self.ctx, C.byref(v)) not in (0, 1):  # 1 = ADL_OK_WARNING
                return ""
        crimson = v.crimson.decode(errors="replace").strip()  # the Adrenalin version, what AMD's own app shows
        build = v.driver.decode(errors="replace").strip().split("-")[0]  # "25.10.45.01-260713a-202642C-AMD-…"
        if crimson:
            return f"Adrenalin {crimson}" + (f" ({build})" if build else "")
        return build


# ======================================================================================== Windows GPU counters (PDH)
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2


class _FmtValue(C.Structure):
    _fields_ = [("CStatus", W.DWORD), ("value", C.c_double)]  # the union holds a double with PDH_FMT_DOUBLE


class _FmtItem(C.Structure):
    _fields_ = [("name", C.c_wchar_p), ("FmtValue", _FmtValue)]


_PID_LUID = re.compile(r"pid_(\d+)_luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)_phys_(\d+)")
_LUID = re.compile(r"luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)_phys_(\d+)")
_ENGINE = re.compile(r"luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)_phys_(\d+)_eng_(\d+)_engtype_(.*)$")


class Pdh:
    """Task Manager's GPU counters: memory per program and per card, load per engine."""

    PATHS = {"proc": r"\GPU Process Memory(*)\Dedicated Usage", "card": r"\GPU Adapter Memory(*)\Dedicated Usage",
             "engine": r"\GPU Engine(*)\Utilization Percentage"}

    def __init__(self):
        self.pdh = C.WinDLL("pdh")
        self.query = W.HANDLE()
        if self.pdh.PdhOpenQueryW(None, None, C.byref(self.query)) != 0:
            raise OSError("PDH did not open")
        self.counters = {}
        for key, path in self.PATHS.items():
            h = W.HANDLE()
            if self.pdh.PdhAddEnglishCounterW(self.query, path, None, C.byref(h)) == 0:
                self.counters[key] = h
        if "proc" not in self.counters:
            raise OSError("this Windows has no GPU counters")
        self.lock = threading.Lock()
        self.pdh.PdhCollectQueryData(self.query)  # the load is a rate: it needs two collections

    def _array(self, h) -> list:
        size, count = W.DWORD(0), W.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100, C.byref(size), C.byref(count),
                                                  None)
        if r & 0xFFFFFFFF != PDH_MORE_DATA or not size.value:
            return []
        buf = (C.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100, C.byref(size), C.byref(count),
                                                 buf) != 0:
            return []
        items = C.cast(buf, C.POINTER(_FmtItem))
        return [(items[i].name, items[i].FmtValue.value) for i in range(count.value) if items[i].FmtValue.CStatus in (0, 1)]

    def collect(self) -> dict:
        """{"proc": {(pid, luid): bytes}, "card": {luid: bytes}, "engine": {luid: highest engine %}}"""
        with self.lock:
            self.pdh.PdhCollectQueryData(self.query)
            raw = {k: self._array(h) for k, h in self.counters.items()}
        out = {"proc": {}, "card": {}, "engine": {}}
        for name, v in raw.get("proc", []):
            m = _PID_LUID.search(name or "")
            if m:
                key = (int(m.group(1)), m.group(2))
                out["proc"][key] = out["proc"].get(key, 0.0) + v
        for name, v in raw.get("card", []):
            m = _LUID.search(name or "")
            if m:
                out["card"][m.group(1)] = out["card"].get(m.group(1), 0.0) + v
        engines = {}
        for name, v in raw.get("engine", []):
            m = _ENGINE.search(name or "")
            if m:  # Task Manager: per engine the sum over all programs, then the busiest engine
                key = (m.group(1), m.group(3))
                engines[key] = engines.get(key, 0.0) + v
        for (luid, _eng), v in engines.items():
            out["engine"][luid] = max(out["engine"].get(luid, 0.0), min(100.0, v))
        return out


# ======================================================================================== Windows: programs, CPU, RAM
class _ProcEntry(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_void_p), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", C.c_long), ("dwFlags", W.DWORD),
                ("szExeFile", C.c_wchar * 260)]


def processes() -> dict:
    """pid -> (parent pid, exe name). Empty when Windows does not answer."""
    if not IS_WINDOWS:
        return {}
    k32 = C.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = W.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == W.HANDLE(-1).value:
        return {}
    out = {}
    try:
        e = _ProcEntry()
        e.dwSize = C.sizeof(e)
        ok = k32.Process32FirstW(snap, C.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = k32.Process32NextW(snap, C.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def family(root: int, procs: dict) -> set:
    """root and every process it started, and theirs (YuE2 and SheetSage2 run as subprocesses of the studio)."""
    kids = collections.defaultdict(list)
    for pid, (parent, _exe) in procs.items():
        if pid != parent:
            kids[parent].append(pid)
    out, todo = set(), [root]
    while todo:
        p = todo.pop()
        if p not in out:
            out.add(p)
            todo.extend(kids.get(p, []))
    return out


class _UnicodeString(C.Structure):
    _fields_ = [("Length", W.USHORT), ("MaximumLength", W.USHORT), ("Buffer", C.c_void_p)]


def command_line(pid: int) -> str:
    """Another program's command line (Windows 8.1+), or "" when Windows does not allow it (system programs)."""
    if not IS_WINDOWS:
        return ""
    k32 = C.WinDLL("kernel32")
    k32.OpenProcess.restype = W.HANDLE
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = (C.c_byte * 8192)()
        need = W.ULONG()
        if C.WinDLL("ntdll").NtQueryInformationProcess(h, 60, buf, C.sizeof(buf), C.byref(need)) != 0:
            return ""  # 60 = ProcessCommandLineInformation
        us = _UnicodeString.from_buffer(buf)
        return C.wstring_at(us.Buffer, us.Length // 2) if us.Buffer and us.Length else ""
    finally:
        k32.CloseHandle(h)


# Names people know, for the programs that usually hold video memory on a Windows PC.
KNOWN = {"dwm.exe": "Windows desktop", "explorer.exe": "Windows Explorer", "csrss.exe": "Windows",
         "msedge.exe": "Edge", "msedgewebview2.exe": "Edge WebView (apps)", "chrome.exe": "Chrome",
         "firefox.exe": "Firefox", "brave.exe": "Brave", "opera.exe": "Opera", "vivaldi.exe": "Vivaldi",
         "discord.exe": "Discord", "steam.exe": "Steam", "steamwebhelper.exe": "Steam", "obs64.exe": "OBS",
         "radeonsoftware.exe": "AMD Software", "amdrsserv.exe": "AMD Software", "amdrssrcext.exe": "AMD Software",
         "windowsterminal.exe": "Windows Terminal", "code.exe": "VS Code", "unrealeditor.exe": "Unreal Editor",
         "blender.exe": "Blender", "spotify.exe": "Spotify", "teams.exe": "Teams", "ms-teams.exe": "Teams",
         "searchhost.exe": "Windows search", "startmenuexperiencehost.exe": "Windows start menu",
         "textinputhost.exe": "Windows", "shellexperiencehost.exe": "Windows", "widgets.exe": "Windows widgets",
         "phoneexperiencehost.exe": "Phone Link", "claude.exe": "Claude"}
_PY = re.compile(r"python[w]?(3[\d.]*)?\.exe$", re.I)


def label(pid: int, exe: str, cmdline: Optional[Callable[[int], str]] = None) -> str:
    """A name for a program that holds video memory. Python programs say which script (ComfyUI is one)."""
    low = (exe or "").lower()
    if low in KNOWN:
        return KNOWN[low]
    if _PY.search(low):
        cmd = (cmdline or command_line)(pid)
        if "comfyui" in cmd.lower():
            return "ComfyUI"
        m = re.search(r'(?:^|\s)-m\s+([\w.]+)', cmd) or re.search(r'([^\\/"\s]+\.py)\b', cmd)
        return f"Python: {m.group(1)}" if m else "Python"
    return re.sub(r"\.exe$", "", exe or f"Program {pid}", flags=re.I)


class _MemStatus(C.Structure):
    _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD), ("ullTotalPhys", C.c_ulonglong),
                ("ullAvailPhys", C.c_ulonglong), ("ullTotalPageFile", C.c_ulonglong),
                ("ullAvailPageFile", C.c_ulonglong), ("ullTotalVirtual", C.c_ulonglong),
                ("ullAvailVirtual", C.c_ulonglong), ("ullAvailExtendedVirtual", C.c_ulonglong)]


def memory() -> Optional[tuple]:
    """(total GB, in use GB) of the PC's memory."""
    if not IS_WINDOWS:
        return None
    m = _MemStatus()
    m.dwLength = C.sizeof(m)
    if not C.windll.kernel32.GlobalMemoryStatusEx(C.byref(m)):
        return None
    return m.ullTotalPhys / GB, (m.ullTotalPhys - m.ullAvailPhys) / GB


class _CpuClock:
    """Processor load between two calls, from GetSystemTimes (idle / kernel / user time)."""

    def __init__(self):
        self.last = self._times()

    @staticmethod
    def _times():
        if not IS_WINDOWS:
            return None
        idle, kernel, user = W.FILETIME(), W.FILETIME(), W.FILETIME()
        if not C.windll.kernel32.GetSystemTimes(C.byref(idle), C.byref(kernel), C.byref(user)):
            return None
        v = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime  # noqa: E731
        return v(idle), v(kernel), v(user)

    def load(self) -> Optional[float]:
        now = self._times()
        last, self.last = self.last, now
        if not now or not last:
            return None
        idle, total = now[0] - last[0], (now[1] - last[1]) + (now[2] - last[2])  # kernel time includes idle
        return round(100.0 * (1 - idle / total), 1) if total > 0 else None


def processor_name() -> str:
    if IS_WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    return platform.processor()


def windows_name() -> str:
    if not IS_WINDOWS:
        return platform.platform()
    v = sys.getwindowsversion()
    return f"Windows {'11' if v.build >= 22000 else platform.release()} (build {v.build})"


# ======================================================================================== the monitor
SAMPLE_EVERY = 1.0   # seconds
KEEP_SECONDS = 180   # the page draws the last 3 minutes
AWAKE_SECONDS = 10   # after the page last asked; with nobody looking and no job, nothing is read


class Monitor:
    """Reads the card once a second while a job runs or the page is looking, keeps the last 3 minutes, and sums up
    each job (peaks, power, energy). Every source is optional: what a PC does not have is simply missing."""

    def __init__(self, sources: Optional[dict] = None, pid: Optional[int] = None, clock=time.time,
                 background: bool = True):
        self.pid = pid or os.getpid()
        self.clock = clock
        self.background = background  # False (tests): only read when asked, no thread of its own
        self.lock = threading.Lock()
        self.samples = collections.deque(maxlen=int(KEEP_SECONDS / SAMPLE_EVERY) + 5)
        self.awake_until = 0.0
        self.job = None          # (job id, start time) of the job being measured
        self.luid = None
        self._info = None
        self.src = sources if sources is not None else self._open_sources()
        self._cpu = _CpuClock()
        self._thread = None

    # ---------------------------------------------------------------- sources
    def _open_sources(self) -> dict:
        src = {"torch": None, "adl": None, "pdh": None, "problems": []}
        try:
            import torch
            if torch.cuda.is_available():
                src["torch"] = torch
        except Exception as e:  # noqa: BLE001
            src["problems"].append(f"PyTorch: {e}")
        if IS_WINDOWS:
            if src["torch"] is not None:
                try:
                    bus = src["torch"].cuda.get_device_properties(0).pci_bus_id
                    src["adl"] = Adl(bus)
                except (OSError, LookupError, AttributeError) as e:
                    src["problems"].append(f"AMD driver (ADL): {e}")
            try:
                src["pdh"] = Pdh()
            except OSError as e:
                src["problems"].append(f"Windows GPU counters: {e}")
        return src

    def sources(self) -> dict:
        """What this PC can tell, for the page's "read from" line."""
        return {"adl": self.src.get("adl") is not None, "pdh": self.src.get("pdh") is not None,
                "torch": self.src.get("torch") is not None, "problems": list(self.src.get("problems", []))}

    # ---------------------------------------------------------------- what this PC is (read once)
    def info(self) -> dict:
        if self._info is not None:
            return self._info
        rows = {}
        torch = self.src.get("torch")
        if torch is not None:
            p = torch.cuda.get_device_properties(0)
            rows["gpu"] = p.name
            arch = getattr(p, "gcnArchName", "") or ""
            rows["arch"] = arch.split(":")[0]
            rows["vram_gb"] = round(p.total_memory / GB, 1)
            hip = getattr(torch.version, "hip", None)
            rows["runtime"] = f"ROCm (HIP {hip.split('-')[0]})" if hip else f"CUDA {torch.version.cuda}"
            rows["torch"] = torch.__version__
        adl = self.src.get("adl")
        if adl is not None:
            rows["driver"] = adl.driver()
            rows["sensors"] = sorted(adl.supported)
        rows["cpu"] = processor_name()
        rows["threads"] = os.cpu_count()
        mem = memory()
        if mem:
            rows["ram_gb"] = round(mem[0], 1)
        rows["os"] = windows_name()
        rows["python"] = platform.python_version()
        self._info = rows
        return rows

    # ---------------------------------------------------------------- one reading
    def _studio_luid(self, pdh_data: dict) -> Optional[str]:
        """The card the studio works on, in Windows' counters: the one where its own process holds memory (torch
        has its context there). The processor's own graphics has another id."""
        if self.luid:
            return self.luid
        own = {luid: v for (pid, luid), v in pdh_data["proc"].items() if pid == self.pid and v > 0}
        if own:
            self.luid = max(own, key=own.get)
        return self.luid

    def read(self) -> dict:
        """One reading now: {"t", "load", "temp_edge", "temp_hotspot", "temp_mem", "power", "fan_rpm", "clock",
        "vram_used", "vram_studio", "cpu", "ram_used"} — only what has a source."""
        s = {"t": round(self.clock(), 2)}
        adl = self.src.get("adl")
        if adl is not None:
            a = adl.read()
            for k in ("load", "temp_edge", "temp_hotspot", "temp_mem", "fan_rpm", "clock"):
                if k in a:
                    s[k] = a[k]
            if "power" in a or "power_asic" in a:
                s["power"] = a.get("power", a.get("power_asic"))
        pdh = self.src.get("pdh")
        if pdh is not None:
            d = pdh.collect()
            luid = self._studio_luid(d)
            if luid:
                if luid in d["card"]:
                    s["vram_used"] = round(d["card"][luid] / GB, 2)
                ours = family(self.pid, processes())
                s["vram_studio"] = round(sum(v for (pid, l), v in d["proc"].items() if l == luid and pid in ours) / GB,
                                         2)
                if "load" not in s and luid in d["engine"]:
                    s["load"] = round(d["engine"][luid])
        cpu = self._cpu.load()
        if cpu is not None:
            s["cpu"] = cpu
        mem = memory()
        if mem:
            s["ram_used"] = round(mem[1], 1)
        return s

    def vram(self) -> dict:
        """Who uses the card's memory right now: the studio, and every other program (grouped by name)."""
        info = self.info()
        out = {"total_gb": info.get("vram_gb"), "studio_gb": None, "others": [], "others_gb": None, "used_gb": None}
        pdh = self.src.get("pdh")
        if pdh is None:
            return out
        d = pdh.collect()
        luid = self._studio_luid(d)
        if not luid:
            return out
        procs = processes()
        ours = family(self.pid, procs)
        groups = {}
        studio = 0.0
        for (pid, l), v in d["proc"].items():
            if l != luid or v <= 0:
                continue
            if pid in ours:
                studio += v
                continue
            name = label(pid, procs.get(pid, (0, ""))[1])
            g = groups.setdefault(name, [0.0, 0])
            g[0] += v
            g[1] += 1
        others = sorted(({"name": k, "gb": round(v / GB, 2), "count": n} for k, (v, n) in groups.items()),
                        key=lambda x: -x["gb"])
        # Per program, memory that programs share is counted with each of them (17 Dec: the programs added up to
        # 2.8 GB on a card that had 1.66 GB in use). So "the others" = the card's own total minus the studio; the
        # list per program only says who they are.
        used = d["card"].get(luid)
        out.update(studio_gb=round(studio / GB, 2), others=[o for o in others if o["gb"] >= 0.05],
                   used_gb=round(used / GB, 2) if used is not None else None,
                   others_gb=round(max(0.0, used - studio) / GB, 2) if used is not None else None)
        return out

    # ---------------------------------------------------------------- the sampler
    def start(self) -> None:
        if self._thread is None and self.background:
            self._thread = threading.Thread(target=self._loop, name="hardware-monitor", daemon=True)
            self._thread.start()

    def wake(self) -> None:
        """The page is looking: keep reading for a while."""
        self.awake_until = self.clock() + AWAKE_SECONDS
        self.start()

    def _awake(self) -> bool:
        return self.job is not None or self.clock() < self.awake_until

    def _loop(self) -> None:
        while True:
            t0 = time.time()
            if self._awake():
                self.tick()
            time.sleep(max(0.05, SAMPLE_EVERY - (time.time() - t0)))

    def tick(self) -> dict:
        try:
            s = self.read()
        except Exception as e:  # noqa: BLE001  a source that breaks halfway must not stop the studio
            print(f"[music-lab] hardware reading failed: {e}", flush=True)
            return {}
        with self.lock:
            self.samples.append(s)
        return s

    def latest(self) -> dict:
        with self.lock:
            return dict(self.samples[-1]) if self.samples else {}

    def history(self) -> list:
        with self.lock:
            return list(self.samples)

    # ---------------------------------------------------------------- one job
    def job_start(self, job_id: str) -> None:
        self.job = (job_id, self.clock())
        self.start()
        self.tick()

    def job_end(self) -> dict:
        """Sum up the readings since job_start. {} when there were none (no source on this PC)."""
        if self.job is None:
            return {}
        self.tick()
        _job_id, start = self.job
        self.job = None
        with self.lock:
            rows = [s for s in self.samples if s["t"] >= start - 0.01]
        return summarize(rows)


def summarize(rows: list) -> dict:
    """Peaks, averages and energy of a list of readings (in time order)."""
    if not rows:
        return {}
    out = {"seconds": round(rows[-1]["t"] - rows[0]["t"], 1), "samples": len(rows)}
    peak = lambda k: max((r[k] for r in rows if k in r), default=None)  # noqa: E731
    for key, name in (("vram_studio", "vram_studio_gb"), ("vram_used", "vram_card_gb"), ("temp_hotspot", "temp_hotspot"),
                      ("temp_edge", "temp_edge"), ("temp_mem", "temp_mem"), ("power", "power_max")):
        v = peak(key)
        if v is not None:
            out[name] = v
    # Other programs at the same moment (M8b review 17 Dec: "model VRAM, other VRAM, total VRAM" apart, so a result
    # on a card with ComfyUI open can be told from one without).
    others = [r["vram_used"] - r["vram_studio"] for r in rows if "vram_used" in r and "vram_studio" in r]
    if others:
        out["vram_others_gb"] = round(max(0.0, max(others)), 2)
    loads = [r["load"] for r in rows if "load" in r]
    if loads:
        out["load_avg"] = round(sum(loads) / len(loads))
    pw = [(r["t"], r["power"]) for r in rows if "power" in r]
    if len(pw) >= 2:
        joules = sum((t2 - t1) * (p1 + p2) / 2 for (t1, p1), (t2, p2) in zip(pw, pw[1:]))
        span = pw[-1][0] - pw[0][0]
        out["power_avg"] = round(joules / span) if span > 0 else pw[-1][1]
        out["energy_wh"] = round(joules / 3600, 2)
    return out


def system_text(info: dict, sources: dict, extra: Optional[dict] = None) -> str:
    """The "Copy system info" block: plain text for a bug report or a forum post. No paths, no names."""
    lines = [f"{NAME} {VERSION} system info"]
    add = lambda k, v: v not in (None, "", []) and lines.append(f"{k}: {v}")  # noqa: E731
    add("Graphics card", info.get("gpu"))
    add("Architecture", info.get("arch"))
    add("Video memory", f"{info['vram_gb']} GB" if info.get("vram_gb") else None)
    add("Driver", info.get("driver"))
    add("Runtime", info.get("runtime"))
    add("PyTorch", info.get("torch"))
    for k, v in (extra or {}).items():
        add(k, v)
    add("Processor", f"{info.get('cpu')} ({info.get('threads')} threads)" if info.get("cpu") else None)
    add("Memory", f"{info['ram_gb']} GB" if info.get("ram_gb") else None)
    add("System", info.get("os"))
    add("Python", info.get("python"))
    read = [n for k, n in (("adl", "AMD driver (ADL)"), ("pdh", "Windows GPU counters"), ("torch", "PyTorch"))
            if sources.get(k)]
    add("Sensors read from", ", ".join(read))
    return "\n".join(lines)
