"""HTTP/JSON API and the static web UI. Listens on 127.0.0.1 only.

Every /api/* call except plain reads needs the header `X-Launcher: 1`, which a page on another site cannot send
without a CORS preflight this server never grants; the Host header must be this machine's.
"""
from __future__ import annotations

import json
import os
import mimetypes
import re
import sys
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import paths, profiles, settings, versions
from .app import App, UserError
from .jsonstore import UnreadableFile

MIME = {".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".png": "image/png",
        ".woff2": "font/woff2", ".json": "application/json", ".txt": "text/plain; charset=utf-8"}
MAX_BODY = 4 << 20


class Routes:
    """(method, regex) -> handler(app, match, query, body) returning a JSON-able value."""

    def __init__(self):
        self.items: list[tuple[str, re.Pattern, object]] = []

    def add(self, method: str, pattern: str):
        def deco(fn):
            self.items.append((method, re.compile("^" + pattern + "$"), fn))
            return fn
        return deco

    def find(self, method: str, path: str):
        for m, rx, fn in self.items:
            if m == method:
                mt = rx.match(path)
                if mt:
                    return fn, mt
        return None, None


R = Routes()


def q1(query: dict, key: str, default=None):
    v = query.get(key)
    return v[0] if v else default


# ---------------------------------------------------------------- reads
@R.add("GET", "/api/overview")
def _overview(app: App, m, q, b):
    return app.overview()


@R.add("GET", "/api/schema")
def _schema(app, m, q, b):
    return app.schema()


@R.add("GET", "/api/versions")
def _versions(app, m, q, b):
    return {"versions": versions.scan()}


@R.add("GET", "/api/versions/(?P<vid>[\\w.-]+)/changelog")
def _changelog(app, m, q, b):
    v = versions.get(m["vid"])
    if not v:
        raise UserError("Version not found", status=404)
    return {"version": v, "text": versions.read_changelog(v)}


@R.add("GET", "/api/models")
def _models(app, m, q, b):
    return app.models(refresh=q1(q, "refresh") == "1")


@R.add("GET", "/api/settings")
def _settings(app, m, q, b):
    return settings.load()


@R.add("GET", "/api/whoami")
def _whoami(app, m, q, b):
    """Which installation answers here: a second lqvoren starting on this port asks, so that it only takes this one for
    itself when the data folder is the same (python -m lqvoren, __main__.py)."""
    return {"app": "lqvoren", "home": str(paths.LAUNCHER_DIR), "data": str(paths.DATA_DIR)}


@R.add("PUT", "/api/settings")
def _settings_put(app, m, q, b):
    try:
        return settings.save(b or {})
    except ValueError as e:
        raise UserError(str(e)) from None


@R.add("GET", "/api/status")
def _status(app, m, q, b):
    return app.runner.snapshot()


@R.add("GET", "/api/logs")
def _logs(app, m, q, b):
    after = int(q1(q, "after", "0") or 0)
    return {"lines": app.runner.log.since(after, limit=int(q1(q, "limit", "3000"))), "first": app.runner.log.first_seq}


@R.add("POST", "/api/logs/clear")
def _logs_clear(app, m, q, b):
    app.runner.log.clear()
    return {"ok": True}


@R.add("GET", "/api/gpu")
def _gpu(app, m, q, b):
    from . import gpu
    return gpu.query()


@R.add("GET", "/api/diagnostics")
def _diagnostics(app, m, q, b):
    from . import diagnostics
    return {"text": diagnostics.build(app)}


@R.add("GET", "/api/backends")
def _backends(app, m, q, b):
    return app.backends()


@R.add("POST", "/api/backends/models")
def _backend_models(app, m, q, b):
    return {"models": app.service_models(profiles.normalize(b.get("profile") or {}))}


@R.add("DELETE", r"/api/versions/(?P<vid>[A-Za-z0-9._\-]+)")
def _version_remove(app, m, q, b):
    return app.version_remove(m["vid"])


@R.add("GET", "/api/engines")
def _engines(app, m, q, b):
    return app.engines()


@R.add("GET", r"/api/engines/(?P<pid>[A-Za-z0-9_\-]+)/models")
def _engine_models(app, m, q, b):
    return app.engine_models(m["pid"])


@R.add("GET", r"/api/engines/(?P<pid>[A-Za-z0-9_\-]+)/releases")
def _engine_releases(app, m, q, b):
    return app.engine_releases(m["pid"], refresh=q1(q, "refresh") == "1")


