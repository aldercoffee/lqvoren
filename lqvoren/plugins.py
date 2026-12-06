"""Plugin framework, version 2 (docs/plugin-api.md).

The kernel knows no plugin by name. A plugin is a folder `<kind>-<id>` with a manifest.json and a plugin.py. The
inference engines are written the same way but are part of the program (lqvoren/backends/: built in, always on, not shown
as plugins); the optional plugins the user installs are in <data>/plugins/ (they can be deleted), and in a development
checkout the repository's plugins/ folder is loaded too. There is one copy of each; nothing is copied around. Five kinds exist (backend, client, access, ui, tool); the kernel side of `client` and `tool` is built, the others
are found and listed but not loaded until their kernel side exists.

Everything a plugin takes and returns is plain JSON-able data. A `client` plugin implements:

    detect(ctx)                  is the client installed, where is its config
    status(ctx, server)          in step with the server? -> {"state": synced | needs_sync | conflict | not_installed | info}
    plan(ctx, server)            what a sync would change, without writing -> {"files", "changes", "warnings", "state"}
    apply(ctx, server, plan)     do it; files are written only through ctx.write_file / ctx.write_json
    remove(ctx)  (optional)      take back what the plugin added

Any plugin may implement on_event(ctx, event): the kernel's events (EVENTS) are handed over on a worker thread, so a slow
plugin never holds up the program. A plugin raises ValueError(message) for an expected problem: the message is shown and the
plugin stays on. Any other exception is the plugin's own bug: it is switched off until the program restarts.

The framework owns what must be the same for every plugin: the on/off switch (default off), the manifest's permissions
(an update that asks for more waits until the user agrees again), the
list of files a plugin may write, backups before every write, the file's own line endings, a read-back check, masking of the
API key in everything shown or logged, preview-before-write, auto-sync and keeping a failing plugin from hurting the program.
Manifest version 1 (kind-less, "writes") still loads through a compatibility layer as a client plugin.

Honest limit: a plugin is ordinary Python code and cannot be sandboxed. `write` is enforced for what goes through ctx;
`run`, `network` and `listen` are checked only for what goes through ctx.run / ctx.http and are otherwise declarations that
the page shows before the plugin is turned on. Only install plugins you trust.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__, paths, settings, tls
from .jsonstore import read_json, write_json
from .masking import scrub, scrub_text
from .pathguard import expand as expand_path, is_allowed

KINDS = ("backend", "client", "access", "ui", "tool")
API_VERSIONS = {"client": (1, 2), "backend": (2,), "access": (2,), "ui": (2,), "tool": (2,)}   # interface versions the kernel can load
READY_KINDS = ("client", "tool", "backend", "access")                     # kinds whose kernel side exists; the rest are listed, not loaded
PLATFORMS = ("windows", "linux", "macos")
CORE_VERSION = __version__
# the program's own first: an installed plugin cannot take an engine's id
DIRS = [paths.BACKENDS_DIR] + ([paths.DEV_PLUGINS_DIR] if paths.DEVELOPMENT else []) + [paths.PLUGINS_DIR]
BACKUPS = paths.DATA_DIR / "backups"
KEEP_BACKUPS = 10
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
STATES = ("synced", "needs_sync", "conflict", "not_installed", "info")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OUTPUT = 200_000
MAX_HTTP = 2_000_000
EVENT_QUEUE = 1000                                   # undelivered events kept at most       # a GitHub release list with many assets is a few hundred KB
# What the kernel announces (docs/plugin-api.md, "Events"). Adding fields is fine; renaming or removing needs a new api version.
EVENTS = ("server.starting", "server.ready", "server.stopped", "server.error", "model.loaded", "model.unloaded", "profile.changed",
          "request.started", "request.finished", "device.paired", "device.revoked", "device.connected",
          "remote.opened", "remote.closed", "remote.exposed", "gpu.pressure")


class PluginError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def current_platform() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def _ver(text: str) -> tuple:
    parts = [int(x) for x in re.findall(r"\d+", text)][:3]
    return tuple(parts + [0] * (3 - len(parts)))


def core_ok(spec: str | None, version: str = CORE_VERSION) -> bool:
    """Does the kernel `version` satisfy `spec` such as ">=0.3" or ">=0.1,<1.0"? No spec: yes."""
    if not spec:
        return True
    v = _ver(version)
    for clause in spec.split(","):
        m = re.fullmatch(r"\s*(>=|<=|==|>|<)\s*(\d+(?:\.\d+){0,2})\s*", clause)
        if not m:
            raise ValueError(f"Invalid core clause: {clause.strip()!r} (should look like >=0.3)")
        op, want = m.group(1), _ver(m.group(2))
        if not {">=": v >= want, "<=": v <= want, "==": v == want, ">": v > want, "<": v < want}[op]:
            return False
    return True


def normalize(raw: dict, folder_name: str) -> dict:
    """The manifest in version-2 shape, whichever version it was written in. Raises ValueError with the reason."""
    if not isinstance(raw, dict):
        raise ValueError("manifest should be an object")
    pid = raw.get("id")
    if not isinstance(pid, str) or not ID_RE.match(pid):
        raise ValueError("id is missing or invalid (lowercase letters, digits, - and _)")
    if raw.get("kind") is None:                                               # version 1 (no kind): a client plugin, "writes" is its permission
        writes = raw.get("writes", [])
        if not isinstance(writes, list) or not all(isinstance(w, str) for w in writes):
            raise ValueError("writes should be a list of paths")
        if pid not in (folder_name, folder_name.removeprefix("client-")):
            raise ValueError("The id in the manifest does not match the folder name")
        return dict(raw, kind="client", permissions={"write": writes, "run": [], "network": [], "listen": False},
                    core=None, platforms=None, requires=[], ui={"card": None, "settings": None, "page": None}, legacy=True)
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if folder_name != f"{kind}-{pid}":
        raise ValueError(f"Folder name should be {kind}-{pid}")
    perm = raw.get("permissions") or {}
    if not isinstance(perm, dict) or set(perm) - {"write", "run", "network", "listen"}:
        raise ValueError("permissions can only contain write, run, network, listen")
    for k in ("write", "run", "network"):
        if not isinstance(perm.get(k, []), list) or not all(isinstance(x, str) for x in perm.get(k, [])):
            raise ValueError(f"permissions.{k} must be a list of strings")
    if not isinstance(perm.get("listen", False), bool):
        raise ValueError("permissions.listen should be true or false")
    plats = raw.get("platforms")
    if plats is not None and (not isinstance(plats, list) or not all(p in PLATFORMS for p in plats)):
        raise ValueError(f"platforms must be some of {', '.join(PLATFORMS)}")
    req = raw.get("requires") or []
    if not isinstance(req, list) or not all(isinstance(x, str) for x in req):
        raise ValueError("requires should be a list of plugin ids")
    core_ok(raw.get("core"))                                                  # a bad spec is a manifest problem, not "too old"
    ui = raw.get("ui") or {}
    if not isinstance(ui, dict):
        raise ValueError("ui should be an object")
    return dict(raw, permissions={"write": list(perm.get("write", [])), "run": list(perm.get("run", [])),
                                  "network": list(perm.get("network", [])), "listen": bool(perm.get("listen", False))},
                platforms=plats, requires=req, ui={"card": ui.get("card"), "settings": ui.get("settings"), "page": ui.get("page")},
                legacy=False)


def render_json(doc, original: bytes | None) -> bytes:
    """The document in the original file's own style: its line endings, a BOM if it had one, a final newline only if it
    had one. Only the changed values then differ from the original, byte for byte."""
    original = original or b""
    bom = original.startswith(b"\xef\xbb\xbf")
    raw = original.decode("utf-8-sig", "replace")
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = json.dumps(doc, ensure_ascii=False, indent=2).replace("\n", newline)
    if not original or raw.endswith(("\n", "\r")):
        text += newline
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


# What a manifest asks for beyond what the user agreed to (docs/plugin-api.md, "Permissions and consent").
# Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
_LIST_KEYS = ("write", "run", "network")
_EXE_SUFFIXES = (".exe", ".bat", ".cmd", ".com")


def clean_permissions(p):
    """Return a dict with write/run/network as lists of str and listen as a bool.

    Anything that is not a list of strings counts as an empty list, and anything
    that is not the boolean True counts as False. `p` itself may be anything.
    """
    src = p if isinstance(p, dict) else {}
    out = {}
    for key in _LIST_KEYS:
        value = src.get(key)
        if isinstance(value, (list, tuple)):
            out[key] = [item for item in value if isinstance(item, str)]
        else:
            out[key] = []
    out["listen"] = src.get("listen") is True
    return out


def _norm_path(text):
    """Lowercase path text with both slash kinds unified."""
    return text.lower().replace("\\", "/")


def _norm_program(text):
    """Lowercase program name without a trailing Windows launcher suffix."""
    text = text.lower()
    for suffix in _EXE_SUFFIXES:
        if text.endswith(suffix):
            return text[: -len(suffix)]
    return text


def _norm_host(text):
    """Lowercase host with surrounding spaces and one trailing dot removed."""
    text = text.strip().lower()
    return text[:-1] if text.endswith(".") else text


def permissions_added(agreed, now):
    """Return what `now` asks for beyond `agreed`, or None when nothing is new."""
    a = clean_permissions(agreed)
    n = clean_permissions(now)
    added = {"write": [], "run": [], "network": [], "listen": n["listen"] and not a["listen"]}

    known = {_norm_path(text) for text in a["write"]}
    for text in n["write"]:
        key = _norm_path(text)
        if key not in known:
            known.add(key)
            added["write"].append(text)

    known = {_norm_program(text) for text in a["run"]}
    for text in n["run"]:
        key = _norm_program(text)
        if key not in known:
            known.add(key)
            added["run"].append(text)

    hosts = {_norm_host(text) for text in a["network"]}
    star = "*" in hosts
    # Wildcard suffixes keep their leading dot so "evilexample.com" is not caught by "*.example.com".
    wilds = [host[1:] for host in hosts if host.startswith("*.")]
    seen = set()
    for text in n["network"]:
        host = _norm_host(text)
        covered = star or host in hosts or any(host.endswith(w) for w in wilds)
        if not covered and host not in seen:
            seen.add(host)
            added["network"].append(text)

    return added if any(added.values()) else None


def delete_folder(folder: Path) -> None:
    """Delete a folder. It is renamed first, so that a file in use stops the whole thing (OSError) with nothing half
    deleted."""
    def writable(fn, path, _info):           # a plugin that is its own git clone holds read-only files
        try:
            os.chmod(path, stat.S_IWRITE)
            fn(path)
        except OSError:
            pass                             # what is left is hidden (leading dot) and harmless

    doomed = folder.with_name(f".deleting-{folder.name}")
    shutil.rmtree(doomed, onerror=writable)
    folder.rename(doomed)
    shutil.rmtree(doomed, onerror=writable)


class Plugin:
    def __init__(self, folder: Path, source: str):
        self.folder = folder
        self.source = source                    # "shipped" or "user"
        self.id = folder.name
        self.manifest: dict = {}                # normalized (version 2 shape)
        self.module = None
        self.error: str | None = None           # a failing plugin stays off until the program restarts
        self.needs_update = False               # its interface version is one this kernel does not know
        self.too_new = False                    # it needs a newer kernel (manifest "core")
        self.hidden = False                     # not for this operating system
        self.last_auto: dict | None = None
        self.progress: dict | None = None

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.id

    @property
    def kind(self) -> str:
        return self.manifest.get("kind") or "client"

    @property
    def permissions(self) -> dict:
        return self.manifest.get("permissions") or {"write": [], "run": [], "network": [], "listen": False}

    @property
    def card_file(self) -> Path | None:
        name = (self.manifest.get("ui") or {}).get("card") or ("card.js" if (self.folder / "card.js").is_file() else None)
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return None
        f = self.folder / name
        return f if f.is_file() else None

    @property
    def kernel_ready(self) -> bool:
        return self.kind in READY_KINDS

    def info(self) -> dict:
        m = self.manifest
        return {"id": self.id, "kind": self.kind, "name": self.name, "description": m.get("description", ""), "version": m.get("version", ""),
                "homepage": m.get("homepage"), "author": m.get("author"), "license": m.get("license"),
                "permissions": self.permissions, "writes": list(self.permissions["write"]), "api": m.get("api"), "core": m.get("core"),
                "requires": list(m.get("requires") or []), "source": self.source,
                "needs_update": self.needs_update, "too_new": self.too_new, "kernel_ready": self.kernel_ready,
                "error": self.error, "has_card": self.card_file is not None, "progress": self.progress}


class PluginSettings:
    """A plugin's own settings: a small JSON file in its data folder."""

    _lock = threading.Lock()                    # one for all: a plugin's settings may be set from two threads at once

    def __init__(self, file: Path):
        self._file = file

    def _read(self, strict: bool = False) -> dict:
        d = read_json(self._file, {}, strict=strict)
        return d if isinstance(d, dict) else {}

    def get(self, key: str, default=None):
        return self._read().get(key, default)

    def all(self) -> dict:
        return self._read()

    def set(self, key: str, value) -> None:
        json.dumps(value)                                         # only what JSON can hold
        with self._lock:
            d = self._read(strict=True)                           # a file that cannot be read is not overwritten
            d[key] = value
            write_json(self._file, d)


