"""The API gateway: the one door clients use (docs/plugin-api.md, "unified API gateway").

Clients connect to the gateway's fixed port; the engine runs behind it on a random loopback port. The gateway
  - checks who is calling (authorize callback; the kernel decides what counts as an identity),
  - forwards the request and relays the response as it arrives (nothing is buffered; a client that goes away cancels
    the engine's request at once),
  - keeps a ring of recent request records (no bodies) and per-caller usage, from the `usage` in the response.

It knows no engine: what it may forward comes from `allow_paths`, what a caller may do from its scopes.
A listener marked `remote` never trusts the loopback address (a tunnel forwards from 127.0.0.1): everything on it
needs a token, is rate limited and goes into the audit ring.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import select
import socket
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 64 * 1024 * 1024
KERNEL_MAX_BODY = 64 * 1024                           # the launcher's own /api/v1 takes small JSON only
DRAIN_LIMIT = 8 * 1024 * 1024                         # an unread body this large is read and dropped before a refusal
SCOPES = ("chat", "monitor", "manage")
# what the "chat" scope may call; other /v1/ paths (load, unload, answer_now, vram, ...) need "manage", /health and
# status-like paths need "monitor"
MONITOR_PATHS = ("/metrics",)                         # the engine's metrics (Prometheus) outside /v1/, read-only
CHAT_PATHS = ("/v1/chat/completions", "/v1/completions", "/v1/responses", "/v1/messages", "/v1/embeddings",
              "/v1/models", "/v1/messages/count_tokens")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade"}
FAIL_LIMIT, FAIL_WINDOW, LOCK_SECONDS = 10, 60.0, 60.0
MAX_CONNECTIONS = 256                                  # open connections per door: each holds a thread
IDLE_SECONDS = 120                                     # a connection that sends or takes nothing this long is closed


def _err(status: int, message: str, kind: str = "gateway_error", code: str | None = None) -> bytes:
    return json.dumps({"error": {"message": message, "type": kind, "code": code or kind}}, ensure_ascii=False).encode()


def is_loopback(host: str) -> bool:
    """127.0.0.0/8, ::1 or an IPv4-mapped ::ffff:127.x (a socket peer address, not a name)."""
    try:
        ip = ipaddress.ip_address((host or "").split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _host_name(value: str) -> str:
    """The name part of a Host header or of an origin's host:port, lowercased: "[::1]:8080" -> "::1"."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1:v.find("]")] if "]" in v else v[1:]
    if v.count(":") == 1:
        v = v.split(":", 1)[0]
    return v.rstrip(".")


def _local_name(name: str) -> bool:
    return name == "localhost" or name.endswith(".localhost") or is_loopback(name)


def browser_safe(headers) -> bool:
    """Whether a request that reaches the local door from this machine may be trusted by its address.

    Any web page open in a browser on this machine can send requests to 127.0.0.1 (a "simple" POST needs no CORS
    preflight), and a page whose name rebinds to 127.0.0.1 sends its own Host. So the loopback address alone proves
    nothing about a browser: the Host must be a loopback name, and an Origin, when there is one, must be a page of this
    machine (or not a web page at all: app://, file:// and the like no web site can send). "null" fails: any site can
    send it. The same rule as the engine's own check, so clients that work against the engine work here."""
    host = headers.get("Host")
    if host and not (_local_name(_host_name(host)) or _host_name(host) in ("0.0.0.0", "::")):
        return False
    origin = headers.get("Origin")
    if origin is None:
        return True
    scheme, sep, rest = origin.strip().rstrip("/").lower().partition("://")
    if not sep or not scheme:
        return False                                    # "null" and anything malformed
    if scheme not in ("http", "https"):
        return True
    return _local_name(_host_name(rest))