@R.add("POST", r"/api/engines/(?P<pid>[A-Za-z0-9_\-]+)/install")
def _engine_install(app, m, q, b):
    return app.engine_install(m["pid"], b or {})


@R.add("DELETE", r"/api/engines/(?P<pid>[A-Za-z0-9_\-]+)/(?P<folder>[A-Za-z0-9._\-]+)")
def _engine_remove(app, m, q, b):
    return app.engine_remove(m["pid"], m["folder"])


@R.add("GET", "/api/devices")
def _devices(app, m, q, b):
    return app.devices_list()


@R.add("POST", "/api/devices")
def _device_new(app, m, q, b):
    return app.device_create(b or {})


@R.add("PUT", "/api/devices/(?P<did>d-[0-9a-f]+)")
def _device_edit(app, m, q, b):
    return app.device_update(m["did"], b or {})


@R.add("DELETE", "/api/devices/(?P<did>d-[0-9a-f]+)")
def _device_del(app, m, q, b):
    return app.device_revoke(m["did"])


@R.add("POST", "/api/pairing/open")
def _pair_open(app, m, q, b):
    r = app.devices.open_pairing()
    return dict(r, endpoints=app.endpoints(), instance=app.instance())


@R.add("POST", "/api/pairing/close")
def _pair_close(app, m, q, b):
    app.devices.close_pairing()
    return {"ok": True}


@R.add("POST", "/api/pairing/(?P<rid>r-[0-9a-f]+)/decide")
def _pair_decide(app, m, q, b):
    return app.pairing_decide(m["rid"], b or {})


@R.add("GET", "/api/remote")
def _remote(app, m, q, b):
    return app.remote_status()


@R.add("POST", "/api/remote/open")
def _remote_open(app, m, q, b):
    return app.remote_open()


@R.add("POST", "/api/remote/close")
def _remote_close(app, m, q, b):
    return app.remote_close()


@R.add("POST", "/api/remote/app")
def _remote_app(app, m, q, b):
    return app.remote_app()


@R.add("GET", "/api/gateway")
def _gateway(app, m, q, b):
    return app.gateway_info()


@R.add("GET", "/api/sysinfo")
def _sysinfo(app, m, q, b):
    return app.sysinfo()


@R.add("GET", "/api/setup/models-dir")
def _models_dir_check(app, m, q, b):
    return app.models_dir_check(q1(q, "path", ""))


@R.add("POST", "/api/setup/models-dir")
def _models_dir_confirm(app, m, q, b):
    return app.models_dir_confirm(str((b or {}).get("path", "")))


@R.add("POST", "/api/models-dirs")
def _models_dirs_change(app, m, q, b):
    return app.models_dirs_change(str((b or {}).get("action", "")), str((b or {}).get("path", "")))


@R.add("GET", "/api/ports/check")
def _port_check(app, m, q, b):
    from . import netutil
    port = int(q1(q, "port", "0"))
    own = app.runner.running() and app.runner.info.get("port") == port
    free = True if own else netutil.port_free(port, q1(q, "host", "127.0.0.1"))
    out = {"port": port, "free": free, "own": own}
    if not free:
        pid = netutil.listener_pid(port)
        out.update(pid=pid, name=netutil.process_name(pid) if pid else None)
        out["suggest"] = netutil.find_free_port(port + 1)
    return out


# ---------------------------------------------------------------- profiles
@R.add("GET", "/api/profiles")
def _profiles(app, m, q, b):
    return {"profiles": profiles.list_all(), "active": (app.active_profile() or {}).get("id")}


@R.add("POST", "/api/profiles")
def _profile_create(app, m, q, b):
    b = b or {}
    try:
        p = profiles.create(b.get("profile") or {}, name=b.get("name"))
        app.plugins.emit("profile.changed", {"id": p.get("id"), "change": "created"})
    except ValueError as e:
        raise UserError(str(e)) from None
    return p


@R.add("GET", "/api/profiles/(?P<pid>[\\w-]+)")
def _profile_get(app, m, q, b):
    p = profiles.get(m["pid"])
    if not p:
        raise UserError("Profile not found", status=404)
    return p


