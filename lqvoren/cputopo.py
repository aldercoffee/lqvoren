# Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
"""Read the CPU's physical core layout (Windows topology; graceful elsewhere)."""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from ctypes import POINTER, byref, c_void_p, c_ulong, create_string_buffer

_RELATION_PROCESSOR_CORE = 0
_GROUP_AFFINITY_SIZE = 16  # 64-bit: KAFFINITY Mask (8) + WORD Group + WORD Reserved[3]


def _record(buf: bytes, off: int, size: int) -> tuple[int, int]:
    """One core record -> (efficiency_class, logical_processor_count)."""
    class_ = buf[off + 9]
    group_count = struct.unpack_from("<H", buf, off + 30)[0]
    base = off + 32
    limit = off + size
    logical = 0
    for i in range(group_count):
        start = base + i * _GROUP_AFFINITY_SIZE
        end = min(start + _GROUP_AFFINITY_SIZE, limit)
        if end - start < 8:
            break
        logical += bin(struct.unpack_from("<Q", buf, start)[0]).count("1")
    return class_, logical


def parse_core_records(buf: bytes) -> list[tuple[int, int]]:
    """Parse a GetLogicalProcessorInformationEx(RelationProcessorCore) buffer."""
    cores: list[tuple[int, int]] = []
    off = 0
    n = len(buf)
    while off + 8 <= n:
        relationship, size = struct.unpack_from("<II", buf, off)
        if size == 0 or off + size > n:  # zero-sized or truncated: stop rather than spin
            break
        if relationship == _RELATION_PROCESSOR_CORE:
            cores.append(_record(buf, off, size))
        off += size
    return cores


def default_workers(performance: int, efficiency: int) -> int:
    """Automatic thread count for the engine."""
    return max(1, performance - 1 + (efficiency // 2 if efficiency else 0))


def summarize(cores: list[tuple[int, int]]) -> dict | None:
    """Aggregate per-core (class, logical count) pairs into a topology summary."""
    if not cores:
        return None
    logical = sum(count for _, count in cores)
    top = max(class_ for class_, _ in cores)
    performance = sum(1 for class_, _ in cores if class_ == top)
    efficiency = len(cores) - performance
    return {
        "physical": len(cores),
        "logical": logical,
        "performance": performance,
        "efficiency": efficiency,
        "auto_workers": default_workers(performance, efficiency),
    }


def cpu() -> dict | None:
    """Live CPU topology on Windows, None on other platforms or on any error."""
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetLogicalProcessorInformationEx.argtypes = [c_ulong, c_void_p, POINTER(c_ulong)]
        kernel32.GetLogicalProcessorInformationEx.restype = c_ulong
        needed = c_ulong(0)
        kernel32.GetLogicalProcessorInformationEx(_RELATION_PROCESSOR_CORE, None, byref(needed))
        if not needed.value:
            return None
        buf = create_string_buffer(needed.value)
        if not kernel32.GetLogicalProcessorInformationEx(_RELATION_PROCESSOR_CORE, buf, byref(needed)):
            return None
        return summarize(parse_core_records(buf.raw[: needed.value]))
    except (OSError, AttributeError, ValueError, struct.error):
        return None


def _synth(spec: list[tuple[int, int, int]]) -> bytes:
    """spec: list of (efficiency_class, group_count, mask) -> packed core records."""
    out = bytearray()
    for class_, group_count, mask in spec:
        rec = bytearray(32 + group_count * _GROUP_AFFINITY_SIZE)
        struct.pack_into("<III", rec, 0, _RELATION_PROCESSOR_CORE, len(rec), 0)
        rec[9] = class_
        struct.pack_into("<H", rec, 30, group_count)
        struct.pack_into("<Q", rec, 32, mask)
        struct.pack_into("<H", rec, 40, 0)  # Group
        out += rec
    return bytes(out)


def _selftest() -> None:
    hybrid = _synth([(1, 1, 0x3) for _ in range(8)] + [(0, 1, 0x1) for _ in range(4)])
    got = parse_core_records(hybrid)
    assert len(got) == 12, got
    assert all(class_ == 1 and logical == 2 for class_, logical in got[:8]), got
    assert all(class_ == 0 and logical == 1 for class_, logical in got[8:]), got
    s = summarize(got)
    assert s == {
        "physical": 12,
        "logical": 20,
        "performance": 8,
        "efficiency": 4,
        "auto_workers": 9,
    }, s

    uniform = _synth([(0, 1, 0xF) for _ in range(4)])
    assert summarize(parse_core_records(uniform)) == {
        "physical": 4,
        "logical": 16,
        "performance": 4,
        "efficiency": 0,
        "auto_workers": 3,
    }

    assert summarize([]) is None
    assert parse_core_records(b"") == []
    assert parse_core_records(struct.pack("<II", 0, 0)) == []
    # Truncated record: header promises more bytes than the buffer holds.
    assert parse_core_records(struct.pack("<III", 0, 48, 0) + b"\x00" * 5) == []
    assert parse_core_records(hybrid + b"\x00\x00") == got  # trailing junk ignored

    assert default_workers(0, 0) == 1
    assert default_workers(8, 0) == 7
    assert default_workers(1, 6) == 3

    live = cpu()
    if sys.platform == "win32":
        assert live is not None, "cpu() returned None on Windows"
        assert live["logical"] == os.cpu_count(), (live, os.cpu_count())
    print(live)
    print("ok")


if __name__ == "__main__":
    _selftest()