def parse_usage(head: bytes, tail: bytes) -> dict | None:
    """{"input": n, "output": n} from a JSON body, or from the first and last events of an SSE stream."""
    out: dict = {}

    def take(d):
        if not isinstance(d, dict):
            return
        for k in ("usage",):
            u = d.get(k)
            if isinstance(u, dict):
                for a, b in (("prompt_tokens", "input"), ("input_tokens", "input"), ("completion_tokens", "output"),
                             ("output_tokens", "output")):
                    if isinstance(u.get(a), (int, float)) and not isinstance(u.get(a), bool):
                        out[b] = int(u[a])
        for k in ("message", "response"):
            take(d.get(k))

    for blob in (head, tail):
        text = blob.decode("utf-8", "replace")
        stripped = text.strip()
        if stripped.startswith("{"):
            try:
                take(json.loads(stripped))
                continue
            except ValueError:
                pass
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:") and "usage" in line:
                try:
                    take(json.loads(line[5:].strip()))
                except ValueError:
                    pass
    return out or None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False                       # a port someone else holds must fail, not be shared
    request_queue_size = 128

    def __init__(self, addr, handler, gw: "Gateway", name: str, remote: bool):
        self.gw, self.name, self.remote = gw, name, remote
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._refusing = threading.BoundedSemaphore(16)    # refusals being written at once
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        """One thread per connection, but not without end: a caller that opens connections and sends nothing (or
        very slowly) would otherwise make threads until the memory runs out. Past the limit: 503 and close."""
        if not self._slots.acquire(blocking=False):
            # Refused on a thread of its own (few at once, never holding up the accept loop); past even those, just closed
            if self._refusing.acquire(blocking=False):
                threading.Thread(target=self._refuse, args=(request,), daemon=True, name="gw-refuse").start()
            else:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def _refuse(self, request):
        """503, then read what the client already sent before closing: Windows answers a close with unread data by a
        reset, and a reset can throw away the 503 before the client reads it."""
        try:
            request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 2\r\n"
                            b"Connection: close\r\n\r\n")
            request.shutdown(socket.SHUT_WR)
            request.settimeout(0.5)
            end, got = time.monotonic() + 0.5, 0
            while got < 65536 and time.monotonic() < end:
                data = request.recv(4096)
                if not data:
                    break
                got += len(data)
        except OSError:
            pass
        finally:
            try:
                request.close()
            except OSError:
                pass
            self._refusing.release()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "lqvoren-gateway"
    timeout = IDLE_SECONDS                              # reading a request, and writing to a client that stopped reading

    def log_message(self, *a):                        # the gateway keeps its own records
        pass

    # one handler for every method
    def do_GET(self): self._serve()
    def do_POST(self): self._serve()
    def do_PUT(self): self._serve()
    def do_PATCH(self): self._serve()
    def do_DELETE(self): self._serve()
    def do_OPTIONS(self): self._serve()
    def do_HEAD(self): self._serve()

    def _reply(self, status: int, body: bytes, extra: dict | None = None):
        self._drain()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except OSError:
            self.close_connection = True

    def _read_body(self, limit: int = MAX_BODY) -> bytes | None:
        """The request body, or None when it is larger than `limit` or malformed; then the connection is closed after
        the reply (what is left of the body cannot be told apart from a next request)."""
        self._consumed = True
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            data = bytearray()
            while True:
                line = self.rfile.readline(64)
                try:
                    n = int(line.split(b";")[0].strip() or b"0", 16)
                except ValueError:
                    n = -1
                if n < 0 or len(data) + n > limit:        # checked before reading, so a huge size is never allocated
                    self.close_connection = True
                    return None
                if n == 0:
                    while self.rfile.readline(1024).strip():     # trailers
                        pass
                    return bytes(data)
                data += self.rfile.read(n)
                self.rfile.readline(4)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > limit:
            self.close_connection = True
            return None
        return self.rfile.read(n) if n else b""

    def _drain(self) -> None:
        """Before an answer that did not read the request: read the body anyway (up to a limit). Left in the socket it
        would be parsed as the next request on this connection, and closing a socket with unread data makes Windows
        reset the connection, so the client sees "connection reset" instead of the answer."""
        if getattr(self, "_consumed", True):
            return
        self._consumed = True
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" not in te and not (self.headers.get("Content-Length") or "").strip().strip("0"):
            return
        old = self.connection.gettimeout()
        try:
            self.connection.settimeout(5)
            if self._read_body(DRAIN_LIMIT) is None:
                self.close_connection = True
        except (OSError, ValueError):
            self.close_connection = True
        finally:
            try:
                self.connection.settimeout(old)
            except OSError:
                pass

    # ------------------------------------------------------------------ the request
    def _serve(self):
        gw: Gateway = self.server.gw
        self._consumed = False                          # one handler serves every request of a kept-alive connection
        t0 = time.time()
        peer = self.client_address[0]
        path = self.path.split("?", 1)[0]
        rec = {"id": uuid.uuid4().hex[:12], "ts": t0, "method": self.command, "path": path, "peer": peer,
               "remote": self.server.remote, "listener": self.server.name, "status": 0, "identity": None, "name": None}
        try:
            self._handle(gw, rec, peer, path, t0)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            rec["status"] = rec["status"] or 499
            rec["error"] = "Client disconnected midway"
            self.close_connection = True
        except Exception as e:                        # noqa: BLE001 - one request must never take the gateway down
            rec["error"] = f"{type(e).__name__}: {e}"
            if not rec["status"]:
                self._reply(500, _err(500, "Gateway internal error: " + str(e)))
                rec["status"] = 500
            self.close_connection = True
        finally:
            rec["wall_s"] = round(time.time() - t0, 3)
            gw._finish(rec)

    def _handle(self, gw: "Gateway", rec: dict, peer: str, path: str, t0: float):
        remote = self.server.remote
        if gw.locked(peer, remote):
            rec["status"] = 429
            return self._reply(429, _err(429, "Too many attempts; please try again later", "rate_limited"), {"Retry-After": str(int(LOCK_SECONDS))})
        if path == "/gateway/test":                      # "can my phone reach this computer?": no data, no token needed
            page = ("<!doctype html><meta charset=utf-8><meta name=viewport "
                    "content='width=device-width'><title>Connection successful</title><body style='font:20px "
                    "system-ui;padding:2rem;text-align:center'><h1>✅ Connection successful</h1><p>This computer's "
                    "lqvoren gateway can be reached by your device.</p>").encode()
            rec["status"] = 200
            self._drain()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
            except OSError:
                self.close_connection = True
            return
        if path in ("/health", "/gateway/health"):
            rec["status"] = 200
            return self._reply(200, json.dumps({"ok": True, "gateway": True, "engine": gw.upstream_alive()}).encode())

        if path.startswith("/api/v1/") and gw.kernel_api:
            return self._kernel(gw, rec, path, peer, remote)

        who = gw.authorize(self.headers, peer, remote)
        if not who:
            gw.fail(peer, remote)
            rec["status"] = 401
            return self._reply(401, _err(401, "A valid access token is required (in Authorization: Bearer or "
                                              "x-api-key)", "invalid_api_key"),
                               {"WWW-Authenticate": 'Bearer realm="basalt"'})
        rec["identity"], rec["name"] = who.get("id"), who.get("name")

        need = gw.scope_for(self.command, path)
        if need is None:
            rec["status"] = 404
            return self._reply(404, _err(404, f"The gateway doesn't forward {path}: only the engine's /v1/ endpoints "
                                              "are exposed", "not_found"))
        if SCOPES.index(need) > max([SCOPES.index(s) for s in who.get("scopes") or [] if s in SCOPES] or [0]):
            rec["status"] = 403
            return self._reply(403, _err(403, f"This token doesn't have the '{need}' permission", "forbidden"))
        if remote and need == "manage" and not gw.remote_manage():
            rec["status"] = 403
            return self._reply(403, _err(403, 'Remote access does not have the "Manage" permission enabled', "forbidden"))

        body = self._read_body() if self.command in ("POST", "PUT", "PATCH") or self.headers.get("Content-Length") else b""
        if body is None:
            rec["status"] = 413
            return self._reply(413, _err(413, "Request too large or malformed", "too_large"))
        if not gw.limit(who.get("id") or peer, remote):
            rec["status"] = 429
            return self._reply(429, _err(429, "Requests are too frequent", "rate_limited"), {"Retry-After": "1"})

        stream = False
        ctype = (self.headers.get("Content-Type") or "").lower()
        if body and "json" in ctype and len(body) <= 8 * 1024 * 1024:
            try:
                j = json.loads(body)
            except ValueError:
                j = None
            if isinstance(j, dict):
                m = j.get("model")
                rec["model"] = m if isinstance(m, str) else None
                stream = bool(j.get("stream"))
                real = gw.resolve_model(m) if isinstance(m, str) else None
                if real and real != m:
                    j["model"] = real
                    body = json.dumps(j, ensure_ascii=False).encode()
                    rec["alias"] = m
                    rec["model"] = real
        rec["stream"] = stream

        up = gw.upstream
        if not up:
            rec["status"] = 503
            return self._reply(503, _err(503, "Engine is not running", "engine_unavailable"), {"Retry-After": "2"})
        self._forward(gw, rec, up, body, t0)

    def _kernel(self, gw: "Gateway", rec: dict, path: str, peer: str, remote: bool):
        """The launcher's own /api/v1/*: the kernel answers (pairing needs no token; the rest needs one)."""
        # small bodies only: pairing is answered before any token is checked
        body = self._read_body(KERNEL_MAX_BODY) if self.command in ("POST", "PUT", "PATCH") else b""
        if body is None:
            rec["status"] = 413
            return self._reply(413, _err(413, "Request too large or malformed", "too_large"))
        try:
            j = json.loads(body) if body else {}
        except ValueError:
            j = {}
        who = gw.authorize(self.headers, peer, remote)
        if who:
            rec["identity"], rec["name"] = who.get("id"), who.get("name")
        status, obj = gw.kernel_api(self.command, path, j if isinstance(j, dict) else {}, who, peer, remote)
        if status == 401:
            gw.fail(peer, remote)
        rec["status"] = status
        self._reply(status, json.dumps(obj, ensure_ascii=False).encode())

    def _forward(self, gw: "Gateway", rec: dict, up: dict, body: bytes, t0: float):
        cls = http.client.HTTPSConnection if up.get("tls") else http.client.HTTPConnection
        conn = cls(up.get("host") or "127.0.0.1", up["port"], timeout=8)
        try:
            conn.connect()
        except OSError:
            rec["status"] = 503
            return self._reply(503, _err(503, "Engine is not ready yet (starting or loading the model); try again "
                                              "later", "engine_unavailable"), {"Retry-After": "2"})
        conn.sock.settimeout(None)                      # thinking can be silent for a long time
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP | {"host", "content-length", "authorization", "x-api-key"}}
        headers["Host"] = f"{up.get('host') or '127.0.0.1'}:{up['port']}"
        base = (up.get("base") or "").rstrip("/")             # an external service's path prefix, e.g. /openai
        if up.get("key"):
            headers["Authorization"] = "Bearer " + up["key"]
        if body or self.command in ("POST", "PUT", "PATCH"):
            headers["Content-Length"] = str(len(body))
        done = threading.Event()
        threading.Thread(target=self._watch_client, args=(conn, done), daemon=True, name="gw-watch").start()
        try:
            try:
                conn.request(self.command, base + self.path if base else self.path, body=body or None, headers=headers)
                resp = conn.getresponse()
            except (OSError, http.client.HTTPException) as e:
                rec["status"] = 502
                rec["error"] = str(e)
                if not self.close_connection and not done.is_set():
                    self._reply(502, _err(502, "Engine did not respond normally: " + str(e), "bad_gateway"))
                return
            rec["status"] = resp.status
            rec["ttft_s"] = round(time.time() - t0, 3)
            rid = resp.getheader("X-Request-Id")
            if rid:
                rec["request_id"] = rid
                gw.remember(rid, rec)
            length = resp.getheader("Content-Length")
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                if k.lower() in HOP | {"content-length", "server", "date"}:
                    continue
                self.send_header(k, v)
            if length is not None and self.command != "HEAD":
                self.send_header("Content-Length", length)
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command == "HEAD":
                return
            head, tail, total, whole = b"", b"", 0, bytearray()
            json_body = "json" in (resp.getheader("Content-Type") or "").lower()
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                total += len(chunk)
                if total == len(chunk):
                    head = chunk[:4096]
                tail = (tail + chunk)[-16384:]
                if json_body and len(whole) < 2 * 1024 * 1024:
                    whole += chunk
            rec["bytes"] = total
            u = parse_usage(bytes(whole) if json_body and whole else head, tail if not json_body else b"")
            if u:
                rec["usage"] = u
        finally:
            done.set()
            conn.close()

    def _watch_client(self, conn: http.client.HTTPConnection, done: threading.Event):
        """While the engine works, notice that the caller went away and cancel the engine's request."""
        sock = self.connection
        while not done.wait(0.4):
            try:
                r, _, _ = select.select([sock], [], [], 0)
                if r and sock.recv(1, socket.MSG_PEEK) == b"":
                    self.close_connection = True
                    done.set()
                    try:
                        if conn.sock:
                            conn.sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    conn.close()
                    return
            except (OSError, ValueError):
                return