@R.add("PUT", "/api/profiles/(?P<pid>[\\w-]+)")
def _profile_put(app, m, q, b):
    if not profiles.get(m["pid"]):
        raise UserError("Profile not found", status=404)
    try:
        saved = profiles.save(dict(b or {}, id=m["pid"]))
        app.profile_changed(m["pid"])
        app.plugins.emit("profile.changed", {"id": m["pid"], "change": "saved"})
        return saved
    except ValueError as e:
        raise UserError(str(e)) from None


@R.add("DELETE", "/api/profiles/(?P<pid>[\\w-]+)")
def _profile_del(app, m, q, b):
    if len(profiles.list_all()) <= 1:
        raise UserError("Keep at least one profile")
    if app.runner.running() and app.runner.info.get("profile_id") == m["pid"]:
        raise UserError("This profile is running; stop it first")
    try:
        profiles.delete(m["pid"])
    except ValueError as e:
        raise UserError(str(e)) from None
    app.plugins.emit("profile.changed", {"id": m["pid"], "change": "deleted"})
    s = settings.load()
    if s.get("active_profile") == m["pid"]:
        rest = profiles.list_all()
        settings.save({"active_profile": rest[0]["id"] if rest else None})
    return {"ok": True}


@R.add("POST", "/api/profiles/(?P<pid>[\\w-]+)/duplicate")
def _profile_dup(app, m, q, b):
    try:
        return profiles.duplicate(m["pid"])
    except KeyError:
        raise UserError("Profile not found", status=404) from None


@R.add("POST", "/api/profiles/(?P<pid>[\\w-]+)/activate")
def _profile_activate(app, m, q, b):
    res = app.set_active(m["pid"])
    app.plugins.emit("profile.changed", {"id": m["pid"], "change": "activated"})
    return res


@R.add("GET", "/api/profiles-export")
def _profile_export(app, m, q, b):
    ids = q1(q, "ids")
    return profiles.export(ids.split(",") if ids else None)


@R.add("POST", "/api/profiles-import")
def _profile_import(app, m, q, b):
    try:
        return profiles.import_profile(b)
    except ValueError as e:
        raise UserError(str(e)) from None


# ---------------------------------------------------------------- config, run
@R.add("POST", "/api/preview")
def _preview(app, m, q, b):
    return app.preview(b or {})


@R.add("POST", "/api/estimate")
def _estimate(app, m, q, b):
    return app.estimate(b or {})


@R.add("POST", "/api/start")
def _start(app, m, q, b):
    return app.start(b or {})


@R.add("POST", "/api/stop")
def _stop(app, m, q, b):
    return app.stop()


@R.add("POST", "/api/restart")
def _restart(app, m, q, b):
    return app.restart(b or {})


@R.add("POST", "/api/external/stop")
def _stop_external(app, m, q, b):
    try:
        return {"ok": True, "message": app.runner.stop_external()}
    except RuntimeError as e:
        raise UserError(str(e)) from None


# ---------------------------------------------------------------- API card, key
@R.add("GET", "/api/api-info")
def _api_info(app, m, q, b):
    return app.api_info()


@R.add("POST", "/api/key/reveal")
def _key_reveal(app, m, q, b):
    return app.reveal_key()


@R.add("POST", "/api/key/regenerate")
def _key_regen(app, m, q, b):
    return app.regenerate_key()


@R.add("POST", "/api/basalt/load")
def _basalt_load(app, m, q, b):
    return app.basalt_load(str((b or {}).get("model", "")))


@R.add("GET", "/api/firewall")
def _firewall(app, m, q, b):
    return app.firewall_hint(int(q1(q, "port", str(paths.DEFAULT_BASALT_PORT))))


# ---------------------------------------------------------------- environment, tools, jobs
@R.add("GET", "/api/env")
def _env(app, m, q, b):
    return app.env(q1(q, "version"), q1(q, "backend"))


@R.add("GET", "/api/preflight")
def _preflight(app, m, q, b):
    return app.preflight(app.resolve_profile({"profile_id": q1(q, "profile_id")} if q1(q, "profile_id") else {}))


@R.add("POST", "/api/env/fix")
def _env_fix(app, m, q, b):
    b = b or {}
    try:
        return app.env_fix(b.get("fix", ""), b.get("version"), b.get("backend"))
    except RuntimeError as e:
        raise UserError(str(e)) from None


@R.add("POST", "/api/probe")
def _probe(app, m, q, b):
    try:
        return app.probe(b or {})
    except RuntimeError as e:
        raise UserError(str(e)) from None