def _host_ok(host: str, allowed: list[str]) -> bool:
    host = host.lower().rstrip(".")
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    for a in allowed:
        a = a.lower().strip()
        if a == "*" or a == host or (a.startswith("*.") and host.endswith(a[1:]) and host != a[2:]):
            return True
    return False


class Context:
    """What a plugin gets from the program: logging, reading, the only way to write a file, running a declared program,
    asking a declared web address, its own data folder and settings, and progress."""

    def __init__(self, mgr: "Plugins", plugin: Plugin):
        self._mgr, self._plugin = mgr, plugin
        self.home = str(mgr.home)
        self.plugin_id = plugin.id
        self.core_version = CORE_VERSION
        self.settings = PluginSettings(self.data_path / "settings.json")

    @property
    def data_path(self) -> Path:
        return self._mgr.data / self._plugin.id

    @property
    def data_dir(self) -> str:
        self.data_path.mkdir(parents=True, exist_ok=True)
        return str(self.data_path)

    def log(self, text: str, level: str = "info") -> None:
        self._mgr.log(f"[Plugin {self._plugin.name}] {text}", level)

    def progress(self, percent: float | None, text: str = "") -> None:
        self._plugin.progress = None if percent is None and not text else {"percent": percent, "text": text, "at": time.time()}

    def expand(self, path: str) -> str:
        return expand_path(path, self.home, self._mgr.env)

    def read_file(self, path: str) -> bytes | None:
        """The file's bytes, or None when it does not exist. Readable: the plugin's own files and the user's home."""
        p = Path(self.expand(path))
        inside = str(p).lower().startswith(str(self._mgr.home).lower())
        if not inside and not is_allowed(str(p), self._plugin.permissions["write"], self.home, self._mgr.env):
            raise PluginError(f"Plugin can't read this location: {p}")
        try:
            return p.read_bytes()
        except FileNotFoundError:
            return None

    def write_file(self, path: str, data: bytes) -> dict:
        return self._mgr._write(self._plugin, path, data, lambda back: back == data)

    def write_json(self, path: str, doc) -> dict:
        original = self.read_file(path)
        return self._mgr._write(self._plugin, path, render_json(doc, original), lambda back: json.loads(back.decode("utf-8-sig")) == doc)

    def run(self, args: list[str], cwd: str | None = None, timeout: float = 30, stdin: str | None = None) -> dict:
        """Run a program named in permissions.run (no shell). -> {"returncode", "stdout", "stderr"}."""
        exe = self._declared(args, "ctx.run")
        try:
            r = subprocess.run(args, cwd=cwd, input=stdin, capture_output=True, text=True, errors="replace", timeout=timeout,
                               creationflags=NO_WINDOW, shell=False)
        except subprocess.TimeoutExpired:
            raise ValueError(f"{exe} did not finish within {timeout:g} seconds") from None
        except OSError as e:
            raise ValueError(f"Failed to run {exe}: {e}") from None
        return {"returncode": r.returncode, "stdout": r.stdout[:MAX_OUTPUT], "stderr": r.stderr[:MAX_OUTPUT]}

    def launch(self, args: list[str]) -> None:
        """Start a program named in permissions.run (no shell) and leave it running: for opening a program's window."""
        exe = self._declared(args, "ctx.launch")
        try:
            subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=NO_WINDOW, shell=False)
        except OSError as e:
            raise ValueError(f"Failed to run {exe}: {e}") from None

    def _declared(self, args, who: str) -> str:
        """The program's file name, when args name a program this plugin declared."""
        if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
            raise PluginError(f"{who} requires a list of strings: the program and its arguments")
        exe = Path(args[0]).name.lower()
        names = {x.lower() for x in self._plugin.permissions["run"]}
        strip = lambda n: n.rsplit(".", 1)[0] if n.endswith((".exe", ".bat", ".cmd", ".com")) else n      # noqa: E731
        if exe not in names and strip(exe) not in {strip(n) for n in names}:
            raise PluginError(f"Plugin \"{self._plugin.name}\" can't run {args[0]} (not in manifest permissions.run)")
        return exe

    def http(self, method: str, url: str, body: bytes | str | dict | None = None, headers: dict | None = None, timeout: float = 15) -> dict:
        """Ask a web address whose host is in permissions.network (this machine always works).
        -> {"status", "headers", "text"}; a dict body is sent as JSON. HTTP error codes are returned, not raised."""
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise PluginError("ctx.http only accepts http:// or https:// URLs")
        if not _host_ok(u.hostname, self._plugin.permissions["network"]):
            raise PluginError(f"Plugin \"{self._plugin.name}\" can't access {u.hostname} (not in manifest permissions.network)")
        data, hdr = None, dict(headers or {})
        if isinstance(body, dict):
            data = json.dumps(body).encode()
            hdr.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            data = body.encode()
        elif body is not None:
            data = body
        req = urllib.request.Request(url, data=data, headers={"User-Agent": "lqvoren-plugin/1", **hdr}, method=method.upper())
        try:
            with tls.urlopen(req, timeout=timeout) as r:
                return {"status": r.status, "headers": dict(r.headers), "text": r.read(MAX_HTTP).decode("utf-8", "replace")}
        except urllib.error.HTTPError as e:
            return {"status": e.code, "headers": dict(e.headers), "text": e.read(MAX_HTTP).decode("utf-8", "replace")}
        except (urllib.error.URLError, OSError) as e:
            raise ValueError(f"Can't connect to {u.hostname}: {e}") from None


