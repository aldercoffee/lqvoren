"""System memory and disk readings, for the memory / disk estimate and the machine panel of the home page.
Windows: GlobalMemoryStatusEx (physical RAM and the page file); elsewhere /proc/meminfo."""
from __future__ import annotations

import ctypes
import shutil
import sys
from pathlib import Path

MIB = 2 ** 20


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def memory() -> dict | None:
    """Physical RAM and the commit limit (RAM + page files), in MiB; None if it cannot be read.
    `commit_avail_mib` is what can still be allocated at all. It can be less than the free RAM (programs reserve more
    than they touch), and then `swap_avail_mib` is 0 although the page file is nearly empty."""
    try:
        if sys.platform == "win32":
            s = _MemStatus()
            s.dwLength = ctypes.sizeof(s)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return None
            total, avail = s.ullTotalPhys / MIB, s.ullAvailPhys / MIB
            # the "page file" figures of this call are the commit limit, which includes the RAM itself
            swap_total = max(0.0, s.ullTotalPageFile / MIB - total)
            swap_avail = max(0.0, s.ullAvailPageFile / MIB - avail)
            return {"total_mib": total, "avail_mib": avail, "swap_total_mib": swap_total, "swap_avail_mib": min(swap_avail, swap_total),
                    "commit_avail_mib": s.ullAvailPageFile / MIB}
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            info[k] = float(v.split()[0]) / 1024
        avail, swap_free = info.get("MemAvailable", info.get("MemFree", 0.0)), info.get("SwapFree", 0.0)
        return {"total_mib": info["MemTotal"], "avail_mib": avail, "swap_total_mib": info.get("SwapTotal", 0.0),
                "swap_avail_mib": swap_free, "commit_avail_mib": avail + swap_free}
    except Exception:
        return None


def disk(path: str | Path | None) -> dict | None:
    """Total and free space (MiB) of the drive a path is on (the nearest existing parent is used)."""
    if not path:
        return None
    p = Path(path)
    for q in (p, *p.parents):
        if q.exists():
            try:
                u = shutil.disk_usage(q)
            except OSError:
                return None
            return {"total_mib": u.total / MIB, "free_mib": u.free / MIB, "where": str(q.anchor or q)}
    return None