@R.add("POST", "/api/probe/apply")
def _probe_apply(app, m, q, b):
    return app.apply_probe(b or {})


@R.add("POST", "/api/bench")
def _bench(app, m, q, b):
    try:
        return app.bench(b or {})
    except RuntimeError as e:
        raise UserError(str(e)) from None


@R.add("GET", "/api/runs")
def _runs(app, m, q, b):
    from . import tuning
    return {"runs": tuning.list_runs(q1(q, "kind"))}


@R.add("POST", "/api/models/verify")
def _verify(app, m, q, b):
    return app.verify_model(b or {})


@R.add("GET", "/api/jobs")
def _jobs(app, m, q, b):
    return {"jobs": app.jobs.list()}


@R.add("GET", "/api/jobs/(?P<jid>[\\w-]+)")
def _job(app, m, q, b):
    j = app.jobs.get(m["jid"])
    if not j:
        raise UserError("Task not found", status=404)
    return j.to_dict(with_log=q1(q, "log") != "0")


@R.add("POST", "/api/jobs/(?P<jid>[\\w-]+)/cancel")
def _job_cancel(app, m, q, b):
    j = app.jobs.get(m["jid"])
    if not j:
        raise UserError("Task not found", status=404)
    j.cancel()
    return {"ok": True}


@R.add("GET", "/api/hub")
def _hub(app, m, q, b):
    return app.hub_catalog()


@R.add("GET", "/api/hub/search")
def _hub_search(app, m, q, b):
    return app.hub_search(q1(q, "q", ""), q1(q, "sort", "downloads"), q1(q, "format") or None)


@R.add("GET", "/api/hub/recommended")
def _hub_recommended(app, m, q, b):
    return app.hub_recommended(q1(q, "format") or None)


@R.add("GET", "/api/hub/files")
def _hub_files(app, m, q, b):
    return app.hub_files(q1(q, "repo", ""), refresh=q1(q, "refresh") == "1")


@R.add("POST", "/api/hub/download")
def _hub_download(app, m, q, b):
    return app.hub_download(b or {})


@R.add("POST", "/api/hub/discard")
def _hub_discard(app, m, q, b):
    return app.hub_discard(b or {})


@R.add("POST", "/api/hub/token")
def _hub_token(app, m, q, b):
    return app.hub_token(b or {})


@R.add("GET", "/api/upgrade")
def _upgrade(app, m, q, b):
    return app.upgrade_releases(refresh=q1(q, "refresh") == "1")


@R.add("POST", "/api/upgrade/install")
def _upgrade_install(app, m, q, b):
    return app.upgrade_install(b or {})


@R.add("POST", "/api/upgrade/report")
def _upgrade_report(app, m, q, b):
    return app.upgrade_report(b or {})


@R.add("POST", "/api/versions/use")
def _use_version(app, m, q, b):
    return app.use_version(b or {})


@R.add("GET", "/api/self-update")
def _self_update(app, m, q, b):
    return app.self_update_status(refresh=q1(q, "refresh") == "1")


@R.add("POST", "/api/self-update/apply")
def _self_update_apply(app, m, q, b):
    return app.self_update_apply()


@R.add("POST", "/api/lqvoren/restart")
def _restart_lqvoren(app, m, q, b):
    return app.restart_lqvoren()


@R.add("GET", "/api/lqvoren/instance")
def _instance(app, m, q, b):
    return {"started": app.started, "pid": os.getpid()}


@R.add("POST", "/api/self-update/restart")
def _self_update_restart(app, m, q, b):
    return app.self_update_restart()


@R.add("GET", "/api/live")
def _live(app, m, q, b):
    return app.live()


@R.add("POST", "/api/basalt/unload")
def _basalt_unload(app, m, q, b):
    return app.model_action("unload", (b or {}).get("model") or None)


@R.add("GET", "/api/requests")
def _requests(app, m, q, b):
    return app.requests_list()


@R.add("POST", "/api/requests/clear")
def _requests_clear(app, m, q, b):
    return app.requests_clear()


@R.add("GET", r"/api/requests/(?P<rid>[\w-]+)")
def _request(app, m, q, b):
    return app.request_detail(m["rid"])


@R.add("POST", r"/api/requests/(?P<rid>[\w-]+)/answer-now")
def _answer_now(app, m, q, b):
    return app.answer_now(m["rid"])


