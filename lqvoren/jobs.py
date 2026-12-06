"""Background jobs (auto-tune probe, benchmark, venv repair, SHA-256 check): each has its own log and result."""
from __future__ import annotations

import secrets
import subprocess
import threading
import time
from typing import Callable

from . import winjob
from .logbuf import LogBuffer

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Job:
    def __init__(self, kind: str, title: str):
        self.id = kind + "-" + secrets.token_hex(4)
        self.kind, self.title = kind, title
        self.state = "running"                  # running | done | failed | cancelled
        self.log = LogBuffer(4000)
        self.result = None
        self.error = None
        self.progress = None                    # 0..1 when known
        self.info: dict = {}                    # live figures a job publishes (bytes done, speed, phase ...)
        self.meta: dict = {}                    # what the job is about (repo, file, version ...)
        self.started = time.time()
        self.ended = None
        self.proc: subprocess.Popen | None = None
        self._cancel = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self):
        self._cancel.set()
        p = self.proc
        if p and p.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)

    def run_process(self, argv: list[str], cwd=None, env=None, on_line: Callable[[str], None] | None = None) -> int:
        """Run a program, streaming its output into the job log. Returns the exit code."""
        self.log.add("$ " + subprocess.list2cmdline(argv), src="launcher", level="info")
        self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        winjob.adopt(self.proc)                          # a probe or benchmark holds the card: it ends with lqvoren
        assert self.proc.stdout is not None
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            self.log.add(line, src=self.kind)
            if on_line:
                on_line(line)
        return self.proc.wait()

    def to_dict(self, with_log: bool = False) -> dict:
        d = {"id": self.id, "kind": self.kind, "title": self.title, "state": self.state, "result": self.result,
             "error": self.error, "progress": self.progress, "info": self.info, "meta": self.meta,
             "started": self.started, "ended": self.ended}
        if with_log:
            d["log"] = self.log.since(0)
        return d


class Jobs:
    def __init__(self):
        self.items: dict[str, Job] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, title: str, fn: Callable[[Job], object], exclusive: bool = True,
              meta: dict | None = None) -> Job:
        with self.lock:
            if exclusive:
                for j in self.items.values():
                    if j.kind == kind and j.state == "running":
                        raise RuntimeError(f'A job "{j.title}" is already running')
            job = Job(kind, title)
            job.meta = dict(meta or {})
            self.items[job.id] = job
            # keep the 30 newest
            for old in sorted(self.items.values(), key=lambda j: j.started)[:-30]:
                if old.state != "running":
                    self.items.pop(old.id, None)

        def body():
            try:
                job.result = fn(job)
                job.state = "cancelled" if job.cancelled else "done"
            except Exception as e:                      # noqa: BLE001 - shown to the user
                job.state = "cancelled" if job.cancelled else "failed"
                job.error = str(e)
                job.log.add(f"Error: {e}", src="launcher", level="error")
            finally:
                job.ended = time.time()
                job.log.add(f"[{job.state}]", src="launcher", level="info")

        threading.Thread(target=body, name=job.id, daemon=True).start()
        return job

    def get(self, jid: str) -> Job | None:
        return self.items.get(jid)

    def list(self) -> list[dict]:
        return [j.to_dict() for j in sorted(self.items.values(), key=lambda j: j.started, reverse=True)]

    def running(self, kind: str) -> Job | None:
        for j in self.items.values():
            if j.kind == kind and j.state == "running":
                return j
        return None
