"""A process with everything it starts, as one Windows job object (v1.2, 22 Dec 2026).

ACE Music v1 Flash's runner starts its model processes itself (the language model, the DiT + decoder), and they hold
the graphics card. Ending only the runner leaves them there, and taskkill /T no longer finds them once the runner is
gone: they still hold its output pipe, so the studio would also wait for them. A job object ends them all at once,
also after the runner has exited (measured 22 Dec with a test runner whose child lived on: 120 s of waiting before).
The launcher (app/launcher.py) does the same for the studio as a whole; jobs inside jobs work since Windows 8.
"""
import ctypes
import subprocess
import threading
from ctypes import wintypes

JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
PROCESS_SET_QUOTA, PROCESS_TERMINATE = 0x0100, 0x0001


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                   "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


try:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _H, _P = wintypes.HANDLE, ctypes.c_void_p
    for _fn, _res, _args in (("CreateJobObjectW", _H, (_P, wintypes.LPCWSTR)),
                             ("SetInformationJobObject", wintypes.BOOL, (_H, ctypes.c_int, _P, wintypes.DWORD)),
                             ("AssignProcessToJobObject", wintypes.BOOL, (_H, _H)),
                             ("TerminateJobObject", wintypes.BOOL, (_H, wintypes.UINT)),
                             ("OpenProcess", _H, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)),
                             ("CloseHandle", wintypes.BOOL, (_H,))):
        getattr(_k32, _fn).restype, getattr(_k32, _fn).argtypes = _res, list(_args)
except (AttributeError, OSError):  # not Windows
    _k32 = None


class ProcessJob:
    """Put a started process in its own job; end() ends it and everything it started, once."""

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.job = None
        self._lock = threading.Lock()
        if _k32 is None:
            return
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            return
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE  # also when the studio dies
        _k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
        handle = _k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, proc.pid)
        ok = bool(handle) and bool(_k32.AssignProcessToJobObject(job, handle))
        if handle:
            _k32.CloseHandle(handle)
        if ok:
            self.job = job
        else:
            _k32.CloseHandle(job)

    def end(self) -> None:
        """Safe to call twice and from two threads (the reader and the watcher both do)."""
        with self._lock:
            if self.job is not None:
                _k32.TerminateJobObject(self.job, 1)
                _k32.CloseHandle(self.job)
                self.job = None
            if self.proc.poll() is None:  # no job (it could not be made): the process itself at least
                self.proc.kill()