@R.add("POST", "/api/pricing")
def _pricing(app, m, q, b):
    return app.set_pricing(b or {})


@R.add("POST", "/api/totals-reset")
def _totals_reset(app, m, q, b):
    return app.totals_reset()


@R.add("POST", "/api/vram")
def _vram(app, m, q, b):
    return app.vram_lend(b or {})


@R.add("GET", "/api/stats")
def _stats(app, m, q, b):
    return app.stats_summary({k: v[0] for k, v in q.items()})


@R.add("GET", "/api/stats/heatmap")
def _stats_heat(app, m, q, b):
    return app.stats_heatmap({k: v[0] for k, v in q.items()})


@R.add("GET", "/api/stats/recent")
def _stats_recent(app, m, q, b):
    apis = [a for a in (q1(q, "apis", "") or "").split(",") if a] or None
    return {"rows": app.stats.recent(int(q1(q, "limit", "50")), apis)}


@R.add("POST", "/api/stats/clear")
def _stats_clear(app, m, q, b):
    return {"deleted": app.stats.clear()}


@R.add("GET", "/api/plugins")
def _plugins(app, m, q, b):
    return app.plugins_list()


@R.add("DELETE", "/api/plugins/(?P<pid>[a-z0-9_-]+)")
def _plugin_delete(app, m, q, b):
    return app.plugin_delete(m["pid"])


@R.add("POST", "/api/plugins/rescan")
def _plugins_rescan(app, m, q, b):
    return app.plugins_rescan()


@R.add("POST", "/api/plugins/(?P<pid>[a-z0-9_-]+)/enable")
def _plugin_enable(app, m, q, b):
    return app.plugin_enable(m["pid"], b or {})


@R.add("GET", "/api/plugins/(?P<pid>[a-z0-9_-]+)/plan")
def _plugin_plan(app, m, q, b):
    return app.plugin_plan(m["pid"])


@R.add("POST", "/api/plugins/(?P<pid>[a-z0-9_-]+)/apply")
def _plugin_apply(app, m, q, b):
    return app.plugin_apply(m["pid"], b or {})


@R.add("POST", "/api/plugins/(?P<pid>[a-z0-9_-]+)/remove")
def _plugin_remove(app, m, q, b):
    return app.plugin_remove(m["pid"])


@R.add("POST", "/api/open")
def _open(app, m, q, b):
    return app.open_path((b or {}).get("what", ""))


