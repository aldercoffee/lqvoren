"""A bounded, thread-safe log buffer with sequence numbers, for the log window and its SSE stream."""
from __future__ import annotations

import re
import threading
import time
from collections import deque

ERROR_RE = re.compile(r"(\berror\b|Traceback|\bException\b|\bfailed\b|\brefused\b|\bcrash\b|cannot |can't |"
                      r"not found|out of memory|CUDA_ERROR|fatal|refuses)", re.I)
WARN_RE = re.compile(r"(\bwarning\b|\bwarn\b|⚠)", re.I)


def level_of(text: str) -> str:
    if WARN_RE.search(text) and not re.search(r"\berror:", text, re.I):
        return "warn"
    if ERROR_RE.search(text):
        return "error"
    return "info"


class LogBuffer:
    def __init__(self, cap: int = 6000):
        self.lines: deque = deque(maxlen=cap)
        self.seq = 0
        self.cond = threading.Condition()

    def add(self, text: str, src: str = "server", level: str | None = None) -> dict:
        text = text.rstrip("\r\n")
        with self.cond:
            self.seq += 1
            item = {"seq": self.seq, "t": time.time(), "src": src, "level": level or level_of(text), "text": text}
            self.lines.append(item)
            self.cond.notify_all()
            return item

    def since(self, after: int = 0, limit: int = 2000) -> list[dict]:
        with self.cond:
            items = [x for x in self.lines if x["seq"] > after]
        return items[-limit:]

    def wait(self, after: int, timeout: float = 15.0) -> list[dict]:
        with self.cond:
            if self.seq <= after:
                self.cond.wait(timeout)
            return [x for x in self.lines if x["seq"] > after]

    def clear(self) -> None:
        with self.cond:
            self.lines.clear()
            self.cond.notify_all()

    @property
    def first_seq(self) -> int:
        with self.cond:
            return self.lines[0]["seq"] if self.lines else self.seq + 1
