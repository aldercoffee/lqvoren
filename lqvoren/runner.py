"""Starts, watches and stops one Basalt server.

State machine (what the status card shows):
  stopped -> starting (process up, HTTP not answering) -> loading (weights loading, with percent)
          -> running (loaded, idle) <-> busy (requests in flight)
          -> unloaded (lazy start or idle-unload: up but no model in VRAM)
  any -> stopping -> stopped;  unexpected exit -> error (with the error lines highlighted)
  external: something started outside lqvoren serves the engine on the profile's port.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import archs, calibration, envcheck, gpu, gpuset, netutil, paths, sysmem, winjob
from .jsonstore import read_json, write_json
from .logbuf import LogBuffer

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
ENGINE_NOISE = re.compile(r"basalt load: (weights|share) ")
ENGINE_LOG_RE = re.compile(r"\[server\] engine log: (.+)$")
RUNNING_FILE = paths.DATA_DIR / "engine-running.json"   # the engine this lqvoren started: found again after a crash
SILENT_WARN = 90            # seconds a started server may stay silent before the card says so (loading answers /health)


def _has_console() -> bool:
    try:
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:                                   # noqa: BLE001
        return False


def http_json(url: str, key: str | None = None, timeout: float = 1.5):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


class Runner:
    def __init__(self):
        self.lock = threading.RLock()
        self.log = LogBuffer(8000)
        self.proc: subprocess.Popen | None = None
        self.state = "stopped"
        self.detail = ""
        self.info: dict = {}            # what was launched: profile, models, port, host, cmdline, config ...
        self.health: dict | None = None
        self.status: dict | None = None
        self.percent: float | None = None
        self.error: dict | None = None
        self.exit_code: int | None = None
        self.actual: dict = {}          # figures read from the engine log (card plan, KV pool, spill)
        self.external: dict | None = None
        self.version = 0                # bumps on every visible change, for the SSE stream
        self.restart_pending: str | None = None   # the profile moved on: "settings" or "engine" differ from what runs
        self.cond = threading.Condition(self.lock)
        self._stop_requested = False
        self._engine_log: str | None = None
        self._poller: threading.Thread | None = None
        self.foreign: str | None = None      # health address of a running engine that is not Basalt
        self.virtual: dict | None = None     # a service backend: no process, only a door and a reachability probe
        self.watch_port: int | None = None   # the active profile's port, checked for an external server
        self.stopped_at = 0.0               # when the last own server exited (its port may linger a moment)
        self.leftover: dict | None = None    # an engine an earlier lqvoren started and never stopped: {"port", "pid", "name"}

    # ------------------------------------------------------------------ public
    def _machine(self) -> dict | None:
        """The engine's reading of the computer. It reports one card; for a run on several (or on another card than the
        first) the figures of the cards used are read here instead."""
        machine = (self.status or {}).get("machine") if self.status else None
        cards = self.info.get("cards") or []
        if not machine or not cards or cards == [0]:
            return machine
        used = [c for c in gpu.query(max_age=3).get("gpus") or [] if c["index"] in cards]
        if not used:
            return machine
        total = sum(c.get("mem_total_mib") or 0 for c in used)
        return dict(machine, gpu=dict(machine.get("gpu") or {}, used_mib=sum(c.get("mem_used_mib") or 0 for c in used),
                                      total_mib=total, cards=len(used), indices=cards))

    def snapshot(self) -> dict:
        machine = self._machine()
        with self.lock:
            up = None
            if self.info.get("started_at") and self.state not in ("stopped", "error"):
                up = int(time.time() - self.info["started_at"])
            return {"state": self.state, "detail": self.detail, "percent": self.percent, "error": self.error,
                    "exit_code": self.exit_code, "info": self.info, "health": self.health,
                    "activity": (self.status or {}).get("activity") if self.status else None,
                    "last_timings": (self.status or {}).get("last_timings") if self.status else None,
                    "vram": (self.status or {}).get("vram") if self.status else None,
                    "machine": machine,
                    "actual": self.actual, "external": self.external, "uptime_s": up, "pid": self.proc.pid if self.proc else None,
                    "restart_pending": self.restart_pending if self.running() else None,
                    "v": self.version}

    def set_restart_pending(self, why: str | None) -> None:
        with self.cond:
            if why != self.restart_pending:
                self.restart_pending = why
                self.version += 1
                self.cond.notify_all()

    def wait_change(self, v: int, timeout: float = 15.0) -> dict:
        with self.cond:
            if self.version == v:
                self.cond.wait(timeout)
            return self.snapshot()

    def running(self) -> bool:
        return (self.proc is not None and self.proc.poll() is None) or self.virtual is not None

    def start_virtual(self, info: dict, probe) -> None:
        """A backend that is a service somewhere else (nothing to launch): `probe()` -> (ok, detail) is asked every
        few seconds and decides starting / running / error."""
        with self.lock:
            if self.running():
                raise RuntimeError("Already running; stop it first, or use Restart")
            self.log.add(f"—— Connecting to {info.get('profile_name')} ({info.get('version_label')}) ——", src="launcher", level="info")
            self.info = dict(info, started_at=time.time())
            self.error, self.exit_code, self.health, self.status, self.percent, self.actual, self.external = None, None, None, None, None, {}, None
            self.virtual = {"probe": probe}
            self.foreign = None
            self._stop_requested = False
            self._set("starting", "Connecting to external service")
            self._ensure_poller()

    def _poll_virtual(self) -> None:
        v = self.virtual
        if not v:
            return
        try:
            ok, detail = v["probe"]()
        except Exception as e:                           # noqa: BLE001
            ok, detail = False, str(e)
        if self.virtual is not v:
            return
        if ok:
            self._set("running", detail or "External service available")
        elif self.state in ("starting",) or self.state == "running":
            self._set("starting" if self.state == "starting" else "error", detail or "Cannot connect to external service")
            if self.state == "error":
                self.error = {"message": detail or "Cannot connect to external service", "lines": []}
        self._bump()

    def start(self, build: dict, config_path: Path, profile: dict, models: list[dict], key: str | None) -> None:
        with self.lock:
            if self.running():
                raise RuntimeError('The inference engine is already running; stop it first, or use "Restart"')
            self.log.add(f"—— Starting {profile.get('name')} ({build.get('version_label')}) ——", src="launcher", level="info")
            self.log.add("$ " + build["cmdline"], src="launcher", level="info")
            g = gpu.query(max_age=0)
            by_index = {c["index"]: c for c in g.get("gpus") or []}
            written = (build["config"].get("models") or [{}])[0]
            cards = [n for n in gpuset.used(written, list(by_index)) if n in by_index]
            free_mib = by_index[cards[0]]["mem_free_mib"] if cards else None
            names = [m.get("alias") or m.get("name") for m in models]
            self.info = {"profile_id": profile.get("id"), "profile_name": profile.get("name"), "models": models,
                         "model_names": names, "port": build["port"], "host": build["host"], "lan": build["lan"],
                         "engine_port": build.get("engine_port") or build["port"], "gateway": bool(build.get("gateway")),
                         "version": build["version"], "version_label": build["version_label"],
                         "cmdline": build["cmdline"], "config_path": str(config_path), "config": build["config"],
                         "started_at": time.time(), "gpu_free_at_start_mib": free_mib, "ram_at_start": sysmem.memory(),
                         "cards": cards, "gpus_free_at_start": {str(n): c["mem_free_mib"] for n, c in by_index.items()}}
            self.error = None
            self.exit_code = None
            self.health = None
            self.status = None
            self.percent = None
            self.actual = {}
            self.external = None
            self._engine_log = None
            self._stop_requested = False
            self._key = key
            self.foreign = None
            console = _has_console()
            flags = NEW_GROUP | (0 if console else NO_WINDOW)
            try:
                self.proc = subprocess.Popen(build["argv"], cwd=build["cwd"], env=envcheck.child_env(),
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                             creationflags=flags)
            except OSError as e:
                self._set("error", f"Failed to start: {e}")
                self.error = {"message": f"Failed to start basalt.exe: {e}", "lines": []}
                raise RuntimeError(self.error["message"]) from None
            self._own(self.proc, build.get("engine_port") or build["port"])
            self._set("starting", "Starting server process")
            threading.Thread(target=self._read_output, args=(self.proc,), daemon=True, name="basalt-out").start()
            threading.Thread(target=self._wait_exit, args=(self.proc,), daemon=True, name="basalt-wait").start()
            self._ensure_poller()

    def start_process(self, info: dict, argv: list[str], cwd: str, health_url: str) -> None:
        """An engine other than Basalt: its output goes to the log, and `health_url` says when it is ready
        (200 = ready, 503 = still loading)."""
        with self.lock:
            if self.running():
                raise RuntimeError("The engine is already running; stop it first, or use Restart")
            self.log.add(f"—— Starting {info.get('profile_name')} ({info.get('version_label')}) ——", src="launcher", level="info")
            self.log.add("$ " + subprocess.list2cmdline(argv), src="launcher", level="info")
            self.info = dict(info, started_at=time.time(), foreign=True, ram_at_start=sysmem.memory())
            self.error, self.exit_code, self.health, self.status, self.percent, self.actual, self.external = None, None, None, None, None, {}, None
            self._engine_log, self._stop_requested, self._key = None, False, None
            self.foreign = health_url
            flags = NEW_GROUP | (0 if _has_console() else NO_WINDOW)
            try:
                self.proc = subprocess.Popen(argv, cwd=cwd, env=envcheck.child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, creationflags=flags)
            except OSError as e:
                self.error = {"message": f"Failed to start {Path(argv[0]).name}: {e}", "lines": []}
                self._set("error", self.error["message"])
                raise RuntimeError(self.error["message"]) from None
            self._own(self.proc, info.get("engine_port") or info.get("port"))
            self._set("starting", "Starting engine process")
            threading.Thread(target=self._read_output, args=(self.proc,), daemon=True, name="engine-out").start()
            threading.Thread(target=self._wait_exit, args=(self.proc,), daemon=True, name="engine-wait").start()
            self._ensure_poller()

    def _poll_foreign(self) -> None:
        try:
            http_json(self.foreign)
        except urllib.error.HTTPError as e:
            if self.state != "stopping":
                self._set("loading", "Loading the model") if e.code == 503 else self._set("starting", f"The engine responded with {e.code}")
            return
        except (urllib.error.URLError, OSError, ValueError):
            if self.state != "stopping":
                self._set("starting", "Waiting for engine response")
            return
        if self.state != "stopping":
            self._set("running", "Ready")
        self._bump()

    def stop(self, timeout: float = 12.0) -> None:
        with self.lock:
            if self.virtual:
                self.virtual = None
                self.log.add("—— Disconnect external service ——", src="launcher", level="info")
                self.stopped_at = time.time()
                self._set("stopped", "")
                return
            p = self.proc
            if not p or p.poll() is not None:
                return
            self._stop_requested = True
            self._set("stopping", "Stopping")
            self.log.add("—— Stop ——", src="launcher", level="info")
        sent = False
        if _has_console():
            try:
                os.kill(p.pid, signal.CTRL_BREAK_EVENT)
                sent = True
            except OSError:
                pass
        if sent:
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                pass
        if p.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                pass
        # set here too, not only by the exit watcher (which runs a moment later): a restart's start must see it
        self.stopped_at = time.time()

    def stop_external(self) -> str:
        """End the Basalt someone else started on the watched port (after the user confirmed in the UI)."""
        ext = self.external
        if not ext or not ext.get("pid"):
            raise RuntimeError("No external inference engine process detected")
        r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(ext["pid"])], capture_output=True, text=True,
                           creationflags=NO_WINDOW, errors="replace")
        self.log.add(f"Terminating external process {ext.get('name')} (PID {ext['pid']}): {(r.stdout or r.stderr).strip()}",
                     src="launcher", level="info")
        with self.lock:
            if ext.get("leftover"):
                self.leftover = None
                self._forget_own(ext["pid"])
            self.external = None
            self._set("stopped", "")
        return (r.stdout or r.stderr).strip()

    # ------------------------------------------------------------------ internals
    def _set(self, state: str, detail: str = "") -> None:
        with self.cond:
            changed = (state, detail) != (self.state, self.detail)
            self.state, self.detail = state, detail
            if changed:
                self.version += 1
                self.cond.notify_all()

    def _bump(self):
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def _read_output(self, p: subprocess.Popen):
        assert p.stdout is not None
        for raw in iter(p.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line.strip():
                continue
            self.log.add(line, src="server")
            m = ENGINE_LOG_RE.search(line)
            if m and not self._engine_log:
                self._engine_log = m.group(1).strip()
                threading.Thread(target=self._tail_engine_log, args=(p, self._engine_log), daemon=True).start()

    def _tail_engine_log(self, p: subprocess.Popen, path: str):
        """Follow the engine's own log (from its current end) while the process lives: its lines join the log
        window as source "engine" (minus the load-progress noise), and the figures the estimate needs are read."""
        f = None
        for _ in range(100):
            try:
                f = open(path, "r", encoding="utf-8", errors="replace")
                break
            except OSError:
                time.sleep(0.2)
        if not f:
            return
        with f:
            # the server already started the engine: begin at the start of this run (the last "basalt: system" line)
            text = f.read()
            idx = text.rfind("basalt: system:")
            start = text.rfind("\n", 0, idx) + 1 if idx >= 0 else len(text)
            buf = text[start:]
            while True:
                for line in buf.splitlines():
                    self._engine_line(line)
                if p.poll() is not None:
                    break
                time.sleep(0.4)
                buf = f.read()

    def _engine_line(self, line: str):
        if not line.strip() or ENGINE_NOISE.search(line):
            return
        self.log.add(line, src="engine")
        got = calibration.parse_engine_line(line)
        if got:
            with self.lock:
                self.actual.update(got)
            self._bump()

    def _own(self, p: subprocess.Popen, port) -> None:
        """A just-started engine: it ends when lqvoren ends (job object), and it is written down, so that if it still
        outlives lqvoren somehow it can be found again (on a gateway's random port nobody would look for it)."""
        if not winjob.adopt(p):
            self.log.add("Could not tie the engine to lqvoren's lifetime; if lqvoren is killed, end the engine in the "
                         "Task Manager", src="launcher", level="warn")
        try:
            write_json(RUNNING_FILE, {"pid": p.pid, "port": port, "name": netutil.process_name(p.pid), "started": time.time()})
        except OSError:
            pass

    def _forget_own(self, pid: int) -> None:
        d = read_json(RUNNING_FILE, None)
        if isinstance(d, dict) and d.get("pid") == pid:
            try:
                RUNNING_FILE.unlink()
            except OSError:
                pass

    def find_leftover(self) -> dict | None:
        """At start: is an engine that an earlier lqvoren started still running? Only when the same process (pid and
        program name) is still alive and something listens on the port it was given, so a reused pid is not mistaken
        for it. (The listener may be a child of that process; stopping it ends the whole tree.)"""
        d = read_json(RUNNING_FILE, None)
        if not isinstance(d, dict) or not d.get("pid") or not d.get("port"):
            return None
        pid, port = d["pid"], d["port"]
        try:
            same = bool(d.get("name")) and netutil.process_name(pid) == d.get("name") and netutil.listener_pid(port) is not None
        except Exception:                               # noqa: BLE001
            same = False
        if not same:
            self._forget_own(pid)
            return None
        self.leftover = {"pid": pid, "port": port, "name": d.get("name")}
        self.log.add(f"An inference engine started by an earlier lqvoren is still running ({d.get('name')}, PID {pid}, "
                     f"port {port}) and holds its memory; stop it on the Run page", src="launcher", level="warn")
        return self.leftover

    def _wait_exit(self, p: subprocess.Popen):
        rc = p.wait()
        self._forget_own(p.pid)
        time.sleep(0.3)                     # let the reader drain the last lines
        with self.lock:
            if p is not self.proc:
                return
            self.exit_code = rc
            self.stopped_at = time.time()
            who = self.info.get("version_label") if self.foreign else "Basalt"
            if self._stop_requested:
                self.log.add(f"{who} stopped (exit code {rc})", src="launcher", level="info")
                self._save_calibration()
                self._set("stopped", "")
            else:
                errs = [x for x in self.log.since(0) if x["src"] in ("server", "engine") and x["level"] == "error"
                        and x["t"] >= self.info.get("started_at", 0)]
                if self.foreign and not errs:             # other engines do not mark their error lines: show the last ones
                    errs = [x for x in self.log.since(0) if x["src"] == "server" and x["t"] >= self.info.get("started_at", 0)][-8:]
                last = errs[-1]["text"] if errs else f"The process exited unexpectedly (exit code {rc})"
                message = _clean(last)
                hint = None if self.foreign else archs.error_hint(message)
                self.error = {"message": message + (f"\n{hint}" if hint else ""), "exit_code": rc,
                              "lines": [x["seq"] for x in errs[-30:]]}
                self.log.add(f"{who} exited unexpectedly (exit code {rc})", src="launcher", level="error")
                if hint:
                    self.log.add(hint, src="launcher", level="error")
                self._save_calibration()
                self._set("error", message)
            self.health = None
            self.status = None
            self.percent = None

    def _save_calibration(self):
        if self.actual and self.info.get("models"):
            try:
                calibration.save_run(self.info, self.actual)
            except Exception:                           # noqa: BLE001
                pass

    def _ensure_poller(self):
        if self._poller and self._poller.is_alive():
            return
        self._poller = threading.Thread(target=self._poll, daemon=True, name="basalt-poll")
        self._poller.start()

    def start_watch(self):
        self._ensure_poller()

    def _poll(self):
        tick = 0
        while True:
            tick += 1
            try:
                if self.virtual:
                    self._poll_virtual()
                    time.sleep(1.0 if self.state == "starting" else 3.0)
                    continue
                if self.running():
                    self._poll_own()
                    time.sleep(0.5 if self.state in ("starting", "loading") else 1.0)
                    continue
                if self.state in ("starting", "loading", "running", "busy", "unloaded"):
                    time.sleep(0.3)
                    continue
                # not ours: look for someone else's Basalt on the watched port every few seconds
                if self.leftover and tick % 3 == 0:
                    self._poll_external(self.leftover["port"], leftover=True)
                elif self.watch_port and tick % 3 == 0:
                    self._poll_external(self.watch_port)
            except Exception as e:                      # noqa: BLE001 - keep polling
                self.log.add(f"Error while polling status: {e}", src="launcher", level="warn")
            time.sleep(1.0)

    def _poll_own(self):
        if self.foreign:
            self._poll_foreign()
            return
        port = self.info.get("engine_port") or self.info.get("port")
        try:
            h = http_json(f"http://127.0.0.1:{port}/health")
        except (urllib.error.URLError, OSError, ValueError):
            if self.state not in ("stopping",):
                waited = time.time() - (self.info.get("started_at") or time.time())
                # a server that never answers (an engine stuck before it listens) must not look like a normal start
                self._set("starting", "Waiting for server response" if waited < SILENT_WARN
                          else f"No answer from the engine for {int(waited // 10 * 10)} s; see the log, or stop it")
            return
        with self.lock:
            self.health = h
        loading = h.get("loading") or (h.get("swap") or {}).get("phase") == "loading"
        if h.get("loaded") and not loading:
            busy = False
            try:
                st = http_json(f"http://127.0.0.1:{port}/v1/status", key=self._key)
                with self.lock:
                    self.status = st
                busy = (st.get("activity") or {}).get("in_flight", 0) > 0
            except (urllib.error.URLError, OSError, ValueError):
                pass
            self.percent = None
            if busy:
                n = (self.status or {}).get("activity", {}).get("in_flight", 0)
                self._set("busy", f"{n} requests in progress")
            else:
                self._set("running", "Free")
            self._bump()
        elif loading:
            pct = h.get("percent")
            changed = pct != self.percent
            self.percent = pct
            self._set("loading", "Loading the model")
            if changed:
                self._bump()
        else:
            self.percent = None
            self._set("unloaded", "Started, model not loaded (loaded on first request)")

    def _poll_external(self, port: int, leftover: bool = False):
        try:
            h = http_json(f"http://127.0.0.1:{port}/health", timeout=0.8)
        except urllib.error.HTTPError:
            h = {}                                       # answers, but not "ready" (another engine, or still loading)
        except (urllib.error.URLError, OSError, ValueError):
            h = None
        pid = netutil.listener_pid(port)
        if leftover:                                     # the engine an earlier lqvoren left: gone when its process is
            lo = self.leftover or {}
            gone = pid is None or netutil.process_name(lo.get("pid") or 0) != lo.get("name")
            pid = lo.get("pid")                          # (stopping it ends its whole process tree)
            if gone:
                self._forget_own(lo.get("pid") or 0)
                with self.lock:
                    self.leftover = None
                    if self.state == "external":
                        self.external = None
                        self._set("stopped", "")
                return
        elif h is None or (h or {}).get("service") != "basalt":
            if self.state == "external" and h is None:
                with self.lock:
                    self.external = None
                    self._set("stopped", "")
            return
        ext = {"port": port, "pid": pid, "name": netutil.process_name(pid) if pid else None, "health": h or {},
               "leftover": leftover}
        with self.lock:
            self.external = ext
            if self.state in ("stopped", "error", "external"):
                self._set("external", f"An inference engine lqvoren started earlier is still running on port {port}"
                          if leftover else f"An inference engine is already running on port {port} (not started by lqvoren)")
            self._bump()


def _clean(text: str) -> str:
    text = re.sub(r"^\d\d-\d\d \d\d:\d\d:\d\d ", "", text)
    return text.replace("[server] error: ", "").strip()