# ================================================================ handler
def make_handler(app: App, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "lqvoren/0.1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):            # quiet console
            pass

        # ---- helpers
        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, data):
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").lower() in allowed_hosts

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise UserError("Request body too large", status=413)
            if not n:
                return None
            raw = self.rfile.read(n)
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError:
                raise UserError("Request body is not JSON") from None

        # ---- dispatch
        def do_GET(self):
            self._dispatch("GET")

        def do_HEAD(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def _dispatch(self, method: str):
            if not self._host_ok():
                return self._json(403, {"error": "forbidden host"})
            u = urlparse(self.path)
            path, query = u.path, parse_qs(u.query)
            if path.startswith("/api/"):
                if method != "GET" and self.headers.get("X-Launcher") != "1":
                    return self._json(403, {"error": "missing X-Launcher header"})
                if path == "/api/status/stream":
                    return self._sse_status()
                if path == "/api/live/stream":
                    return self._sse_live()
                if path == "/api/stats/export.csv":
                    data = app.stats.export_csv().encode("utf-8")
                    return self._send(200, data, "text/csv; charset=utf-8",
                                      {"Content-Disposition": 'attachment; filename="lqvoren-usage.csv"'})
                if path == "/api/logs/stream":
                    return self._sse_logs(int(q1(query, "after", "0") or 0))
                mt = re.match(r"^/api/jobs/([\w-]+)/stream$", path)
                if mt:
                    return self._sse_job(mt.group(1), int(q1(query, "after", "0") or 0))
                fn, m = R.find(method, path)
                if not fn:
                    return self._json(404, {"error": "not found"})
                status = 200
                try:
                    body = self._body() if method in ("POST", "PUT") else None
                    reply = fn(app, m, query, body)
                except UserError as e:
                    status, reply = e.status, {"error": str(e), "details": e.details}
                except UnreadableFile as e:            # a data file held by another program for a moment
                    status, reply = 503, {"error": f"{e}. Nothing was changed; try again in a moment."}
                except ValueError as e:                # a malformed number in the query or the body
                    status, reply = 400, {"error": f"Invalid request: {e}"}
                except Exception as e:                 # noqa: BLE001
                    traceback.print_exc()
                    status, reply = 500, {"error": f"lqvoren internal error: {e}"}
                # sent outside the try: a browser that went away is not an error of the handler (Server.handle_error)
                self._json(status, reply)
                return
            mt = re.match(r"^/plugins/([a-z0-9_-]+)/card\.js$", path) if method == "GET" else None
            if mt:
                f = app.plugins.card_file(mt.group(1))
                if f:
                    return self._send(200, f.read_bytes(), MIME[".js"])
                return self._json(404, {"error": "not found"})
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            self._static(path)

        def _static(self, path: str):
            rel = path.lstrip("/") or "index.html"
            root = paths.WEB_DIR
            if rel.startswith("brand/"):                    # the mark and wordmark, one copy, in assets/brand
                root, rel = paths.BRAND_DIR, rel[len("brand/"):]
            f = (root / rel).resolve()
            if root.resolve() not in f.parents or not f.is_file():
                f = paths.WEB_DIR / "index.html" if "." not in Path(rel).name else None
                if not f:
                    return self._json(404, {"error": "not found"})
            ctype = MIME.get(f.suffix.lower()) or mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            data = f.read_bytes()
            extra = {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                                "connect-src 'self'; frame-ancestors 'none'"} if f.suffix == ".html" else None
            self._send(200, data, ctype, extra)

        # ---- server-sent events
        def _sse_start(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.close_connection = True

        def _sse_send(self, event: str, data) -> bool:
            try:
                self.wfile.write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
                return True
            except (OSError, ValueError):
                return False

        def _sse_status(self):
            self._sse_start()
            snap = app.runner.snapshot()
            if not self._sse_send("status", snap):
                return
            v = snap["v"]
            last = time.monotonic()
            while True:
                snap = app.runner.wait_change(v, timeout=10)
                if snap["v"] != v or time.monotonic() - last > 9:
                    v = snap["v"]
                    last = time.monotonic()
                    if not self._sse_send("status", snap):
                        return

        def _sse_live(self):
            self._sse_start()
            snap = app.link.snapshot()
            if not self._sse_send("live", snap):
                return
            v, last = snap["v"], time.monotonic()
            while True:
                snap = app.link.wait(v, timeout=10)
                if snap["v"] != v or time.monotonic() - last > 9:
                    v, last = snap["v"], time.monotonic()
                    if not self._sse_send("live", snap):
                        return

        def _sse_logs(self, after: int):
            self._sse_start()
            log = app.runner.log
            if not self._sse_send("hello", {"first": log.first_seq, "seq": log.seq}):
                return
            while True:
                items = log.wait(after, timeout=10)
                if items:
                    after = items[-1]["seq"]
                    if not self._sse_send("lines", items[-2000:]):
                        return
                elif not self._sse_send("ping", {"seq": log.seq}):
                    return

        def _sse_job(self, jid: str, after: int):
            j = app.jobs.get(jid)
            if not j:
                return self._json(404, {"error": "not found"})
            self._sse_start()
            while True:
                items = j.log.wait(after, timeout=0.5)
                if items:
                    after = items[-1]["seq"]
                if not self._sse_send("job", dict(j.to_dict(), lines=items)):
                    return
                if j.state != "running" and not j.log.since(after):
                    self._sse_send("end", j.to_dict())
                    return

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    _dropped = 0
    _dropped_said = 0.0

    def handle_error(self, request, client_address):
        # The browser closed a page, reloaded, or dropped a connection: not an error of the launcher, so no traceback,
        # but still one short line (at most every 30 s, with a count) so it is not hidden
        err = sys.exc_info()[1]
        if isinstance(err, (ConnectionError, TimeoutError)):
            self._dropped += 1
            now = time.monotonic()
            if now - self._dropped_said > 30:
                self._dropped_said = now
                print(f"[lqvoren] The browser dropped the connection, usually a closed or refreshed page "
                      f"(count: {self._dropped}): {type(err).__name__}", flush=True)
            return
        super().handle_error(request, client_address)


def serve(app: App, port: int) -> Server:
    httpd = Server(("127.0.0.1", port), make_handler(app, port))
    threading.Thread(target=httpd.serve_forever, daemon=True, name="http").start()
    return httpd