class Gateway:
    def __init__(self, log=lambda text, level="info": None, authorize=None, scope_for=None, resolve_model=None,
                 remote_manage=lambda: False, rate_per_second: float = 50.0):
        self.log = log
        self._authorize = authorize or (lambda headers, peer, remote: {"id": "local", "name": "This computer", "scopes": list(SCOPES)})
        self._scope_for = scope_for
        self._resolve_model = resolve_model or (lambda name: None)
        self.remote_manage = remote_manage
        self.kernel_api = None                          # (method, path, body, who, peer, remote) -> (status, obj)
        self.upstream: dict | None = None               # {"port", "key"}
        self.servers: dict[str, _Server] = {}
        self.records: deque = deque(maxlen=500)
        self.usage: dict[str, dict] = {}                # identity id -> {requests, input, output, last}
        self.by_request_id: dict[str, str] = {}         # engine request id -> identity id (joined into the statistics)
        self._rid_order: deque = deque(maxlen=4000)
        self.on_record = None
        self._fails: dict[str, list] = {}
        self._locked: dict[str, float] = {}
        self._buckets: dict[str, list] = {}
        self._rate = rate_per_second
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ the doors
    def open(self, name: str, host: str, port: int, remote: bool = False) -> None:
        self.close(name)
        srv = _Server((host, port), _Handler, self, name, remote)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True, name=f"gateway-{name}").start()
        self.servers[name] = srv
        self.log(f'Gateway listener "{name}" open: {host}:{port}' + (" (Remote only: token always required)" if remote else ""))

    def close(self, name: str | None = None) -> None:
        for n in ([name] if name else list(self.servers)):
            srv = self.servers.pop(n, None)
            if srv:
                try:
                    srv.shutdown()
                    srv.server_close()
                except OSError:
                    pass

    def running(self, name: str = "main") -> bool:
        return name in self.servers

    def port(self, name: str = "main") -> int | None:
        s = self.servers.get(name)
        return s.server_address[1] if s else None

    def set_upstream(self, port: int | None, key: str | None = None, host: str = "127.0.0.1", tls: bool = False, base: str = "") -> None:
        """Where requests go: the engine on this machine (loopback, no key), or an external service."""
        self.upstream = {"port": port, "key": key, "host": host, "tls": tls, "base": base} if port else None

    def upstream_alive(self) -> bool:
        up = self.upstream
        if not up:
            return False
        try:
            with socket.create_connection((up.get("host") or "127.0.0.1", up["port"]), timeout=0.5):
                return True
        except OSError:
            return False

    # ------------------------------------------------------------------ policy (kernel callbacks)
    def authorize(self, headers, peer: str, remote: bool) -> dict | None:
        return self._authorize(headers, peer, remote)

    def scope_for(self, method: str, path: str) -> str | None:
        if self._scope_for:
            return self._scope_for(method, path)
        if path in MONITOR_PATHS:
            return "monitor" if method in ("GET", "HEAD") else None
        if not path.startswith("/v1/"):
            return None
        if path in CHAT_PATHS:
            return "chat"
        return "monitor" if method in ("GET", "HEAD") else "manage"

    def resolve_model(self, name: str) -> str | None:
        return self._resolve_model(name)

    def limit(self, who: str, remote: bool) -> bool:
        """Token bucket per caller: `rate` requests a second, a burst of twice that (remote entries: a fifth)."""
        rate = self._rate / (5 if remote else 1)
        now = time.time()
        with self._lock:
            tokens, last = self._buckets.get(who, [rate * 2, now])
            tokens = min(rate * 2, tokens + (now - last) * rate)
            ok = tokens >= 1
            self._buckets[who] = [tokens - 1 if ok else tokens, now]
            if len(self._buckets) > 2000:
                self._buckets.clear()
        return ok

    @staticmethod
    def _fail_key(peer: str, remote: bool) -> str | None:
        """Whom wrong tokens are counted against. A caller on the network: its address. On a remote door every caller
        comes from 127.0.0.1 (the private network's tunnel forwards from there), so the door itself is counted: wrong
        tokens there lock the door for a while rather than nobody. This machine on the local door: never locked."""
        if not is_loopback(peer):
            return peer
        return "remote-door" if remote else None

    def fail(self, peer: str, remote: bool = False) -> None:
        key = self._fail_key(peer, remote)
        if key is None:
            return
        now = time.time()
        with self._lock:
            hits = [t for t in self._fails.get(key, []) if now - t < FAIL_WINDOW] + [now]
            self._fails[key] = hits
            if len(self._fails) > 5000:                 # many addresses each trying once: forget the oldest
                for k in list(self._fails)[:2500]:
                    self._fails.pop(k, None)
            if len(hits) >= FAIL_LIMIT:
                if len(self._locked) > 5000:             # many addresses locked once: drop the ones already over
                    self._locked = {k: t for k, t in self._locked.items() if t > now}
                self._locked[key] = now + LOCK_SECONDS
                self._fails.pop(key, None)
                self.log(f"{key} had {FAIL_LIMIT} token errors within {int(FAIL_WINDOW)} s; locked for {int(LOCK_SECONDS)} s", "warn")

    def locked(self, peer: str, remote: bool = False) -> bool:
        key = self._fail_key(peer, remote)
        if key is None:
            return False
        with self._lock:
            until = self._locked.get(key)
            if until and until > time.time():
                return True
            self._locked.pop(key, None)
        return False

    # ------------------------------------------------------------------ records
    def remember(self, request_id: str, rec: dict) -> None:
        with self._lock:
            if len(self._rid_order) == self._rid_order.maxlen:
                self.by_request_id.pop(self._rid_order[0], None)
            self._rid_order.append(request_id)
            self.by_request_id[request_id] = rec.get("identity") or "local"

    def client_of(self, request_id: str) -> str | None:
        return self.by_request_id.get(request_id)

    def _finish(self, rec: dict) -> None:
        self.records.append(rec)
        who = rec.get("identity")
        if who:
            with self._lock:
                u = self.usage.setdefault(who, {"requests": 0, "input": 0, "output": 0, "last": 0.0, "name": rec.get("name")})
                u["requests"] += 1
                u["last"] = rec["ts"]
                u["input"] += (rec.get("usage") or {}).get("input", 0)
                u["output"] += (rec.get("usage") or {}).get("output", 0)
        if self.on_record:
            try:
                self.on_record(rec)
            except Exception:                         # noqa: BLE001
                pass

    def recent(self, limit: int = 100) -> list[dict]:
        return list(self.records)[-limit:][::-1]
