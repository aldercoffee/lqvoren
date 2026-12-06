"""The launcher's one connection to a running Basalt server.

Basalt allows at most 8 clients per SSE endpoint and wants the API key on its monitoring routes, so the launcher
subscribes once and fans the data out to its own pages:

- `/api/state/stream`: the combined live snapshot (live state, slots, recent requests, experts map, hardware, totals,
  history). Kept as `state`; every new frame bumps `version`.
- `/api/logs/stream`: only for a Basalt the launcher did not start (an own process's output is already read from its
  stdout). Resumes from the last cursor; a restart (`reset`) or lines lost from Basalt's ring (`dropped`) are reported.
- `/api/monitor` every 2 s for the token collector.

Field names follow Basalt v0.6.0 (serve/service.py, serve/monitor.py, serve/handler.py). Readers must treat every field
as optional: other versions may lack some.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "lqvoren/0.1"}


class Link:
    def __init__(self, on_log=None, on_monitor=None):
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.target: dict | None = None          # {"port", "key", "external", "gen"}
        self.state: dict | None = None
        self.state_at = 0.0
        self.version = 0
        self.connected = False
        self.error: str | None = None
        self.on_log = on_log                     # callback(text, level) for an external server's lines
        self.on_monitor = on_monitor             # callback(records, base_url, key)
        self._gen = 0

    # ------------------------------------------------------------------ control
    def attach(self, port: int, key: str | None, external: bool = False) -> None:
        with self.lock:
            t = self.target
            if t and t["port"] == port and t["key"] == key and t["external"] == external:
                return
            self._gen += 1
            gen = self._gen
            self.target = {"port": port, "key": key, "external": external, "gen": gen}
            self.state, self.connected, self.error = None, False, None
            self._bump()
        threading.Thread(target=self._state_loop, args=(gen,), daemon=True, name="link-state").start()
        threading.Thread(target=self._monitor_loop, args=(gen,), daemon=True, name="link-monitor").start()
        if external:
            threading.Thread(target=self._log_loop, args=(gen,), daemon=True, name="link-logs").start()

    def detach(self) -> None:
        with self.lock:
            if self.target is None:
                return
            self._gen += 1
            self.target = None
            self.state, self.connected = None, False
            self._bump()

    def alive(self, gen: int) -> bool:
        return self._gen == gen

    def _bump(self):
        self.version += 1
        self.cond.notify_all()

    def snapshot(self) -> dict:
        with self.lock:
            return {"connected": self.connected, "error": self.error, "state": self.state, "at": self.state_at,
                    "port": (self.target or {}).get("port"), "external": (self.target or {}).get("external", False),
                    "v": self.version}

    def wait(self, v: int, timeout: float = 10) -> dict:
        with self.cond:
            if self.version == v:
                self.cond.wait(timeout)
        return self.snapshot()

    # ------------------------------------------------------------------ requests to Basalt
    def base(self) -> str | None:
        t = self.target
        return f"http://127.0.0.1:{t['port']}" if t else None

    def _headers(self, extra: dict | None = None) -> dict:
        h = dict(UA)
        key = (self.target or {}).get("key")
        if key:
            h["Authorization"] = f"Bearer {key}"
        if extra:
            h.update(extra)
        return h

    def get(self, path: str, timeout: float = 5):
        base = self.base()
        if not base:
            raise LinkError("The engine is not running", 503)
        req = urllib.request.Request(base + path, headers=self._headers())
        return _json_call(req, timeout)

    def post(self, path: str, body: dict | None = None, timeout: float = 30):
        base = self.base()
        if not base:
            raise LinkError("The engine is not running", 503)
        req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(), method="POST",
                                     headers=self._headers({"Content-Type": "application/json"}))
        return _json_call(req, timeout)

    # ------------------------------------------------------------------ loops
    def _sse(self, gen: int, path: str):
        """Yield (event, data) from one SSE endpoint until it ends or the target changes."""
        req = urllib.request.Request(self.base() + path, headers=self._headers({"Accept": "text/event-stream"}))
        with urllib.request.urlopen(req, timeout=30) as r:
            event, data = None, []
            for raw in r:
                if not self.alive(gen):
                    return
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    if data:
                        yield event or "message", "\n".join(data)
                    event, data = None, []
                elif line.startswith(":"):
                    continue
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip())

    def _state_loop(self, gen: int):
        wait = 0.5
        while self.alive(gen):
            try:
                for ev, data in self._sse(gen, "/api/state/stream"):
                    if ev != "state":
                        continue
                    try:
                        st = json.loads(data)
                    except ValueError:
                        continue
                    with self.lock:
                        if not self.alive(gen):
                            return
                        self.state, self.state_at, self.connected, self.error = st, time.time(), True, None
                        self._bump()
                    wait = 0.5
            except urllib.error.HTTPError as e:
                self._fail(gen, f"The engine refused the live status connection (HTTP {e.code})" + (": SSE clients full (max 8)" if e.code == 503 else ""))
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                self._fail(gen, f"Live status disconnected: {getattr(e, 'reason', e)}")
            time.sleep(wait)
            wait = min(5.0, wait * 2)

    def _fail(self, gen: int, msg: str):
        with self.lock:
            if self.alive(gen):
                self.connected, self.error = False, msg
                self._bump()

    def _log_loop(self, gen: int):
        after, instance, wait = None, None, 0.5
        while self.alive(gen):
            q = "/api/logs/stream" + ("?after=%d" % after if after is not None else "")
            if instance:
                q += ("&" if "?" in q else "?") + "instance=" + instance
            try:
                for ev, data in self._sse(gen, q):
                    if ev != "logs":
                        continue
                    d = json.loads(data)
                    if d.get("reset") and instance and self.on_log:
                        self.on_log("Inference engine restarted; logs are read from the beginning", "warn")
                    if d.get("dropped") and self.on_log:
                        self.on_log("Some log lines were evicted from the inference engine buffer and could not be "
                                    "read", "warn")
                    for ln in d.get("lines") or []:
                        if self.on_log:
                            self.on_log(ln.get("msg", ""), {"warn": "warn", "error": "error"}.get(ln.get("lvl"), None))
                    after, instance = d.get("next", after), d.get("instance_id", instance)
                    wait = 0.5
            except (urllib.error.URLError, OSError, TimeoutError, ValueError):
                pass
            time.sleep(wait)
            wait = min(5.0, wait * 2)

    def _monitor_loop(self, gen: int):
        while self.alive(gen):
            try:
                d = self.get("/api/monitor", timeout=5)
                recs = d.get("requests") if isinstance(d, dict) else d
                if self.on_monitor and isinstance(recs, list):
                    self.on_monitor(recs)
            except Exception:                           # noqa: BLE001 - the server may be loading or gone
                pass
            for _ in range(20):
                if not self.alive(gen):
                    return
                time.sleep(0.1)


class LinkError(Exception):
    def __init__(self, message: str, status: int = 502, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


def _json_call(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"error": {"message": raw[:300].decode("utf-8", "replace")}}
        err = body.get("error") if isinstance(body, dict) else None
        msg = (err.get("message") if isinstance(err, dict) else err) or f"HTTP {e.code}"
        raise LinkError(str(msg), e.code, body) from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise LinkError(f"Can't connect to the engine: {getattr(e, 'reason', e)}", 503) from None


RESPONSE_ID = re.compile(r'"id"\s*:\s*"((?:chatcmpl|msg|resp)[-_][A-Za-z0-9_-]+)"')


def response_id(detail: dict) -> str | None:
    """The id Basalt registered a request under for answer now (its response id), read from the recorded reply."""
    m = RESPONSE_ID.search(detail.get("response") or "")
    return m.group(1) if m else None