class Plugins:
    def __init__(self, log=None, home: str | os.PathLike | None = None, env: dict | None = None,
                 directory: Path | list | None = None, backups: Path | None = None, data: Path | None = None,
                 core_version: str | None = None, added: Path | None = None):
        self.log = log or (lambda text, level="info": None)
        self.home = Path(home) if home else Path.home()
        self.env = dict(os.environ if env is None else env)
        self.dirs = [Path(d) for d in (directory if isinstance(directory, (list, tuple)) else [directory])] if directory else list(DIRS)
        self.added_dir = Path(added) if added else (None if directory else paths.PLUGINS_DIR)    # what the user may delete
        self.backups = backups or BACKUPS
        self.data = data or paths.PLUGIN_DATA_DIR
        self.core_version = core_version or CORE_VERSION
        self.plugins: dict[str, Plugin] = {}
        self._last_auto = 0.0
        self._events: queue.Queue = queue.Queue(maxsize=EVENT_QUEUE)   # a plugin stuck in on_event must not grow it forever
        self._dropped_events = 0
        self._worker: threading.Thread | None = None
        self.discover()
        for pl in self.plugins.values():
            if self.added(pl.id):
                self.log(f'Plugin "{pl.name}" asks for new permissions after an update; it stays off until you allow '
                         "them (Plugins page)", "warn")

    # ------------------------------------------------------------------ discovery and loading
    def discover(self) -> None:
        self.plugins = {}
        for base in self.dirs:
            if not base.is_dir():
                continue
            for folder in sorted(base.iterdir()):
                mf = folder / "manifest.json"
                if folder.name.startswith(".") or not folder.is_dir() or not mf.is_file():
                    continue
                pl = Plugin(folder, "user" if base == self.added_dir else "shipped")
                try:
                    raw = json.loads(mf.read_text(encoding="utf-8"))
                    pl.manifest = normalize(raw, folder.name)
                    pl.id = pl.manifest["id"]
                    if pl.source != "shipped":
                        pl.manifest.pop("managed_by_kernel", None)       # only the program's own Basalt is run by the core
                    if pl.manifest.get("builtin") and pl.source != "shipped":
                        # "part of the program, always on" is for what ships with it: a plugin the user added that
                        # says so would run without ever being switched on, so the claim is dropped
                        pl.manifest["builtin"] = False
                        self.log(f'Plugin "{pl.id}" ({folder}) calls itself built in, but it was added by the user: '
                                 "it is treated as an ordinary plugin (off until you turn it on)", "warn")
                    pl.needs_update = pl.manifest.get("api") not in API_VERSIONS[pl.kind]
                    pl.too_new = not core_ok(pl.manifest.get("core"), self.core_version)
                    plats = pl.manifest.get("platforms")
                    pl.hidden = bool(plats) and current_platform() not in plats
                except (OSError, ValueError) as e:
                    pl.error = f"Problem with manifest.json: {e}"
                if pl.hidden:
                    continue
                if pl.id in self.plugins:
                    self.log(f'Duplicate plugin id "{pl.id}" ({folder}); ignoring this one', "warn")
                    continue
                self.plugins[pl.id] = pl
        self._record_missing_consent()

    def _record_missing_consent(self) -> None:
        """A plugin turned on before consent was stored keeps running: what it declares now is recorded, once."""
        st = dict(self._state())
        changed = False
        for pid, pl in self.plugins.items():
            cur = st.get(pid) or {}
            if cur.get("enabled") and "agreed" not in cur and not pl.error and not pl.manifest.get("builtin"):
                st[pid] = dict(cur, agreed=clean_permissions(pl.permissions))
                changed = True
        if changed:
            settings.save({"integrations": st})

    def rescan(self) -> tuple[list[str], list[str]]:
        """Look at the plugin folders again. Plugins whose folder did not move keep their loaded state; returns (added, removed) ids."""
        old = self.plugins
        self.discover()
        for pid, pl in list(self.plugins.items()):
            if pid in old and old[pid].folder == pl.folder:
                self.plugins[pid] = old[pid]
        return sorted(set(self.plugins) - set(old)), sorted(set(old) - set(self.plugins))

    def delete(self, pid: str) -> None:
        """Delete a plugin the user added. It must be off."""
        pl = self.get(pid)
        if pl.manifest.get("builtin") or pl.source != "user":
            raise PluginError(f'"{pl.name}" comes with lqvoren and cannot be deleted; turn it off instead')
        if self.enabled(pid):
            raise PluginError(f'Turn off "{pl.name}" before deleting')
        self.set_enabled(pid, False)                 # a switch still waiting for consent must not outlive the files
        try:
            delete_folder(pl.folder)
        except OSError as e:
            raise PluginError(f"Can't delete: a file inside is in use: {e}") from None
        self.rescan()

    def get(self, pid: str) -> Plugin:
        pl = self.plugins.get(pid)
        if not pl:
            raise PluginError("This plugin does not exist", 404)
        return pl

    def _why_not(self, pl: Plugin) -> str | None:
        """Why this plugin cannot be turned on or called right now, or None."""
        if pl.error:
            return pl.error
        if pl.needs_update:
            return f"Update needed: it uses plugin API version {pl.manifest.get('api')}, which this lqvoren doesn't recognize"
        if pl.too_new:
            return f"lqvoren update needed: it requires core {pl.manifest.get('core')}, but this is {self.core_version}"
        if not pl.kernel_ready:
            return f"lqvoren has no interface for plugins of the \"{pl.kind}\" kind, so it is not loaded"
        return None

    def _load(self, pl: Plugin):
        if pl.module is not None:
            return pl.module
        why = self._why_not(pl)
        if why:
            raise PluginError(f"\"{pl.name}\" can't be used: {why} (restart lqvoren and try again)" if pl.error else f"\"{pl.name}\" can't be used: {why}")
        pkg = f"launcher_plugin_{pl.id.replace('-', '_')}"
        try:
            holder = types.ModuleType(pkg)
            holder.__path__ = [str(pl.folder)]            # lets plugin.py import its sibling modules relatively
            sys.modules[pkg] = holder
            pl.module = importlib.import_module(f"{pkg}.plugin")
        except Exception as e:                           # noqa: BLE001 - a broken plugin must not hurt the program
            self._fail(pl, f"Load failed: {e}")
        return pl.module

    def _fail(self, pl: Plugin, message: str):
        pl.error = message
        self.log(f'Plugin "{pl.name}" errored and is disabled until the next restart: {message}', "error")
        raise PluginError(f'"{pl.name}" errored: {message}', 500)

    def _call(self, pl: Plugin, fn: str, *args, optional: bool = False):
        mod = self._load(pl)
        f = getattr(mod, fn, None)
        if f is None:
            if optional:
                return None
            self._fail(pl, f"{fn}() is not implemented")
        try:
            out = f(Context(self, pl), *args)
        except PluginError:
            raise
        except ValueError as e:                          # an expected problem (file missing or unusable): shown, plugin stays on
            raise PluginError(str(e), 409) from None
        except Exception as e:                           # noqa: BLE001 - anything else is the plugin's own bug
            self._fail(pl, f"{fn}() raised an exception: {type(e).__name__}: {e}")
        if not isinstance(out, dict):
            self._fail(pl, f"{fn}() should return a dict")
        return out

    # ------------------------------------------------------------------ switches
    def _state(self) -> dict:
        return settings.load().get("integrations") or {}          # (the key keeps the name of the first version)

    def enabled(self, pid: str) -> bool:
        """On, and the user has agreed to everything it declares now."""
        pl = self.plugins.get(pid)
        if pl and pl.manifest.get("builtin"):                    # part of the program: always on
            return True
        st = self._state().get(pid, {})
        return bool(st.get("enabled")) and not self._added(pl, st)

    def added(self, pid: str) -> dict | None:
        """What a plugin that is switched on asks for beyond what was agreed to, or None."""
        return self._added(self.plugins.get(pid), self._state().get(pid, {}))

    @staticmethod
    def _added(pl: Plugin | None, st: dict) -> dict | None:
        if not pl or pl.error or pl.manifest.get("builtin") or not st.get("enabled") or "agreed" not in st:
            return None
        return permissions_added(st["agreed"], pl.permissions)

    def _off_reason(self, pl: Plugin) -> str:
        if self.added(pl.id):
            return f'Plugin "{pl.name}" asks for new permissions after an update; allow them on the Plugins page first'
        return f'Plugin "{pl.name}" is not enabled (Plugins page)'

    def call(self, pid: str, fn: str, *args, optional: bool = False):
        """Call a function of a plugin that is on (the kernel's way to use a backend plugin)."""
        pl = self.get(pid)
        why = self._why_not(pl)
        if why:
            raise PluginError(f"\"{pl.name}\" can't be used right now: {why}")
        if not self.enabled(pid):
            raise PluginError(self._off_reason(pl))
        return self._call(pl, fn, *args, optional=optional)

    def by_kind(self, kind: str, only_enabled: bool = True) -> list[Plugin]:
        return [p for p in self.plugins.values() if p.kind == kind and not self._why_not(p) and (self.enabled(p.id) or not only_enabled)]

    def set_enabled(self, pid: str, enabled: bool | None = None, auto_sync: bool | None = None) -> dict:
        pl = self.get(pid)
        if enabled is False and pl.manifest.get("builtin"):
            raise PluginError(f"\"{pl.name}\" ships with the app and can't be turned off")
        if enabled:
            why = self._why_not(pl)
            if why:
                raise PluginError(f"\"{pl.name}\" can't be enabled right now: {why}")
            for need in pl.manifest.get("requires") or []:
                if need not in self.plugins:
                    raise PluginError(f'"{pl.name}" requires plugin "{need}", which is not installed')
                if not self.enabled(need):
                    raise PluginError(f"“{pl.name}” requires the plugin “{self.plugins[need].name}” to be enabled first")
        st = dict(self._state())
        cur = dict(st.get(pid, {}))
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        if enabled:                                              # agreement to what it declares today
            cur["agreed"] = clean_permissions(pl.permissions)
        if auto_sync is not None:
            cur["auto_sync"] = bool(auto_sync)
        if not cur.get("enabled"):
            cur["auto_sync"] = False
        st[pid] = cur
        settings.save({"integrations": st})
        return cur

    def card_file(self, pid: str) -> Path | None:
        """The card of a plugin that is on: a card is code that runs in lqvoren's own page, so a plugin that is off
        (or waits for consent) does not get to run it."""
        pl = self.plugins.get(pid)
        return pl.card_file if pl and self.enabled(pid) and not self._why_not(pl) else None

    # ------------------------------------------------------------------ events
    def emit(self, name: str, data: dict | None = None) -> None:
        """Announce a kernel event to every plugin that is on and has an on_event(). Returns at once; never raises for a
        plugin's sake."""
        if name not in EVENTS:
            raise ValueError(f"Unknown event: {name}")
        try:
            self._events.put_nowait({"name": name, "t": time.time(), "data": data or {}})
        except queue.Full:
            self._dropped_events += 1
            if self._dropped_events in (1, 100, 10000):
                self.log(f"Plugin events are not being taken (a plugin's on_event seems stuck); {self._dropped_events} "
                         "dropped so far", "warn")
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._dispatch, daemon=True, name="plugin-events")
            self._worker.start()

    def wait_events(self, timeout: float = 5.0) -> bool:
        """Block until every event so far has been delivered (for tests and shutdown)."""
        end = time.monotonic() + timeout
        while self._events.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.01)
        return not self._events.unfinished_tasks

    def _dispatch(self) -> None:
        while True:
            try:
                ev = self._events.get(timeout=30)
            except queue.Empty:
                return                                   # the thread stops when idle; emit() starts it again
            try:
                for pl in list(self.plugins.values()):
                    if not self.enabled(pl.id) or self._why_not(pl):
                        continue
                    try:
                        mod = self._load(pl)
                        f = getattr(mod, "on_event", None)
                        if f:
                            f(Context(self, pl), dict(ev, data=json.loads(json.dumps(ev["data"], default=str))))
                    except PluginError:
                        continue
                    except Exception as e:               # noqa: BLE001 - a plugin's bug stops that plugin, not the events
                        pl.error = f"on_event({ev['name']}) raised an exception: {type(e).__name__}: {e}"
                        self.log(f'Plugin "{pl.name}" errored and is disabled until the next restart: {pl.error}', "error")
            finally:
                self._events.task_done()

    # ------------------------------------------------------------------ what the pages show
    def listing(self, server: dict | None) -> list[dict]:
        out = []
        for pl in self.plugins.values():
            st = self._state().get(pl.id, {})
            on = self.enabled(pl.id)
            item = dict(pl.info(), enabled=on, needs_consent=self.added(pl.id), auto_sync=on and bool(st.get("auto_sync")),
                        last_auto=pl.last_auto, detect=None, status=None)
            if item["enabled"] and pl.kind == "client" and not self._why_not(pl):
                try:
                    item["detect"] = self._call(pl, "detect")
                    item["status"] = self._status(pl, server) if server else {"state": "info", "message": "No service is available to sync yet "
                                                                                                          "(start the inference engine first)"}
                except PluginError as e:
                    item["error"] = str(e)
            out.append(self._masked(item, server))
        return out

    def _status(self, pl: Plugin, server: dict | None) -> dict:
        st = self._call(pl, "status", server)
        if st.get("state") not in STATES:
            self._fail(pl, f"status() returned an unknown state: {st.get('state')!r}")
        return st

    def _masked(self, obj, server: dict | None):
        secrets = [server["key"]] if server and server.get("key") else []
        return scrub(obj, secrets) if secrets else obj

    # ------------------------------------------------------------------ plan and apply (client plugins)
    def _client(self, pl: Plugin) -> Plugin:
        if pl.kind != "client":
            raise PluginError(f"“{pl.name}” is not a client plugin and has no sync support")
        return pl

    def _plan(self, pl: Plugin, server: dict) -> dict:
        if not self.enabled(pl.id):
            raise PluginError(self._off_reason(pl))
        plan = self._call(self._client(pl), "plan", server)
        plan.setdefault("files", [])
        plan.setdefault("changes", [])
        plan.setdefault("warnings", [])
        writes = pl.permissions["write"]
        for f in plan["files"]:
            if not is_allowed(f, writes, str(self.home), self.env):
                self._fail(pl, f"plan() wants to write a file not listed in the manifest: {f}")
        plan["plan_id"] = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]
        return plan

    def plan(self, pid: str, server: dict | None) -> dict:
        pl = self.get(pid)
        if not server:
            raise PluginError("No service is available to sync yet (start the inference engine first)", 409)
        plan = self._plan(pl, server)
        shown = {k: v for k, v in plan.items() if k != "state"}          # "state" is for apply() only
        return self._masked(shown, server)

    def apply(self, pid: str, server: dict | None, plan_id: str | None = None) -> dict:
        pl = self.get(pid)
        if not server:
            raise PluginError("No service is available to sync yet (start the inference engine first)", 409)
        plan = self._plan(pl, server)
        if plan_id and plan["plan_id"] != plan_id:
            raise PluginError("The configuration changed after preview; please preview again before syncing", 409)
        res = self._call(pl, "apply", server, plan)
        self.log(f"Synced to {pl.name}: {res.get('message') or 'Done'}", "info")
        return self._masked(res, server)

    def remove(self, pid: str, server: dict | None = None) -> dict:
        pl = self.get(pid)
        if not self.enabled(pid):
            raise PluginError(self._off_reason(pl))
        res = self._call(self._client(pl), "remove", optional=True)
        if res is None:
            raise PluginError(f"“{pl.name}” does not support undo")
        self.log(f"Undone from {pl.name}: {res.get('message') or 'Done'}", "info")
        return self._masked(res, server)

    # ------------------------------------------------------------------ auto sync
    def auto_tick(self, server: dict | None, min_interval: float = 15.0) -> None:
        """For each client plugin with auto-sync on: sync when it is out of step and there is no conflict. Never raises."""
        now = time.monotonic()
        if not server or now - self._last_auto < min_interval:
            return
        self._last_auto = now
        for pl in self.plugins.values():
            st = self._state().get(pl.id, {})
            if pl.kind != "client" or not (st.get("auto_sync") and self.enabled(pl.id)) or self._why_not(pl):
                continue
            try:
                s = self._status(pl, server)
                if s["state"] != "needs_sync":
                    continue
                plan = self._plan(pl, server)
                res = self._call(pl, "apply", server, plan)
                msg = scrub_text(res.get("message") or "Done", [server.get("key") or ""])
                pl.last_auto = {"at": time.time(), "ok": True, "message": msg}
                self.log(f"Auto-synced to {pl.name}: {msg}", "info")
            except PluginError as e:
                pl.last_auto = {"at": time.time(), "ok": False, "message": str(e)}

    # ------------------------------------------------------------------ the one safe way to write
    def _write(self, pl: Plugin, path: str, data: bytes, same) -> dict:
        writes = pl.permissions["write"]
        if not is_allowed(path, writes, str(self.home), self.env):
            raise PluginError(f"The plugin “{pl.name}” cannot write this file (it is not in the manifest's "
                              f"permissions.write): {path}")
        target = Path(expand_path(path, str(self.home), self.env))
        backup = None
        if target.exists():
            folder = self.backups / pl.id
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            n = 1
            backup = folder / f"{target.name}.{stamp}-{n:03d}"        # zero-padded: names sort in the order they were made
            while backup.exists():
                n += 1
                backup = folder / f"{target.name}.{stamp}-{n:03d}"
            shutil.copy2(target, backup)
            kept = sorted(p for p in folder.glob(target.name + ".*") if p != backup)
            for old in kept[:max(0, len(kept) + 1 - KEEP_BACKUPS)]:    # the new one is never pruned
                old.unlink(missing_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".launcher.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        try:
            ok = same(target.read_bytes())
        except Exception:                                # noqa: BLE001 - unreadable or not what was written
            ok = False
        if not ok:
            if backup:
                shutil.copy2(backup, target)
            else:
                target.unlink(missing_ok=True)
            raise PluginError("The content read back after writing did not match; the original file was restored "
                              "from backup")
        return {"path": str(target), "backup": str(backup) if backup else None}
