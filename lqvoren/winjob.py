"""Child processes that end with lqvoren, whatever way lqvoren ends.

An engine holds gigabytes of VRAM. If lqvoren is ended from the Task Manager, crashes, or (later) runs without a console
window, nothing would stop the engine it started: it keeps the card and, behind the gateway, sits on a random port
where nobody looks for it. A Windows job object with "kill on close" fixes that at the root: the job's handle is held
by this process only, so when this process is gone, for any reason, Windows ends every process in the job.

Elsewhere (Linux later) this does nothing and says so (`adopt` returns False).
"""
from __future__ import annotations

import ctypes
import sys
import threading

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9

_lock = threading.Lock()
_job = None


if sys.platform == "win32":
    from ctypes import wintypes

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

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]


def _the_job():
    """The one job of this process, made on first use (never closed: closing it is what ends the children)."""
    global _job
    if _job is None:
        h = _k32.CreateJobObjectW(None, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _k32.SetInformationJobObject(h, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info),
                                            ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        _job = h
    return _job


def adopt(proc) -> bool:
    """Put a started subprocess.Popen (and the processes it starts later) into the job: it ends when lqvoren ends.
    False when that is not possible here; the caller goes on either way (the process still runs)."""
    if sys.platform != "win32" or proc is None or getattr(proc, "_handle", None) is None:
        return False
    with _lock:
        try:
            job = _the_job()
        except OSError:
            return False
        return bool(_k32.AssignProcessToJobObject(job, int(proc._handle)))
