"""The launcher's service layer: every operation the HTTP API offers, independent of HTTP."""
from __future__ import annotations

import atexit
import random
import threading
import urllib.parse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import basalt_link, dircheck, plugins
from . import __version__
from . import gguf
from . import devices as devices_mod
from . import engines as engines_mod
from . import gateway as gateway_mod
from . import stats as stats_mod
from . import (archs, calibration, capabilities, configgen, cputopo, downloader, envcheck, estimate, gpu, gpuset, hub,
               modelfile, netutil, paths, profiles, selfupdate, settings, sysmem, tuning, upgrade, versions)
from . import params as P
from .jobs import Jobs
from .jsonstore import read_json, write_json
from .runner import Runner, http_json
from .access import AccessMixin
from .errors import UserError  # noqa: F401 - re-exported: the HTTP layer imports it from here

RESUME_FILE = paths.DATA_DIR / "resume-engine.json"     # the engine to start again after a restart of lqvoren
REPAIR_STEPS = {"python-install": "Installing Python", "venv-rebuild": "Creating the Python environment (.venv)",
                "deps-install": "Installing the engine's packages"}


def _port_holder(port: int) -> str | None:
    """The program listening on a port, as "name (PID n)", when the system says."""
    pid = netutil.listener_pid(port)
    who = netutil.process_name(pid) if pid else None
    return f"{who} (PID {pid})" if who else None


def _port_taken(port: int) -> UserError:
    """A start refused because the port is taken, in whole sentences (each is one entry of the translation)."""
    holder = _port_holder(port)
    text = (f"Port {port} is already in use by {holder}. Use another port, or turn on \"Find a free port automatically\" "
            "in Settings." if holder else
            f"Port {port} is already in use. Use another port, or turn on \"Find a free port automatically\" in Settings.")
    return UserError(text, [{"field": "server.port", "message": "Port already in use"}], status=409)


def _port_moved(port: int, new: int) -> str:
    holder = _port_holder(port)
    return f"Port {port} is in use by {holder}; using {new} this time" if holder else f"Port {port} is in use; using {new} this time"


def model_infos_for(prof: dict, version: dict | None = None) -> dict:
    """{lowercase path: model info} for the scanned folders plus any file a profile names outside them. The profile's
    own models carry what `version` (the chosen one when None) says about them."""
    mm = {m["path"].lower(): m for m in modelfile.scan(settings.load()["models_dirs"])["models"]}
    for m in prof.get("models") or []:
        k = m.get("path", "").replace("\\", "/").lower()
        if k and k not in mm and Path(m["path"]).is_file():
            info = modelfile.inspect(m["path"])
            mm[info["path"].lower()] = info
            mm[k] = info
    used = [mm.get(str(m.get("path", "")).replace("\\", "/").lower()) for m in prof.get("models") or []]
    capabilities.attach([m for m in used if m], version or versions.current())
    return mm


class App(AccessMixin):
    def __init__(self):
        paths.ensure_dirs()
        self.runner = Runner()
        self.runner.find_leftover()                      # an engine an earlier lqvoren left running (crash, killed)
        self.jobs = Jobs()
        self.started = time.time()
        self.stats = stats_mod.Stats()
        self.link = basalt_link.Link(on_log=self._external_log, on_monitor=self.stats.ingest)
        self.plugins = plugins.Plugins(log=lambda text, level="info": self.runner.log.add(text, src="launcher", level=level))
        self.gateway = gateway_mod.Gateway(log=lambda text, level="info": self.runner.log.add(text, src="launcher", level=level),
                                           authorize=self._gw_authorize, resolve_model=self._gw_resolve)
        self.stats.client_of = self.gateway.client_of
        self.devices = devices_mod.Devices()
        self.gateway.kernel_api = self._gw_api
        self.gateway.remote_manage = lambda: bool(settings.load().get("remote_manage"))
        self._remote_checked = 0.0
        self._direct_upstream = False                    # the gateway forwards to an engine that holds its public port itself
        self._launched: tuple | None = None              # (profile id, launch key, backend) of what was last started
        self._engine_port_cache: int | None = None
        self._engine_cache: dict[str, tuple[float, dict]] = {}
        self._restart_fn = None
        self._stops = 0                                  # Stop presses so far (a start still on its way honours a new one)
        self._seed()
        atexit.register(self.shutdown)
        prof = self.active_profile()
        self.runner.watch_port = (prof or {}).get("server", {}).get("port")
        self.runner.start_watch()
        threading.Thread(target=self._link_watch, daemon=True, name="link-watch").start()

    def shutdown(self):
        try:
            self._final_sync()
            self.runner.stop(timeout=8)
        except Exception:                               # noqa: BLE001
            pass
        if self.gateway.running("remote"):              # withdraw the forward: it must not outlive lqvoren
            try:
                self.remote_close()
            except Exception:                           # noqa: BLE001
                pass
        self.gateway.close()
        self.devices.flush()

    def _engine_port(self, fresh: bool = False) -> int:
        """The engine's private loopback port: random, kept while it stays free so the preview shows what will run."""
        if self.runner.running() and self.runner.info.get("engine_port") and self.runner.info.get("gateway"):
            return self.runner.info["engine_port"]
        p = self._engine_port_cache
        if fresh or not p or not netutil.port_free(p, "127.0.0.1"):
            p = netutil.find_free_port(random.randint(20000, 40000), "127.0.0.1", avoid=()) or 0
            self._engine_port_cache = p
        return p

    def _use_gateway(self) -> bool:
        return not settings.load().get("direct_mode")

    # ------------------------------------------------------------------ the link to Basalt
    def _external_log(self, text: str, level: str | None):
        self.runner.log.add(text, src="server", level=level)

    def _link_target(self):
        """(port, key, external) of the Basalt to follow, or None."""
        r = self.runner
        if r.virtual or (r.running() and r.info.get("foreign")):
            return None                                    # a service somewhere else: there is no Basalt monitor to follow
        if r.running() and r.state in ("starting", "loading", "running", "busy", "unloaded"):
            gw = r.info.get("gateway")
            return r.info.get("engine_port") or r.info.get("port"), (netutil.read_key() if r.info.get("lan") and not gw else None), False
        if r.state == "external" and r.external:
            return r.external["port"], netutil.read_key(), True
        return None

    def _announce_state(self, last: str) -> str:
        """Tell the plugins when the engine's state changed (server.starting / ready / stopped / error)."""
        st = self.runner.state
        if st == last:
            return last
        name = {"starting": "server.starting", "running": "server.ready", "stopped": "server.stopped", "error": "server.error"}.get(st)
        if st == "running" and last in ("busy", "unloaded"):
            name = None                                # only the first time it becomes ready, not after each request
        if name and not (st == "stopped" and last in ("stopped", "error")):
            info = self.runner.info or {}
            data = {"state": st, "previous": last, "port": info.get("port"), "profile": info.get("profile_name")}
            if st == "error":
                data["message"] = (self.runner.error or {}).get("message")
            self.plugins.emit(name, data)
        return st

    def _link_watch(self):
        """Attach the link to whatever Basalt runs; sample power on each new frame; reconcile the token totals on
        connect and every ten minutes."""
        seen_v, last_recon, recon_pending = -1, 0.0, True
        last_state = self.runner.state
        while True:
            try:
                last_state = self._announce_state(last_state)
                self._remote_guard()
                if (self.gateway.running() or self._direct_upstream) and not self.runner.running() and self.runner.state in ("stopped", "error"):
                    self._close_engine_door()               # the engine is gone: the local door closes with it
                tgt = self._link_target()
                if tgt and tgt[0]:
                    before = self.link.target
                    self.link.attach(*tgt)
                    if self.link.target is not before:
                        recon_pending = True
                    info = self.runner.info if not tgt[2] else {}
                    self.stats.set_context(info.get("version_label") or ("External instance" if tgt[2] else None),
                                           info.get("profile_name") or ("External instance" if tgt[2] else None))
                elif self.link.target:
                    self.link.detach()
                snap = self.link.snapshot()
                if snap["v"] != seen_v and snap["state"]:
                    seen_v = snap["v"]
                    self.stats.sample_power(snap["state"])
                    self.plugins.auto_tick(self.server_info())
                    if recon_pending or time.time() - last_recon > 600:
                        recon_pending = False
                        last_recon = time.time()
                        got = self.stats.reconcile(snap["state"])
                        if got:
                            self.runner.log.add(f"Stats reconciliation: the engine handled {got['requests']} requests lqvoren "
                                                "didn't record; they were logged as 'Uncategorized'",
                                                src="launcher", level="info")
            except Exception as e:                      # noqa: BLE001 - keep watching
                self.runner.log.add(f"Live connection error: {e}", src="launcher", level="warn")
            time.sleep(0.5)

    def _final_sync(self):
        """Before a stop: read the monitor once more and reconcile, so nothing finished is lost."""
        if not self.link.target:
            return
        try:
            d = self.link.get("/api/monitor", timeout=3)
            self.stats.ingest(d.get("requests") if isinstance(d, dict) else d)
            self.stats.reconcile(self.link.get("/metrics", timeout=3))
        except Exception:                               # noqa: BLE001
            pass

    def live(self) -> dict:
        return self.link.snapshot()

    def _link_call(self, fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except basalt_link.LinkError as e:
            raise UserError(str(e), status=e.status if 400 <= e.status < 600 else 502) from None

    def model_action(self, action: str, model: str | None) -> dict:
        if action not in ("load", "unload"):
            raise UserError("Unknown operation")
        r = self._link_call(self.link.post, f"/v1/{action}", {"model": model} if model else {}, timeout=600 if action == "load" else 60)
        return {"ok": True, "status": r.get("status")}

    def requests_list(self) -> dict:
        d = self._link_call(self.link.get, "/api/monitor")
        return d if isinstance(d, dict) else {"requests": d}

    def request_detail(self, rid: str) -> dict:
        d = self._link_call(self.link.get, "/api/monitor?id=" + urllib.parse.quote(rid))
        if not isinstance(d, dict) or not d:
            raise UserError("The inference engine no longer has this request in memory (it keeps only the most "
                            "recent 100)", status=404)
        d["live_id"] = basalt_link.response_id(d)
        return d

    def requests_clear(self) -> dict:
        return self._link_call(self.link.post, "/api/monitor/clear", {})

    def answer_now(self, rid: str) -> dict:
        d = self.request_detail(rid)
        live_id = d.get("live_id")
        if not live_id:
            raise UserError("The inference engine has not assigned this request an ID yet (it appears only after "
                            "the reply starts); try again later", status=409)
        try:
            return self.link.post("/v1/answer_now", {"request_id": live_id})
        except basalt_link.LinkError as e:
            if e.status == 409:
                raise UserError("This request is already answering or has ended", status=409) from None
            raise UserError(str(e), status=e.status) from None

    def set_pricing(self, body: dict) -> dict:
        p = body.get("prices") or {}
        clean = {}
        for k in ("input", "output", "cache_write", "cache_hit"):
            v = p.get(k)
            if v in (None, ""):
                clean[k] = None if k.startswith("cache") else 0.0
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise UserError(f"Price {k} must be a number") from None
            if v < 0 or v != v:
                raise UserError(f"Price {k} can't be negative")
            clean[k] = v
        clean["currency"] = str(p.get("currency") or "$")[:3]
        changes = {"prices": clean}
        if "kwh_price" in body:
            try:
                kp = float(body["kwh_price"])
            except (TypeError, ValueError):
                raise UserError("Electricity price should be a number") from None
            if kp < 0:
                raise UserError("Electricity price cannot be negative")
            changes["kwh_price"] = kp
        if body.get("power_currency"):
            changes["power_currency"] = str(body["power_currency"])[:3]
        s = settings.save(changes)
        pushed = None
        if self.link.target:                               # Basalt shows the same figure on its own counters
            try:
                pushed = self.link.post("/api/pricing", {"cost_input_per_million": clean["input"],
                                                         "cost_output_per_million": clean["output"],
                                                         "cost_cache_write_per_million": clean["cache_write"],
                                                         "cost_cache_hit_per_million": clean["cache_hit"]})
            except basalt_link.LinkError as e:
                pushed = {"error": str(e)}
        return {"settings": s, "basalt": pushed}

    def totals_reset(self) -> dict:
        self._final_sync()
        r = self._link_call(self.link.post, "/api/totals-reset", {})
        return {"ok": True, "basalt": r}

    def vram_lend(self, body: dict) -> dict:
        r = body.get("reserve_mib")
        if r is not None and (not isinstance(r, int) or isinstance(r, bool) or r < 0):
            raise UserError("reserve_mib must be a non-negative integer, or null to mean the startup value")
        return self._link_call(self.link.post, "/v1/vram", {"reserve_mib": r})

    def stats_summary(self, q: dict) -> dict:
        s = settings.load()
        apis = [a for a in (q.get("apis") or "").split(",") if a] or None
        res = self.stats.summary(q.get("range") or "30d", apis, q.get("cache", "1") != "0", q.get("day") or None,
                                 q.get("group") or "api", s["prices"], s["kwh_price"])
        res["power_currency"] = s["power_currency"]
        res["kwh_price"] = s["kwh_price"]
        res["apis_seen"] = self.stats.apis_seen()
        return res

    def stats_heatmap(self, q: dict) -> dict:
        apis = [a for a in (q.get("apis") or "").split(",") if a] or None
        return self.stats.heatmap(apis, q.get("cache", "1") != "0")

    def _seed(self):
        had = profiles.take_versions(settings.load().get("active_profile"))
        if had and not settings.load()["basalt_version"]:      # what the active profile started stays what starts
            found = versions.get(had)
            settings.save({"basalt_version": found["id"] if found else had})
        s = settings.load()
        v = versions.current()
        infos = self.models()["models"]
        made = profiles.seed_defaults(infos, v["id"] if v else None)
        profiles.ensure_builtin()
        profiles.assign_baselines(infos)
        if made and not s.get("active_profile"):
            settings.save({"active_profile": made[0]["id"]})

    # ------------------------------------------------------------------ data
    def overview(self) -> dict:
        s = settings.load()
        return {"settings": s, "versions": versions.scan(), "active_profile": s.get("active_profile"),
                "status": self.runner.snapshot(), "launcher": {"python": sys.version.split()[0], "version": __version__,
                                                               "home": str(paths.HOME),
                                                               "data": str(paths.DATA_DIR),
                                                               "development": paths.DEVELOPMENT}}

    def models(self, refresh: bool = False) -> dict:
        res = modelfile.scan(settings.load()["models_dirs"], refresh=refresh)
        v = versions.current()
        res["gpu_modes"] = versions.gpu_modes(v)        # how this version can use several cards
        capabilities.attach(res["models"], v)
        # engine flags the chosen version lacks: their controls are not offered
        flags = versions.engine_flags(v) if v and v.get("has_engine") else None
        res["missing_params"] = [d["key"] for d in P.schema()["params"]
                                 if d["where"] == "engine" and flags is not None and f"--{d['key']}" not in flags]
        for m in res["models"]:
            a = archs.of(m)
            m["options"] = {"kv": a["kv"], "kv_default": a["kv_default"], "ctx_min": a["ctx_min"],
                            "ctx_max": a["ctx_max"],
                            "parallel_max": 1 if m["caps"].get("many_slots") is False else a["parallel_max"],
                            "vision": a["vision"] if m.get("has_vision") else ["off"], "efforts": a["efforts"],
                            "kv_pool": a["kv_pool"], "spec_default": a["spec_default"],
                            "parallel_needs_kv": a.get("parallel_needs_kv"),
                            "kv_source": m["caps"].get("kv_source") or "builtin",
                            "max_gpus": m["caps"].get("max_gpus")}
            m["calibration"] = calibration.get(m)
        return res

    def model_map(self) -> dict:
        out = {}
        for m in self.models()["models"]:
            out[m["path"].lower()] = m
        return out

    def _infos_for(self, prof: dict) -> dict:
        return model_infos_for(prof)

    @staticmethod
    def _card_choice(prof: dict | None) -> tuple[list[int] | None, str | None]:
        """The cards (main first) and the multi-card mode a profile's main model runs with; (None, None) without one."""
        if not prof or (prof.get("backend") or "basalt") != "basalt":
            return None, None
        models = prof.get("models") or [{}]
        entry = {**(prof.get("params") or {}), **((models[0] if models else {}).get("params") or {})}
        chosen = gpuset.used(entry, gpu.indices())
        return chosen, entry.get("gpu-mode") if len(chosen) > 1 else None

    # ------------------------------------------------------------------ first run: where the models live
    def models_dir_check(self, text: str) -> dict:
        """What a typed models folder would mean: its normalized form, free space on its disk, and the packs in it."""
        ok, norm, msg = dircheck.check_dir(text, home=str(Path.home()), env=dict(os.environ))
        out = {"ok": ok, "path": norm, "message": msg, "exists": False, "free": None, "packs": 0}
        if not ok:
            return out
        p = Path(norm)
        if p.exists() and not p.is_dir():
            return dict(out, ok=False, message="This is a file, not a folder")
        out["exists"] = p.is_dir()
        anchor = p
        while not anchor.exists() and anchor != anchor.parent:
            anchor = anchor.parent
        if anchor.exists():
            try:
                out["free"] = shutil.disk_usage(anchor).free
            except OSError:
                pass
        else:
            return dict(out, ok=False, message="This disk does not exist")
        if out["exists"]:
            out["packs"] = len(list(p.glob("*.basalt"))) + len(list(p.glob("*/*.basalt")))
        return out

    def models_dir_confirm(self, text: str) -> dict:
        chk = self.models_dir_check(text)
        if not chk["ok"]:
            raise UserError(chk["message"])
        try:
            Path(chk["path"]).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise UserError(f"Couldn't create this folder: {e.strerror or e}") from None
        return {"settings": settings.save({"models_dirs": [chk["path"]]}), "check": chk}

    def models_dirs_change(self, action: str, text: str) -> dict:
        """Add a models folder, take one off the list (nothing is deleted), or put one first (downloads go there)."""
        same = lambda p: os.path.normcase(os.path.normpath(p))                      # noqa: E731
        dirs = list(settings.load()["models_dirs"])
        at = next((i for i, d in enumerate(dirs) if same(d) == same(text)), None)
        if action == "add":
            chk = self.models_dir_check(text)
            if not chk["ok"]:
                raise UserError(chk["message"])
            if any(same(d) == same(chk["path"]) for d in dirs):
                raise UserError("This folder is already in the list")
            try:
                Path(chk["path"]).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise UserError(f"Couldn't create this folder: {e.strerror or e}") from None
            dirs.append(chk["path"])
        elif action not in ("remove", "first"):
            raise UserError("Unknown action")
        elif at is None:
            raise UserError("This folder is not in the list")
        elif action == "first":
            dirs.insert(0, dirs.pop(at))
        elif len(dirs) == 1:
            raise UserError("Keep at least one models folder")
        else:
            del dirs[at]
        return {"settings": settings.save({"models_dirs": dirs})}

    def schema(self) -> dict:
        g = gpu.query()
        cards = [{"index": c["index"], "name": c.get("name"), "mem_total_mib": c.get("mem_total_mib"),
                  "support": gpu.support(g, cards=[c["index"]])["level"]} for c in g.get("gpus") or []]
        return dict(P.schema(), archs=archs.table(), platform=sys.platform, default_port=paths.DEFAULT_BASALT_PORT,
                    cpu=cputopo.cpu(), gpus=cards)             # for the CPU thread and graphics card choices

    # ------------------------------------------------------------------ profiles
    def active_profile(self) -> dict | None:
        s = settings.load()
        pid = s.get("active_profile")
        p = profiles.get(pid) if pid else None
        if not p:
            allp = profiles.list_all()
            p = allp[0] if allp else None
        return p

    def set_active(self, pid: str) -> dict:
        p = profiles.get(pid)
        if not p:
            raise UserError("Profile not found", status=404)
        settings.save({"active_profile": pid})
        if not self.runner.running():
            self.runner.watch_port = p.get("server", {}).get("port")
        return p

    def resolve_profile(self, body: dict | None) -> dict:
        """A profile from a request: {"profile": {...}} (unsaved edits), {"profile_id": id}, or the active one."""
        body = body or {}
        if isinstance(body.get("profile"), dict):
            return profiles.normalize(body["profile"])
        if body.get("profile_id"):
            p = profiles.get(body["profile_id"])
            if not p:
                raise UserError("Profile not found", status=404)
            return p
        p = self.active_profile()
        if not p:
            raise UserError("No profiles yet")
        return p

    # ------------------------------------------------------------------ config
    @staticmethod
    def _is_service(prof: dict) -> bool:
        return (prof.get("backend") or "basalt") != "basalt"

    def _service_build(self, prof: dict, port_override: int | None = None) -> dict:
        """What the preview shows for a backend that is a service somewhere else: nothing is launched."""
        ext = prof.get("external") or {}
        port = port_override or (prof.get("server") or {}).get("port") or paths.DEFAULT_BASALT_PORT
        errors = [] if ext.get("url") else [{"field": "external.url", "message": "Enter the external service address"}]
        return {"config": {"backend": prof.get("backend"), "url": ext.get("url"), "model": ext.get("model") or None},
                "config_text": f"External service: {ext.get('url') or '(no address yet)'}\nNo processes are started; the gateway forwards requests to "
                               "it.",
                "argv": [], "cmdline": "", "cwd": None, "errors": errors, "warnings": [], "ok": not errors,
                "host": "0.0.0.0" if prof.get("lan") else "127.0.0.1", "port": port, "engine_port": None, "gateway": True,
                "lan": bool(prof.get("lan")), "version": None, "version_label": "External service"}

    def _is_process(self, prof: dict) -> bool:
        """A backend whose engine the launcher starts itself (and that is not Basalt)."""
        pl = self.plugins.plugins.get(prof.get("backend") or "basalt")
        return bool(pl and pl.kind == "backend" and pl.manifest.get("launch") and not pl.manifest.get("managed_by_kernel"))

    def _engine_estimate(self, prof: dict, card: dict | None) -> dict | None:
        """Memory figures from a launchable engine's own plugin (None when it has none). The kernel only reads the
        model file's size and metadata for it."""
        pid = prof.get("backend")
        if not self._is_process(prof) or not self.plugins.enabled(pid):
            return None
        model = None
        path = str(((prof.get("engines") or {}).get(pid) or {}).get("model") or "").strip().strip('"')
        if path.lower().endswith(".gguf") and Path(path).is_file():
            try:
                model = {"size": gguf.total_size(path), "meta": gguf.read_meta(path)["kv"]}
            except (gguf.GGUFError, OSError):
                model = None
        env = {"model": model, "gpu": {"total_mib": card.get("mem_total_mib"), "free_mib": card.get("mem_free_mib")} if card else None}
        try:
            if not (self.plugins.call(pid, "capabilities") or {}).get("estimate"):
                return None
            return self.plugins.call(pid, "estimate", prof, env)
        except plugins.PluginError as e:
            return {"figures": [], "notes": [str(e)]}

    def _process_spec(self, prof: dict, port: int) -> dict:
        """Ask the backend plugin how to start it, and accept only a program it declared, from its own engine folder."""
        pid = prof["backend"]
        spec = self.plugins.call(pid, "process_spec", prof, {"installed": engines_mod.installed(pid), "port": port, "host": "127.0.0.1"})
        argv = spec.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise plugins.PluginError("The startup command from the plugin is invalid")
        exe, root = Path(argv[0]).resolve(), engines_mod.engine_dir(pid).resolve()
        allowed = [x.lower() for x in self.plugins.plugins[pid].permissions.get("run") or []]
        if root not in exe.parents or exe.name.lower() not in allowed or not exe.is_file():
            raise plugins.PluginError(f"You can only start programs declared in the manifest under {root}, not {argv[0]}")
        return spec

    def _process_build(self, prof: dict, port_override: int | None = None, internal: int | None = None) -> dict:
        port = port_override or (prof.get("server") or {}).get("port") or paths.DEFAULT_BASALT_PORT
        internal = internal or self._engine_port()
        spec, errors = {}, []
        try:
            spec = self._process_spec(prof, internal)
        except plugins.PluginError as e:
            errors.append({"field": "engine", "message": str(e)})
        cmdline = subprocess.list2cmdline(spec["argv"]) if spec else ""
        return {"config": {"backend": prof.get("backend"), "settings": (prof.get("engines") or {}).get(prof.get("backend")) or {}},
                "config_text": cmdline or "(Startup command cannot be generated yet)", "argv": spec.get("argv") or [], "cmdline": cmdline, "cwd": spec.get("cwd"),
                "errors": errors, "warnings": [], "ok": not errors, "host": "0.0.0.0" if prof.get("lan") else "127.0.0.1",
                "port": port, "engine_port": internal, "gateway": True, "lan": bool(prof.get("lan")), "version": None,
                "version_label": spec.get("name") or prof.get("backend"), "spec": spec}

    def build(self, prof: dict, port_override: int | None = None) -> dict:
        if self._is_process(prof):
            return self._process_build(prof, port_override)
        if self._is_service(prof):
            return self._service_build(prof, port_override)
        v = versions.current()
        key_file = netutil.KEY_FILE if prof.get("lan") else None
        res = configgen.build(prof, self._infos_for(prof), v, port_override=port_override, key_file=key_file,
                              internal_port=self._engine_port() if self._use_gateway() else None,
                              cards=gpu.indices() or None)
        if res["ok"]:                   # several cards: the engine knows which choices each model takes
            for entry in res["config"]["models"]:
                words = ["--kv", str(entry["kv"])] if entry.get("kv") else []
                why = capabilities.gpu_plan_error(v, entry["model"], entry, words)
                if why:
                    res["errors"].append({"field": "params.gpu",
                                          "message": f"The engine refuses this choice of cards: {why}"})
                    res["ok"] = False
        chosen = settings.load()["basalt_version"]
        if chosen and not v:
            res["errors"] = [e for e in res["errors"] if e["field"] != "version"]
            res["errors"].insert(0,{"field": "version", "message": f"The Basalt version {chosen} selected in settings is "
                                                                   "no longer available; pick another one under "
                                                                   "'Settings'"})
            res["ok"] = False
        return res

    def preview(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        res = self.build(prof)
        port = res["port"]
        own = self.runner.running() and self.runner.info.get("port") == port
        res["port_free"] = True if own else netutil.port_free(port, res["host"])
        res.pop("spec", None)
        if body.get("deep") and res["ok"] and not self._is_service(prof):
            v = versions.current()
            configgen.write(res, configgen.PREVIEW_FILE)
            chk = versions.validate_with_basalt(v, configgen.PREVIEW_FILE)
            res["basalt_check"] = chk
            if not chk["ok"]:
                res["errors"].append({"field": "basalt", "message": "Basalt's own check: " + chk["error"]})
                res["ok"] = False
        return res

    def estimate(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        mm = self._infos_for(prof)
        g = gpu.query()
        by_index = {c["index"]: c for c in g.get("gpus") or []}
        main = (self._card_choice(prof)[0] or [None])[0]
        card = by_index.get(main) or (g["gpus"][0] if g.get("gpus") else None)
        if self._is_service(prof):                  # the estimate below knows Basalt's memory use only; others ask their plugin
            return {"estimates": [], "actual": None, "gpu": card, "running": self.runner.running(),
                    "engine": self._engine_estimate(prof, card)}
        running = self.runner.running()
        # as with the card: what our running engine holds must not be counted against the model a second time
        at_start = running and self.runner.info.get("ram_at_start")
        ram = at_start or sysmem.memory()
        known_start = running and self.runner.info.get("gpu_free_at_start_mib")
        at_start_free = (known_start and self.runner.info.get("gpus_free_at_start")) or {}
        # a Basalt this launcher did not start holds the card now: the free reading would count it as another program
        busy_unknown = not known_start and (running or self.runner.state == "external")
        out = []
        shared = prof.get("params") or {}
        for i, m in enumerate(prof.get("models") or []):
            info = mm.get(m["path"].replace("\\", "/").lower())
            if not info or info.get("error"):
                continue
            entry = dict(shared, **(m.get("params") or {}))
            chosen = gpuset.used(entry, list(by_index))
            cards = []
            for n in chosen:
                c = by_index.get(n)
                if not c:
                    continue
                free = at_start_free.get(str(n), c["mem_free_mib"])
                if known_start and n == chosen[0] and not at_start_free:
                    free = self.runner.info["gpu_free_at_start_mib"]
                cards.append({"index": n, "name": c.get("name"), "total_mib": c["mem_total_mib"], "free_mib": free})
            note = None
            mode = entry.get("gpu-mode") if len(cards) > 1 else None
            limit = (info.get("caps") or {}).get("max_gpus")
            possible = len(cards) == len(chosen) and (len(cards) < 2 or mode == "pool" or mode in ("peer", "split")
                                                      and not (limit and len(cards) > limit))
            if not possible:                # a choice that cannot start: do not show figures it would never reach
                cards, mode = cards[:1] or ([{"index": card["index"], "name": card.get("name"),
                                              "total_mib": card["mem_total_mib"],
                                              "free_mib": at_start_free.get(str(card["index"]), card["mem_free_mib"])}]
                                            if card else []), None
            if busy_unknown and cards:
                cal = calibration.get(info) or {}
                obs = cal.get("observed") or {}
                if obs.get("plan_free_mib") and cal.get("base_mib") is not None:
                    cards[0]["free_mib"] = obs["plan_free_mib"] + cal["base_mib"]
                    note = "Inference engine is running and using the GPU; estimated from free VRAM before startup during the last measured run"
                else:
                    note = "Inference engine is running and using the GPU; the GPU idle reading includes it too, so the estimate is overly pessimistic"
            e = estimate.estimate_cards(info, entry, cards, mode, ram, sysmem.disk(info.get("path")))
            if not possible:
                e["notes"].insert(0, "This choice of graphics cards cannot start as it is, so the figures are for one "
                                     "card only")
            if note:
                e["notes"].insert(0, note)
            if at_start and e.get("host") is not None:
                e["host"]["at_start"] = True
            e["model"] = info.get("name")
            e["path"] = info["path"]
            e["index"] = i
            out.append(e)
        actual = None
        if running and self.runner.actual:
            actual = self.runner.actual
        return {"estimates": out, "actual": actual, "gpu": card, "running": running}

    def sysinfo(self, models_dir: str | None = None) -> dict:
        """Cards, RAM and the drive of the models, for the machine panel on the home page."""
        g = gpu.query()
        gpus = g.get("gpus") or []
        selected = self._card_choice(self.active_profile())[0]
        main = next((c for c in gpus if selected and c["index"] == selected[0]), gpus[0] if gpus else None)
        return {"gpu": main, "gpus": gpus, "selected": selected, "ram": sysmem.memory(),
                "disk": sysmem.disk(models_dir or (settings.load().get("models_dirs") or [None])[0])}

    # ------------------------------------------------------------------ run
    def start(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        if self.runner.running():
            raise UserError('The inference engine is already running; stop it first, or use "Restart"')
        if self.runner.state == "external":
            raise UserError("Another inference engine is already running on the port (not started by lqvoren). Stop "
                            "it on the home page first, or use a different port.")
        self._preflight(prof)
        launched = (prof.get("id"), profiles.launch_key(prof), prof.get("backend") or "basalt")
        self._launched = None
        self.runner.set_restart_pending(None)
        how = (self._start_process if self._is_process(prof)
               else self._start_service if self._is_service(prof) else self._start_basalt)
        stops = self._stops
        out = how(prof, body)
        self._launched = launched
        self.profile_changed(launched[0])               # started from unsaved edits: the saved profile may differ already
        if self._stops != stops:                        # Stop was pressed while this start was still on its way
            self.stop()
            out = dict(out, stopped=True)
        return out

    def preflight(self, prof: dict) -> dict:
        """Can this profile's engine start at all on this computer? The environment problems that would make it fail,
        each with its fix, and the version they are about (for the environment check). Engines other than Basalt
        answer through their plugin's optional preflight()."""
        if self._is_service(prof):                      # every engine but Basalt (one lqvoren starts, or a service)
            pid = prof["backend"]
            try:
                out = self.plugins.call(pid, "preflight", prof, {"installed": engines_mod.installed(pid), "hw": self._hardware()},
                                        optional=True) or {}
            except plugins.PluginError as e:
                out = {"problems": [{"id": "plugin", "label": pid, "detail": str(e)}]}
            probs = [dict(x, status="fail") for x in out.get("problems") or [] if isinstance(x, dict) and x.get("detail")]
            return {"problems": probs, "version": None, "backend": pid}
        v = versions.current()
        return {"problems": envcheck.blocking(v), "version": v["id"] if v else None, "backend": "basalt",
                "repair": envcheck.repair_steps(v) if v else []}

    def _preflight(self, prof: dict) -> None:
        pre = self.preflight(prof)
        if pre["problems"]:
            first = pre["problems"][0]
            raise UserError("The engine can't start on this computer yet: " + first["detail"],
                            [{"field": "env", "message": x["detail"], "env": True, "version": pre["version"],
                              "backend": pre["backend"], "repair": bool(pre.get("repair"))} for x in pre["problems"]],
                            status=412)

    def profile_changed(self, pid: str) -> None:
        """Does the running server still match its profile? A restart is offered only when it does not, so putting a
        value (or the engine) back takes the offer away again."""
        if not self._launched or self._launched[0] != pid:
            return
        p = profiles.get(pid)
        why = None
        if p and profiles.launch_key(p) != self._launched[1]:
            why = "engine" if (p.get("backend") or "basalt") != self._launched[2] else "settings"
        self.runner.set_restart_pending(why)

    def _start_basalt(self, prof: dict, body: dict) -> dict:
        self._require_supported_gpu(prof, body)
        s = settings.load()
        self._close_engine_door()
        key = netutil.ensure_key() if prof.get("lan") else None
        self._engine_port(fresh=True) if self._use_gateway() else None
        res = self.build(prof)
        if not res["ok"]:
            raise UserError("Configuration has errors; not started", res["errors"])
        notes = []
        port = res["port"]
        if not netutil.port_free(port, res["host"]) and time.time() - self.runner.stopped_at < 30:
            # our own server just stopped (a restart): Windows can hold its port a few moments, so wait for it
            # instead of moving to another port that the clients do not know about
            for _ in range(50):
                time.sleep(0.2)
                if netutil.port_free(port, res["host"]):
                    break
        if not netutil.port_free(port, res["host"]):
            auto = body.get("auto_port", s.get("auto_port"))
            if not auto:
                raise _port_taken(port)
            new = netutil.find_free_port(port + 1, res["host"])
            if not new:
                raise UserError(f"Port {port} is in use, and no free port was found nearby")
            notes.append(_port_moved(port, new))
            res = self.build(prof, port_override=new)
        v = versions.current()
        path = configgen.write(res)
        chk = versions.validate_with_basalt(v, path, ["--api-key-file", str(netutil.KEY_FILE)] if key and not res.get("gateway") else [])
        if not chk["ok"]:
            raise UserError("Inference engine rejected this configuration: " + chk["error"], [{"field": "basalt", "message": chk["error"]}])
        if chk.get("skipped"):
            notes.append(chk["skipped"])
        mm = self._infos_for(prof)
        models = []
        for i, m in enumerate(prof.get("models") or []):
            info = dict(mm.get(m["path"].replace("\\", "/").lower()) or {})
            info["alias"] = res["config"]["models"][i].get("alias") if i < len(res["config"]["models"]) else None
            models.append({k: info.get(k) for k in ("path", "file", "name", "alias", "arch", "arch_label", "cache_id",
                                                     "has_vision", "expert_total")})
        try:
            self.runner.start(res, path, prof, models, None if res.get("gateway") else key)
        except RuntimeError as e:
            raise UserError(str(e)) from None
        if res.get("gateway"):                          # after the engine is "starting": the watcher closes a door whose engine is "stopped"
            try:
                self.gateway.set_upstream(res["engine_port"], None)
                self.gateway.open("main", res["host"], res["port"])
            except OSError as e:
                self.runner.stop()
                raise UserError(f"The gateway couldn't open port {res['port']}: {e}") from None
        else:                                           # direct mode: no local door, but the remote door still forwards
            self.gateway.set_upstream(res["port"], key)
            self._direct_upstream = True
        if profiles.get(prof["id"]):
            settings.save({"active_profile": prof["id"]})
        self.runner.watch_port = res["port"]
        return {"ok": True, "notes": notes, "port": res["port"], "cmdline": res["cmdline"], "config": res["config"],
                "warnings": res["warnings"]}

    # ------------------------------------------------------------------ another engine the launcher starts itself
    def _start_process(self, prof: dict, body: dict) -> dict:
        self._close_engine_door()
        if prof.get("lan"):
            netutil.ensure_key()
        internal = self._engine_port(fresh=True)
        res = self._process_build(prof, internal=internal)
        if not res["ok"]:
            raise UserError(res["errors"][0]["message"], res["errors"])
        port, host, notes = res["port"], res["host"], []
        if not netutil.port_free(port, host) and time.time() - self.runner.stopped_at < 30:
            for _ in range(50):
                time.sleep(0.2)
                if netutil.port_free(port, host):
                    break
        if not netutil.port_free(port, host):
            if not body.get("auto_port", settings.load().get("auto_port")):
                raise _port_taken(port)
            new = netutil.find_free_port(port + 1, host)
            if not new:
                raise UserError(f"Port {port} is in use, and no free port was found nearby")
            notes.append(_port_moved(port, new))
            port = new
        spec = res["spec"]
        name = spec.get("model") or prof.get("backend")
        info = {"profile_id": prof.get("id"), "profile_name": prof.get("name"), "backend": prof.get("backend"),
                "models": [{"name": name, "alias": name}], "model_names": [name], "port": port, "host": host, "lan": res["lan"],
                "engine_port": internal, "gateway": True, "version": None, "version_label": res["version_label"],
                "cmdline": res["cmdline"], "config_path": None, "config": res["config"], "context": spec.get("context")}
        try:
            self.runner.start_process(info, spec["argv"], spec.get("cwd"), f"http://127.0.0.1:{internal}{spec.get('health') or '/health'}")
        except RuntimeError as e:
            raise UserError(str(e)) from None
        try:
            self.gateway.set_upstream(internal, None)
            self.gateway.open("main", host, port)
        except OSError as e:
            self.runner.stop()
            raise UserError(f"The gateway couldn't open port {port}: {e}") from None
        if profiles.get(prof["id"]):
            settings.save({"active_profile": prof["id"]})
        self.runner.watch_port = None
        return {"ok": True, "notes": notes, "port": port, "cmdline": res["cmdline"], "config": res["config"], "warnings": []}

    def engine_models(self, pid: str) -> dict:
        """Model files a launchable engine can load, from the model folders (a few levels deep)."""
        pl = self.plugins.plugins.get(pid)
        if not pl or pl.kind != "backend" or not pl.manifest.get("launch"):
            raise UserError("No such engine", status=404)
        try:
            exts = tuple(self.plugins.call(pid, "model_formats").get("formats") or [])
        except plugins.PluginError as e:
            raise UserError(str(e)) from None
        found, seen = [], set()
        for base in settings.load().get("models_dirs") or []:
            for pattern in ("*", "*/*", "*/*/*"):
                for f in Path(base).glob(pattern) if Path(base).is_dir() else []:
                    low = f.name.lower()
                    part = re.search(r"-(\d{5})-of-\d{5}\.gguf$", low)
                    if not exts or not low.endswith(exts) or not f.is_file() or "mmproj" in low or (part and part.group(1) != "00001"):
                        continue
                    path = paths.posix(f)
                    if path in seen or len(found) >= 200:
                        continue
                    seen.add(path)
                    name, context_length = f.stem, None
                    if low.endswith(".gguf"):
                        try:
                            info = gguf.summary(str(f))
                            name, context_length = info["name"] or f.stem, info["context_length"]
                        except gguf.GGUFError:
                            pass
                    found.append({"path": path, "file": f.name, "name": str(name), "size": gguf.total_size(str(f)) if low.endswith(".gguf") else f.stat().st_size,
                                  "context_length": context_length})
        return {"models": found}

    # ------------------------------------------------------------------ a backend that is a service
    @staticmethod
    def _parse_upstream(url: str) -> dict:
        u = urllib.parse.urlparse(url.strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise UserError("The external service address should look like http://127.0.0.1:1234/v1")
        base = u.path.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        return {"host": u.hostname, "port": u.port or (443 if u.scheme == "https" else 80), "tls": u.scheme == "https", "base": base}

    @staticmethod
    def _probe_service(up: dict, key: str | None):
        import http.client as hc
        cls = hc.HTTPSConnection if up["tls"] else hc.HTTPConnection
        try:
            c = cls(up["host"], up["port"], timeout=4)
            c.request("GET", up["base"] + "/v1/models", headers={"Authorization": "Bearer " + key} if key else {})
            r = c.getresponse()
            body = r.read(200000)
            c.close()
        except (OSError, hc.HTTPException) as e:
            return False, f"Can't connect to {up['host']}:{up['port']}: {e}"
        if r.status in (401, 403):
            return False, "The external service rejected the key"
        if r.status != 200:
            return False, f"The external service responded with {r.status}"
        try:
            n = len(json.loads(body).get("data") or [])
        except (ValueError, AttributeError):
            n = 0
        return True, f"{n} models available" if n else "External service available"

    def service_models(self, prof: dict) -> list[str]:
        ext = prof.get("external") or {}
        if not ext.get("url"):
            return []
        up = self._parse_upstream(ext["url"])
        import http.client as hc
        cls = hc.HTTPSConnection if up["tls"] else hc.HTTPConnection
        try:
            c = cls(up["host"], up["port"], timeout=4)
            c.request("GET", up["base"] + "/v1/models", headers={"Authorization": "Bearer " + ext["key"]} if ext.get("key") else {})
            data = json.loads(c.getresponse().read(500000))
            c.close()
            return [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
        except (OSError, ValueError, hc.HTTPException):
            return []

    def _start_service(self, prof: dict, body: dict) -> dict:
        bid = prof.get("backend")
        try:
            spec = self.plugins.call(bid, "launch_spec", prof)
        except plugins.PluginError as e:
            raise UserError(str(e)) from None
        up_spec = spec.get("upstream") or {}
        up = self._parse_upstream(up_spec.get("url") or "")
        key = up_spec.get("key") or None
        res = self.build(prof)
        port, host, notes = res["port"], res["host"], []
        if not netutil.port_free(port, host):
            auto = body.get("auto_port", settings.load().get("auto_port"))
            if not auto:
                raise _port_taken(port)
            new = netutil.find_free_port(port + 1, host)
            if not new:
                raise UserError(f"Port {port} is in use, and no free port was found nearby")
            notes.append(_port_moved(port, new))
            port = new
        names = [n for n in [spec.get("model")] if n] or self.service_models(prof)
        info = {"profile_id": prof.get("id"), "profile_name": prof.get("name"), "models": [{"name": n, "alias": n} for n in names],
                "model_names": names, "port": port, "host": host, "lan": res["lan"], "engine_port": None, "gateway": True, "virtual": True,
                "version": None, "version_label": spec.get("name") or "External service",
                "cmdline": f"(External service {up['host']}:{up['port']}, no processes started)", "config_path": None, "config": res["config"]}
        try:
            self.runner.start_virtual(info, lambda: self._probe_service(up, key))
        except RuntimeError as e:
            raise UserError(str(e)) from None
        try:
            self.gateway.set_upstream(up["port"], key, up["host"], up["tls"], up["base"])
            self.gateway.open("main", host, port)
        except OSError as e:
            self.runner.stop()
            raise UserError(f"The gateway couldn't open port {port}: {e}") from None
        if profiles.get(prof["id"]):
            settings.save({"active_profile": prof["id"]})
        self.runner.watch_port = None
        return {"ok": True, "notes": notes, "port": port, "cmdline": info["cmdline"], "config": res["config"], "warnings": []}

    def backends(self) -> dict:
        """The engines the user can choose for a profile: Basalt (built in) and every backend plugin that is on."""
        out = []
        for pl in self.plugins.by_kind("backend", only_enabled=False):
            on = self.plugins.enabled(pl.id)
            item = {"id": pl.id, "name": pl.name, "description": pl.manifest.get("description", ""), "enabled": on,
                    "needs_consent": self.plugins.added(pl.id), "builtin": bool(pl.manifest.get("builtin")), "service": False, "launch": bool(pl.manifest.get("launch")),
                    "download": bool(pl.manifest.get("engine")),
                    "installed": len(engines_mod.installed(pl.id)) if pl.manifest.get("engine") else 0}
            if on:
                try:
                    caps = self.plugins.call(pl.id, "capabilities") or {}
                    item.update(service=bool(caps.get("service")), capabilities=caps)
                    item["support"] = self.plugins.call(pl.id, "support", {"platform": sys.platform})
                except plugins.PluginError as e:
                    item["error"] = str(e)
            out.append(item)
        return {"backends": out}

    def stop(self) -> dict:
        self._stops += 1
        self._final_sync()
        self.runner.stop()
        self._close_engine_door()
        return {"ok": True}

    def _require_supported_gpu(self, prof: dict, body: dict) -> None:
        cards, mode = self._card_choice(prof)
        sup = gpu.support(cards=cards, mode=mode)
        if sup["level"] == "fail" and not body.get("ignore_gpu_support"):
            raise UserError(sup["title"], [{"field": "gpu", "message": sup["why"], "report": sup}], status=409)

    def _check_startable(self, prof: dict, body: dict) -> None:
        """Refuse a restart that could not start, while the running server is still there."""
        if prof.get("lan"):
            netutil.ensure_key()
        if self._is_service(prof) and not self._is_process(prof):
            try:
                spec = self.plugins.call(prof.get("backend"), "launch_spec", prof)
            except plugins.PluginError as e:
                raise UserError(str(e)) from None
            self._parse_upstream((spec.get("upstream") or {}).get("url") or "")
            return
        if not self._is_service(prof):
            self._require_supported_gpu(prof, body)
        self._preflight(prof)                           # a broken environment must not cost the server that runs now
        res = self.build(prof)
        if not res["ok"]:
            raise UserError("Configuration has errors; the running server was left as it is", res["errors"])

    def restart(self, body: dict) -> dict:
        if self.runner.running():
            self._check_startable(self.resolve_profile(body), body)
            self._final_sync()
            self.runner.stop()
            for _ in range(50):
                if not self.runner.running():
                    break
                time.sleep(0.1)
            self._close_engine_door()
        return self.start(body)

    # ------------------------------------------------------------------ API card
    def api_info(self) -> dict:
        snap = self.runner.snapshot()
        info = snap.get("info") or {}
        prof = self.active_profile() or {}
        running = self.runner.running()
        port = info.get("port") if running else (prof.get("server") or {}).get("port", 8080)
        lan = info.get("lan") if running else prof.get("lan", False)
        key = netutil.read_key() if lan else None
        local = f"http://127.0.0.1:{port}"
        lan_urls = [f"http://{ip}:{port}" for ip in netutil.lan_addresses()] if lan else []
        models = []
        if running and snap["state"] in ("running", "busy", "unloaded", "loading"):
            try:
                data = http_json(local + "/v1/models", key=key, timeout=2)
                models = [{"id": m.get("id"), "status": _status_text(m.get("status") or m.get("state"))} for m in data.get("data", [])]
            except Exception:                           # noqa: BLE001
                models = []
        if not models:
            mm = self._infos_for(prof) if prof and not self._is_service(prof) else {}
            for m in prof.get("models") or []:
                i = mm.get(m["path"].replace("\\", "/").lower()) or {}
                models.append({"id": (m.get("params") or {}).get("alias") or i.get("name") or Path(m["path"]).stem,
                               "status": None})
        name = models[0]["id"] if models else "model"
        base = (lan_urls[0] if lan_urls else local)
        return {"running": running, "state": snap["state"], "port": port, "local": local, "lan": lan,
                "lan_urls": lan_urls, "base_url": local + "/v1", "gateway": bool(info.get("gateway")) if running else self._use_gateway(), "models": models, "key_set": bool(key),
                "key_masked": netutil.mask(key),
                "examples": _examples(local, base, name, bool(key))}

    def basalt_load(self, model: str) -> dict:
        """POST /v1/load on the running server: swap to a model ahead of its first request (multi-model routing)."""
        return self.model_action("load", model or None)

    def reveal_key(self) -> dict:
        return {"key": netutil.read_key()}

    def regenerate_key(self) -> dict:
        k = netutil.new_key()
        return {"key_masked": netutil.mask(k), "restart_needed": self.runner.running() and bool(self.runner.info.get("lan"))}

    # ------------------------------------------------------------------ environment
    def env_engines(self) -> list[dict]:
        """The engines the environment check can look at: Basalt, and every backend plugin that is on."""
        out = [{"id": "basalt", "name": "Basalt"}]
        for pl in self.plugins.by_kind("backend"):
            if not pl.manifest.get("managed_by_kernel"):
                out.append({"id": pl.id, "name": pl.name, "service": not pl.manifest.get("launch")})
        return out

    def env(self, version_id: str | None = None, backend: str | None = None) -> dict:
        """The environment check of one engine: the one asked for, else the one the active profile uses (switching the
        engine switches what is checked). Basalt's own items, or what the engine's plugin reports, then what every
        engine needs."""
        prof = self.active_profile() or {}
        bid = backend or prof.get("backend") or "basalt"
        engines = self.env_engines()
        eng = next((e for e in engines if e["id"] == bid), None)
        if not eng:                                     # the profile's engine whose plugin is off or gone: say so here
            pl = self.plugins.plugins.get(bid)
            why = (self.plugins._off_reason(pl) if pl else f'No plugin "{bid}" is installed')
            return {"backend": {"id": bid, "name": pl.name if pl else bid}, "engines": engines, "version": None, "repair": [],
                    "items": [{"id": "plugin", "label": pl.name if pl else bid, "status": "fail", "detail": why, "hint": None,
                               "fix": None, "fix_label": None}]}
        port = None if self.runner.running() else (prof.get("server") or {}).get("port")
        dirs = settings.load()["models_dirs"]
        if bid == "basalt":
            v = versions.get(version_id) if version_id else versions.current()
            steps = envcheck.repair_steps(v) if v else []
            return {"backend": eng, "engines": engines, "version": v, "cuda_dirs": envcheck.cuda_bin_dirs(),
                    "items": envcheck.basalt_items(v) + envcheck.common_items(dirs, port),
                    "repair": [{"id": s, "label": REPAIR_STEPS[s]} for s in steps]}
        local = not eng.get("service")
        items = (envcheck.gpu_items() if local else []) + self._plugin_env(bid, dict(prof, backend=bid))
        return {"backend": eng, "engines": engines, "version": None, "items": items + envcheck.common_items(dirs, port, local),
                "repair": []}

    def _plugin_env(self, pid: str, prof: dict) -> list[dict]:
        """What an engine's plugin says about this computer: its own env_check() (every item, good ones too), else its
        preflight() problems, else just that nothing stops it."""
        pl = self.plugins.plugins[pid]
        env = {"installed": engines_mod.installed(pid), "hw": self._hardware()}
        try:
            out = self.plugins.call(pid, "env_check", prof, env, optional=True)
            if out is None:
                probs = self.preflight(prof)["problems"]
                out = {"items": probs or [{"id": "ready", "label": pl.name, "status": "ok", "detail": "Nothing found that stops it from starting"}]}
        except plugins.PluginError as e:
            out = {"items": [{"id": "plugin", "label": pl.name, "status": "fail", "detail": str(e)}]}
        items = []
        for x in out.get("items") or []:
            if not isinstance(x, dict) or not x.get("detail"):
                continue
            st = x.get("status") if x.get("status") in ("ok", "warn", "fail", "info") else "fail"
            items.append({"id": f"{pid}:{x.get('id') or 'item'}", "label": str(x.get("label") or pl.name), "status": st,
                          "detail": str(x["detail"]), "hint": x.get("hint"), "backend": pid,
                          "fix": x.get("fix"), "fix_label": x.get("fix_label") if x.get("fix") else None})
        return items

    def env_fix(self, fix_id: str, version_id: str | None, backend: str | None = None) -> dict:
        if backend and backend != "basalt":             # an engine plugin repairs its own environment, as a job
            pl = self.plugins.plugins.get(backend)
            if not pl or pl.kind != "backend":
                raise UserError("No such engine", status=404)
            if self.runner.running() and self.runner.info.get("backend") == backend:
                raise UserError("This engine is running; stop it first")
            env = {"installed": engines_mod.installed(backend)}

            def run(job):
                out = self.plugins.call(backend, "env_fix", fix_id, env, optional=True)
                if out is None:
                    raise RuntimeError(f"{pl.name} has no repair for this; see its hint")
                return out
            return self.jobs.start("env", f"Repairing {pl.name}", run).to_dict()
        v = versions.get(version_id) if version_id else versions.current()
        if not v:
            raise UserError("No Basalt version selected")
        if self.runner.running() and self.runner.info.get("version") == v["id"]:
            raise UserError("This version is running; stop the inference engine first")
        root = Path(v["path"])
        venv = root / ".venv"
        py = versions.venv_python(root)
        req = root / "requirements.txt"
        need = envcheck.required_python(root)

        def install(job):
            rc = job.run_process(envcheck.pip_install(py, req), cwd=str(root))
            if rc != 0:
                raise RuntimeError(f"pip failed (exit code {rc})")
            (venv / ".basalt_deps_ok").touch()
            return {"ok": True}

        def python(job):
            want = envcheck.python_to_install(need)
            winget = shutil.which("winget")
            if not winget:
                raise RuntimeError(f"Python {need[0]}.{need[1]} or newer is needed and winget (the Windows package manager) is "
                                   f"not available to install it: install Python {want} from python.org, then repair again")
            job.log.add(f"Installing Python {want} for this user with winget (downloads about 30 MB)", src="launcher")
            rc = job.run_process([winget, "install", "--exact", "--id", f"Python.Python.{want}", "--scope", "user", "--silent",
                                  "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"],
                                 cwd=str(root))
            envcheck.pythons(max_age=0)                 # look again, whatever winget said (it can exit 1 for "already there")
            if not envcheck.system_python(need):
                raise RuntimeError(f"Installing Python {want} failed (winget exit code {rc}); install it from python.org, "
                                   "then repair again")

        def rebuild(job):
            sys_py = envcheck.system_python(need)
            if not sys_py:
                raise RuntimeError(f"No Python {need[0]}.{need[1]} or newer is installed to create the venv with")
            if venv.exists():
                backup = root / f".venv.old-{int(time.time())}"
                job.log.add(f"Renamed the old .venv to {backup.name} (you can delete it once the new environment is "
                            "confirmed working)", src="launcher")
                venv.rename(backup)
            rc = job.run_process([*sys_py, "-m", "venv", str(venv)], cwd=str(root))
            if rc != 0:
                raise RuntimeError(f"Failed to create the venv (exit code {rc})")
            job.run_process([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"], cwd=str(root))

        if fix_id == "deps-install":
            return self.jobs.start("env", f"Installing dependencies for {v['label']}", install).to_dict()
        if fix_id == "venv-rebuild":
            if not envcheck.system_python(need):
                raise UserError(f"No Python {need[0]}.{need[1]} or newer found to create the venv; use Repair to install one")

            def run_rebuild(job):
                rebuild(job)
                return install(job)
            return self.jobs.start("env", f"Rebuilding the .venv for {v['label']}", run_rebuild).to_dict()
        if fix_id == "repair":
            steps = envcheck.repair_steps(v)
            if not steps:
                raise UserError(f"Nothing to repair: {v['label']} is ready to start")

            def run_repair(job):
                for s in steps:
                    job.log.add(f"—— {REPAIR_STEPS[s]} ——", src="launcher")
                    {"python-install": python, "venv-rebuild": rebuild, "deps-install": install}[s](job)
                    if job.cancelled:
                        raise RuntimeError("Cancelled")
                left = envcheck.blocking(v)
                if left:
                    raise RuntimeError("Still not ready: " + "; ".join(x["detail"] for x in left))
                return {"ok": True, "steps": steps}
            return self.jobs.start("env", f"Repairing the environment of {v['label']}", run_repair).to_dict()
        raise UserError(f"Unknown fix: {fix_id}")

    # ------------------------------------------------------------------ probe / bench
    def _tool_args(self, prof: dict) -> tuple[dict, dict, list[str]]:
        if self.runner.running():
            raise UserError("The inference engine is running and will use VRAM; stop it before testing")
        res = self.build(prof)
        if not res["ok"]:
            raise UserError("Configuration has errors", res["errors"])
        v = versions.current()
        entry = res["config"]["models"][0]
        return v, entry, tuning.engine_args(entry)

    def probe(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        v, entry, words = self._tool_args(prof)
        if not v.get("has_probe"):
            raise UserError(f"{v['label']} has no basalt-probe.exe")
        argv = [str(Path(v["path"]) / "bin" / "basalt-probe.exe"), "--model", entry["model"]]
        if words:
            argv += ["--", *words]

        def run(job):
            rc = job.run_process(argv, cwd=v["path"], env=envcheck.child_env())
            lines = [x["text"] for x in job.log.since(0) if x["src"] == "probe"]
            result = tuning.parse_probe(lines)
            result["exit_code"] = rc
            result["profile_id"] = prof.get("id")
            result["file"] = tuning.save_run("probe", {"profile": prof.get("name"), "model": entry["model"],
                                                       "args": words, "version": v["label"]}, lines, result).name
            if rc != 0 and not job.cancelled:
                raise RuntimeError(f"basalt-probe exit code {rc}")
            return result
        return self.jobs.start("probe", "Auto-tuning (basalt-probe)", run).to_dict()

    def apply_probe(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        sugg = body.get("suggestions") or {}
        if not isinstance(sugg, dict) or not sugg:
            raise UserError("No suggested value to apply")
        new = tuning.apply_suggestions(prof, sugg)
        if profiles.get(new["id"]):
            new = profiles.save(new)
        return {"profile": new}

    def bench(self, body: dict) -> dict:
        prof = self.resolve_profile(body)
        v, entry, words = self._tool_args(prof)
        if not v.get("has_bench"):
            raise UserError(f"{v['label']} has no basalt-bench.exe")
        tests = body.get("tests") or "conv,struct,prose"
        if not all(t in ("conv", "struct", "prose") for t in tests.split(",")):
            raise UserError("Test items can only be conv, struct, or prose")
        argv = [str(Path(v["path"]) / "bin" / "basalt-bench.exe"), "--model", entry["model"], "-t", tests]
        if words:
            argv += ["--", *words]

        def run(job):
            rc = job.run_process(argv, cwd=v["path"], env=envcheck.child_env())
            lines = [x["text"] for x in job.log.since(0) if x["src"] == "bench"]
            result = tuning.parse_bench(lines)
            result["exit_code"] = rc
            result["file"] = tuning.save_run("bench", {"profile": prof.get("name"), "model": entry["model"],
                                                       "args": words, "tests": tests, "version": v["label"]},
                                             lines, result).name
            if rc != 0 and not job.cancelled:
                raise RuntimeError(f"basalt-bench exit code {rc}")
            return result
        return self.jobs.start("bench", "Benchmark (basalt-bench)", run).to_dict()

    def verify_model(self, body: dict) -> dict:
        path = body.get("path")
        expected = (body.get("sha256") or "").strip().lower() or None
        mm = self.model_map()
        if not path or path.replace("\\", "/").lower() not in mm:
            raise UserError("Only .basalt files in the model directory can be validated")

        def run(job):
            def prog(done, total):
                job.progress = done / total if total else None
            h = modelfile.sha256_file(path, progress=prog, cancelled=lambda: job.cancelled)
            job.log.add(f"SHA-256 {h}", src="launcher")
            return {"sha256": h, "expected": expected, "match": (h == expected) if expected else None}
        return self.jobs.start("verify", f"Verify {Path(path).name}", run, exclusive=False).to_dict()

    # ------------------------------------------------------------------ model downloads
    def _dirs(self) -> list[Path]:
        return [Path(d) for d in settings.load()["models_dirs"]]

    def _in_model_dirs(self, folder: Path) -> bool:
        return paths.posix(folder).lower() in [paths.posix(d).lower() for d in self._dirs()]

    def _running_download(self, dest: Path):
        return next((j for j in self.jobs.items.values() if j.kind == "download" and j.state == "running"
                     and j.meta.get("dest") == str(dest)), None)

    def model_formats(self) -> list[dict]:
        """The model file formats the engines that are on can read, and which engines: [{ext, tag, engines}]."""
        by_ext: dict[str, list[str]] = {".basalt": ["Basalt"]}
        for pl in self.plugins.by_kind("backend"):
            if pl.manifest.get("managed_by_kernel"):
                continue
            try:
                exts = (self.plugins.call(pl.id, "model_formats", optional=True) or {}).get("formats") or []
            except plugins.PluginError:
                continue
            for e in exts:
                if isinstance(e, str) and re.fullmatch(r"\.[a-z0-9]{1,12}", e.lower()):
                    by_ext.setdefault(e.lower(), []).append(pl.name)
        return [{"ext": e, "tag": hub.tag_of(e), "engines": names} for e, names in by_ext.items()]

    def _formats(self, only: str | None = None) -> list[str]:
        exts = [f["ext"] for f in self.model_formats()]
        if only:
            exts = [e for e in exts if e == only.lower() or hub.tag_of(e) == only.lower()]
            if not exts:
                raise UserError("No engine that is on reads this format")
        return exts

    def hub_search(self, query: str, sort: str = "downloads", fmt: str | None = None) -> dict:
        try:
            return {"models": hub.search(query, self._formats(fmt), sort=sort), "formats": self.model_formats()}
        except hub.HubError as e:
            raise UserError(str(e)) from None

    def hub_recommended(self, fmt: str | None = None) -> dict:
        try:
            return dict(hub.recommended(self._formats(fmt)), formats=self.model_formats())
        except hub.HubError as e:
            raise UserError(str(e)) from None

    def hub_catalog(self) -> dict:
        dirs = self._dirs()
        active = {j.meta.get("dest") for j in self.jobs.items.values() if j.kind == "download" and j.state == "running"}
        pend = [p for p in downloader.pending(dirs) if p["dest"] not in active]
        return {"formats": self.model_formats(), "token_set": bool(hub.read_token()), "dirs": [str(d) for d in dirs],
                "installed_files": sorted(m["file"].lower() for m in self.models()["models"]), "pending": pend,
                "jobs": [j.to_dict() for j in sorted(self.jobs.items.values(), key=lambda j: j.started, reverse=True)
                         if j.kind == "download"][:10]}

    def hub_files(self, repo: str, refresh: bool = False) -> dict:
        formats = self.model_formats()
        try:
            files = hub.list_files(repo, [f["ext"] for f in formats], refresh=refresh)
        except hub.HubError as e:
            raise UserError(str(e)) from None
        engines = {f["ext"]: f["engines"] for f in formats}
        dirs = self._dirs()
        target = dirs[0] if dirs else paths.DEFAULT_MODELS_DIR
        free = shutil.disk_usage(target).free if target.exists() else None
        for f in files:
            part = target / (f["name"] + ".part")
            have = part.stat().st_size if part.exists() else 0
            f["exists"] = (target / f["name"]).exists()
            f["partial"] = have
            f["fits"] = free is None or free >= (f["size"] or 0) - have + downloader.MARGIN
            f["engines"] = next((v for e, v in engines.items() if f["name"].lower().endswith(e)), [])
        return {"repo": repo, "files": files, "target": str(target), "free": free, "info": hub.repo_info(repo)}

    def hub_download(self, body: dict) -> dict:
        repo, path = str(body.get("repo", "")), str(body.get("path", ""))
        try:
            files = hub.list_files(repo, self._formats())
        except hub.HubError as e:
            raise UserError(str(e)) from None
        f = next((x for x in files if x["path"] == path), None)
        if not f:
            raise UserError("This file is not in the repository")
        dirs = self._dirs()
        target_dir = Path(body["dir"]) if body.get("dir") else (dirs[0] if dirs else paths.DEFAULT_MODELS_DIR)
        if not self._in_model_dirs(target_dir):
            raise UserError("Downloads can only go to the model directory in Settings")
        dest = target_dir / f["name"]
        if dest.exists():
            raise UserError(f"{f['name']} is already in the model directory")
        if self._running_download(dest):
            raise UserError("This file is downloading")
        part = dest.with_name(dest.name + ".part")
        need = max(0, (f["size"] or 0) - (part.stat().st_size if part.exists() else 0))
        ok, free = downloader.disk_check(target_dir, need)
        if not ok:
            raise UserError(f"Not enough disk space: {need / 2 ** 30:.1f} GiB more is needed (plus 1 GiB to spare), {target_dir} has only {free / 2 ** 30:.1f} "
                            "GiB free")
        meta = {"repo": repo, "path": path, "file": f["name"], "dest": str(dest), "size": f["size"], "sha256": f["sha256"]}

        def run(job):
            r = downloader.download(hub.file_url(repo, path), dest, size=f["size"], sha256=f["sha256"],
                                    headers=hub.auth_headers(), job=job, meta={"kind": "model", "repo": repo, "path": path})
            job.log.add(f"Done: {dest} (SHA-256 {'matches' if r['verified'] else 'not provided, not checked'})", src="launcher")
            return r
        job = self.jobs.start("download", f"Download {f['name']}", run, exclusive=False, meta=meta)
        return job.to_dict()

    def hub_discard(self, body: dict) -> dict:
        dest = Path(str(body.get("dest", "")))
        if not self._in_model_dirs(dest.parent):
            raise UserError("Only incomplete downloads in the model directory can be deleted")
        if self._running_download(dest):
            raise UserError("Pause this download first")
        downloader.discard(dest)
        return {"ok": True}

    def hub_token(self, body: dict) -> dict:
        try:
            hub.save_token(body.get("token") or None)
        except hub.HubError as e:
            raise UserError(str(e)) from None
        return {"token_set": bool(hub.read_token())}

    # ------------------------------------------------------------------ upgrades
    def upgrade_releases(self, refresh: bool = False) -> dict:
        try:
            r = upgrade.releases(refresh=refresh)
        except upgrade.UpgradeError as e:
            raise UserError(str(e)) from None
        r["installed"] = versions.scan()
        r["running_version"] = self.runner.info.get("version") if self.runner.running() else None
        r["jobs"] = [j.to_dict() for j in sorted(self.jobs.items.values(), key=lambda j: j.started, reverse=True)
                     if j.kind == "upgrade"][:5]
        return r

    def upgrade_install(self, body: dict) -> dict:
        tag = str(body.get("tag", ""))
        try:
            job = self.jobs.start("upgrade", f"Install Basalt {tag}", lambda j: upgrade.install(j, tag), meta={"tag": tag})
        except RuntimeError as e:
            raise UserError(str(e)) from None
        return job.to_dict()

    def upgrade_report(self, body: dict) -> dict:
        """Upgrade notes and profile checks for an installed version, against the newest other installed version."""
        tag = str(body.get("tag", ""))
        try:
            data = upgrade.releases()
        except upgrade.UpgradeError as e:
            raise UserError(str(e)) from None
        rel = next((r for r in data["releases"] if r["tag"] == tag), None)
        if not rel or not rel["installed"]:
            raise UserError("This version is not installed yet")
        others = [v["id"] for v in versions.scan() if v["id"] != rel["folder"]]
        before = body.get("from") or (others[0] if others else None)
        return upgrade.report_for(rel, before, versions.folder_of(rel["folder"]))

    def use_version(self, body: dict) -> dict:
        try:
            upgrade.use_version(body.get("version") or None)
        except upgrade.UpgradeError as e:
            raise UserError(str(e)) from None
        running = self.runner.info.get("version") if self.runner.running() else None     # None: not Basalt
        v = versions.current()
        return {"version": settings.load()["basalt_version"], "label": v and v["label"],
                "restart_needed": bool(running and v and running != v["id"])}

    # ------------------------------------------------------------------ lqvoren self-update
    def _development_only(self) -> None:
        if not paths.DEVELOPMENT:
            raise UserError("Updating lqvoren from here is only in development checkouts", status=404)

    def self_update_status(self, refresh: bool = False) -> dict:
        self._development_only()
        r = selfupdate.status(refresh=refresh)
        r["engine_running"] = bool(self.runner.running())
        r["can_restart"] = bool(self._restart_fn)
        return r

    def self_update_apply(self) -> dict:
        self._development_only()
        try:
            job = self.jobs.start("self_update", "Update lqvoren", lambda j: selfupdate.apply(j))
        except RuntimeError as e:
            raise UserError(str(e)) from None
        return job.to_dict()

    def restart_lqvoren(self) -> dict:
        """Restart lqvoren itself. An engine that runs now is stopped with it and started again afterwards, with the
        same profile."""
        if not self._restart_fn:
            raise UserError("The current run mode does not support automatic restart. Please reopen lqvoren manually.")
        prof = self.runner.info.get("profile_id") if self.runner.running() else None
        try:
            if prof:
                write_json(RESUME_FILE, {"profile_id": prof, "at": time.time()})
            elif RESUME_FILE.exists():
                RESUME_FILE.unlink()
        except OSError:
            pass
        self._restart_fn()
        return {"ok": True, "restarting": True, "started": self.started, "resume": bool(prof)}

    def self_update_restart(self) -> dict:
        return self.restart_lqvoren()

    def resume_after_restart(self) -> None:
        """After a restart from the interface: start again the engine that ran before (once, and only right after)."""
        d = read_json(RESUME_FILE, None)
        try:
            RESUME_FILE.unlink()
        except OSError:
            pass
        if not isinstance(d, dict) or not d.get("profile_id") or time.time() - float(d.get("at") or 0) > 120:
            return

        def go():
            try:
                self.start({"profile_id": d["profile_id"]})
                self.runner.log.add("Started the engine again after the restart", src="launcher", level="info")
            except Exception as e:                       # noqa: BLE001 - shown in the log, the page shows the state
                self.runner.log.add(f"Could not start the engine again after the restart: {e}", src="launcher", level="warn")
        threading.Thread(target=go, daemon=True, name="resume").start()

    # ------------------------------------------------------------------ other inference engines (download and update)
    def _hardware(self) -> dict:
        g = gpu.query(max_age=30)
        first = (g.get("gpus") or [{}])[0] if g.get("ok") else {}
        return {"platform": sys.platform, "gpu": {"vendor": "nvidia", "name": first.get("name"), "driver": first.get("driver")} if first else {}}

    def _engine_plugin(self, pid: str):
        pl = self.plugins.plugins.get(pid)
        if not pl or pl.kind != "backend" or not pl.manifest.get("engine"):
            raise UserError("No plugin for this inference engine", status=404)
        return pl

    def engines(self) -> dict:
        """Every engine whose files the launcher can fetch: Basalt (its own upgrade assistant) and the engine plugins."""
        bs = versions.scan()
        running = self.runner.info.get("version") if self.runner.running() else None
        out = [{"id": "basalt", "name": "Basalt", "description": "For NVIDIA RTX 50 series cards: expert "
                                                                 "offloading runs large MoE models on a 16 GB card",
                "enabled": True, "builtin": True, "own_assistant": True, "installed": [{"folder": v["id"], "version": v["label"], "path": v["path"], "running": v["id"] == running} for v in bs]}]
        for pl in self.plugins.by_kind("backend", only_enabled=False):
            if pl.manifest.get("managed_by_kernel"):
                continue
            if not pl.manifest.get("engine"):                    # nothing to download (a service elsewhere): only the switch
                out.append({"id": pl.id, "name": pl.name, "description": pl.manifest.get("description", ""), "download": False,
                            "enabled": self.plugins.enabled(pl.id), "needs_consent": self.plugins.added(pl.id),
                            "builtin": bool(pl.manifest.get("builtin")), "network": pl.permissions.get("network") or [],
                            "installed": []})
                continue
            out.append({"download": True, "launch": bool(pl.manifest.get("launch")), "id": pl.id, "name": pl.name, "description": pl.manifest.get("description", ""), "enabled": self.plugins.enabled(pl.id),
                        "needs_consent": self.plugins.added(pl.id), "builtin": bool(pl.manifest.get("builtin")), "own_assistant": False, "homepage": pl.manifest.get("homepage"), "license": pl.manifest.get("license"),
                        "network": pl.permissions.get("network") or [], "installed": engines_mod.installed(pl.id),
                        "folder": str(engines_mod.engine_dir(pl.id))})
        return {"engines": out, "dir": str(engines_mod.ENGINES_DIR)}

    def engine_releases(self, pid: str, refresh: bool = False) -> dict:
        self._engine_plugin(pid)
        hit = self._engine_cache.get(pid)
        if hit and not refresh and time.time() - hit[0] < 600:
            data = hit[1]
        else:
            try:
                data = self.plugins.call(pid, "engine_releases", self._hardware())
            except plugins.PluginError as e:
                raise UserError(str(e)) from None
            except ValueError as e:
                raise UserError(str(e)) from None
            self._engine_cache[pid] = (time.time(), data)
        have = {i.get("folder"): i for i in engines_mod.installed(pid)}
        rels = []
        for r in data.get("releases") or []:
            r = dict(r, installed=r.get("version") in have)
            rels.append(r)
        newest = next((r for r in rels if not r.get("prerelease")), rels[0] if rels else None)
        latest_installed = bool(newest and newest["installed"])
        return {**data, "releases": rels, "installed": list(have.values()), "latest": newest and newest.get("tag"),
                "up_to_date": latest_installed if rels else None,
                "jobs": [j.to_dict() for j in sorted(self.jobs.items.values(), key=lambda j: j.started, reverse=True)
                         if j.kind == "engine" and (j.meta or {}).get("engine") == pid][:3]}

    def engine_install(self, pid: str, body: dict) -> dict:
        pl = self._engine_plugin(pid)
        if not self.plugins.enabled(pid):
            if self.plugins.added(pid):
                raise UserError(f'"{pl.name}" asks for new permissions after an update; allow them on the Plugins page first')
            raise UserError(f'Turn on "{pl.name}" on the Plugins page first')
        tag = str(body.get("tag", ""))
        hit = self._engine_cache.get(pid)
        rel = next((r for r in ((hit and hit[1].get("releases")) or []) if r.get("tag") == tag), None)
        if not rel:
            raise UserError("Refresh the version list before installing")
        ids = [str(i) for i in body.get("assets") or []]
        allowed = pl.permissions.get("network") or []
        by_id = {a.get("id"): a for a in rel.get("assets") or []}
        for i in ids:                         # downloads only from hosts the plugin declared (and https)
            for a in [by_id.get(i), *[by_id.get(n) for n in (by_id.get(i) or {}).get("requires") or []]]:
                u = urllib.parse.urlparse((a or {}).get("url") or "")
                if a and (u.scheme != "https" or not plugins._host_ok(u.hostname or "", allowed)):
                    raise UserError(f"This plugin doesn't declare that it can be downloaded from {u.hostname}")
        try:
            job = self.jobs.start("engine", f"Install {pl.name} {rel.get('version')}",
                                  lambda j: engines_mod.install(j, pid, rel, ids), meta={"engine": pid, "tag": tag})
        except RuntimeError as e:
            raise UserError(str(e)) from None
        return job.to_dict()

    def version_remove(self, vid: str) -> dict:
        """Delete one installed Basalt version folder. When the settings named it, they follow the newest again."""
        v = next((x for x in versions.scan() if x["id"] == vid), None)
        if not v:
            raise UserError("This version does not exist", status=404)
        folder = Path(v["path"])
        if folder.parent.resolve() not in (paths.BASALT_DIR.resolve(), paths.HOME.resolve()) or not folder.name.startswith("basalt-v"):
            raise UserError("This folder is not in Basalt's version directory, so it will not be deleted")
        if self.runner.running() and self.runner.info.get("version") == v["id"]:
            raise UserError("This version is running; stop it first")
        try:
            engines_mod.delete_tree(folder)
        except engines_mod.EngineError as e:
            raise UserError(str(e)) from None
        was_selected = settings.load()["basalt_version"] == v["id"] and not versions.get(v["id"])
        if was_selected:
            settings.save({"basalt_version": None})
        return {"ok": True, "was_selected": was_selected}

    def engine_remove(self, pid: str, folder: str) -> dict:
        self._engine_plugin(pid)
        try:
            engines_mod.remove(pid, folder)
        except engines_mod.EngineError as e:
            raise UserError(str(e)) from None
        return {"ok": True}

    # ------------------------------------------------------------------ plugins (client integrations)
    def server_info(self) -> dict | None:
        """What plugins may know about the service: address, model, context, vision, key. From the running server when
        there is one, else from the active profile (so a plugin can sync before the first start). None without a model."""
        st = self.link.snapshot().get("state") if self.link.target else None
        r = self.runner
        port = r.info.get("port") if r.running() else ((r.external or {}).get("port") if r.state == "external" else None)
        lan = bool(r.info.get("lan")) if r.running() else False
        prof0 = self.active_profile()
        if prof0 and self._is_service(prof0):                       # a service somewhere else: the model name is what it serves
            ext = prof0.get("external") or {}
            cfg = (prof0.get("engines") or {}).get(prof0.get("backend")) or {}
            names = r.info.get("model_names") if r.virtual or (r.running() and r.info.get("foreign")) else None
            model = (names or [None])[0] or ext.get("model") or cfg.get("alias") or (Path(cfg["model"]).stem if cfg.get("model") else None)
            port = port or (prof0.get("server") or {}).get("port", paths.DEFAULT_BASALT_PORT)
            lan = bool(prof0.get("lan"))
            if not model:
                return None
            key = netutil.ensure_key() if lan else None
            return {"model": model, "context": 32768, "vision": False, "port": port, "source": f"External service (profile \"{prof0['name']}\")",
                    "base_url": f"http://127.0.0.1:{port}/v1", "lan": lan, "needs_key": lan, "key": key,
                    "key_masked": netutil.mask(key) if key else None, "apis": ["chat_completions"], "max_output": None}
        if st and port and (st.get("models") or st.get("engine")):
            m = (st.get("models") or [{}])[0]
            eng = st.get("engine") or {}
            v = {"model": m.get("id") or eng.get("model"), "context": eng.get("max_context") or (m.get("meta") or {}).get("n_ctx"),
                 "vision": "image" in (((m.get("architecture") or {}).get("input_modalities")) or []), "port": port,
                 "source": "Running inference engine"}
        else:
            prof = self.active_profile()
            if not prof or not prof.get("models"):
                return None
            main = prof["models"][0]
            info = self._infos_for(prof).get(main["path"].replace("\\", "/").lower()) or {}
            mp = dict(prof.get("params") or {}, **(main.get("params") or {}))
            port = (prof.get("server") or {}).get("port", paths.DEFAULT_BASALT_PORT)
            lan = bool(prof.get("lan"))
            v = {"model": mp.get("alias") or info.get("name") or Path(main["path"]).stem, "context": int(mp.get("max-context") or 8192),
                 "vision": bool(info.get("has_vision")) and mp.get("vision", "off") != "off", "port": port,
                 "source": f"Profile \"{prof['name']}\" (engine not running)"}
        if not v["model"] or not v["context"]:
            return None
        key = netutil.ensure_key() if lan else None
        return dict(v, base_url=f"http://127.0.0.1:{v['port']}/v1", lan=lan, needs_key=lan, key=key,
                    key_masked=netutil.mask(key) if key else None,
                    apis=["chat_completions", "responses", "messages"], max_output=None)

    def _plugin(self, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except plugins.PluginError as e:
            raise UserError(str(e), status=e.status) from None

    def plugins_list(self) -> dict:
        srv = self.server_info()
        pub = None if not srv else {k: v for k, v in srv.items() if k != "key"}
        # the engines are part of the program (Settings -> Inference engines), not optional plugins
        engines = {pl.id for pl in self.plugins.plugins.values() if pl.kind == "backend" and pl.manifest.get("builtin")}
        listed = [p for p in self._plugin(self.plugins.listing, srv) if p.get("id") not in engines]
        return {"plugins": listed, "server": pub, "core": plugins.CORE_VERSION,
                "kinds": list(plugins.KINDS), "ready_kinds": list(plugins.READY_KINDS), "dir": str(paths.PLUGINS_DIR)}

    def plugin_enable(self, pid: str, body: dict) -> dict:
        # turning off the access plugin in use: close remote access first, while it can still take its forward back
        pl = self._access_plugin()
        if body.get("enabled") is False and pl and pl.id == pid and self.gateway.running("remote"):
            self.remote_close()
        return self._plugin(self.plugins.set_enabled, pid, body.get("enabled"), body.get("auto_sync"))

    def plugin_plan(self, pid: str) -> dict:
        return self._plugin(self.plugins.plan, pid, self.server_info())

    def plugin_apply(self, pid: str, body: dict) -> dict:
        return self._plugin(self.plugins.apply, pid, self.server_info(), body.get("plan_id"))

    def plugins_rescan(self) -> dict:
        """Pick up plugin folders that were added or deleted since the launcher started (no restart needed)."""
        added, removed = self.plugins.rescan()
        return {"added": added, "removed": removed, "dir": str(paths.PLUGINS_DIR)}

    def plugin_delete(self, pid: str) -> dict:
        """Delete a plugin the user added (it must be off)."""
        self._plugin(self.plugins.delete, pid)
        return {"ok": True}

    def plugin_remove(self, pid: str) -> dict:
        return self._plugin(self.plugins.remove, pid, self.server_info())

    # ------------------------------------------------------------------ misc
    def open_path(self, what: str) -> dict:
        targets = {"data": paths.DATA_DIR, "generated": paths.GENERATED_DIR, "runs": paths.RUNS_DIR,
                   "home": paths.HOME}
        if what.startswith("models:"):
            idx = int(what.split(":", 1)[1])
            dirs = settings.load()["models_dirs"]
            target = Path(dirs[idx]) if 0 <= idx < len(dirs) else None
        elif what == "plugins":
            paths.PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
            target = paths.PLUGINS_DIR
        elif what == "engines":
            engines_mod.ENGINES_DIR.mkdir(parents=True, exist_ok=True)
            target = engines_mod.ENGINES_DIR
        elif what == "engine-log":
            info = self.runner.info.get("models") or []
            cid = info[0].get("cache_id") if info else None
            target = Path.home() / ".cache" / "basalt" / cid if cid else None
        else:
            target = targets.get(what)
        if not target or not target.exists():
            raise UserError("This location does not exist")
        subprocess.Popen(["explorer", str(target)])
        return {"ok": True, "path": str(target)}

    def firewall_hint(self, port: int) -> dict:
        rule = f'netsh advfirewall firewall add rule name="lqvoren {port}" dir=in action=allow protocol=TCP localport={port} profile=private'
        return {"command": rule, "note": 'Run once in PowerShell as administrator (allows only the "Private" '
                                         'network).'}


def _status_text(st) -> str | None:
    """/v1/models gives {"value": "loaded"} (or a plain string in other servers)."""
    if isinstance(st, dict):
        st = st.get("value")
    return {"loaded": "Loaded", "loading": "Loading", "unloaded": "Not loaded", "failed": "Load failed", "parked": "Parked"}.get(st, st)


def _examples(local: str, base: str, model: str, keyed: bool) -> list[dict]:
    key = "<Your API key>" if keyed else "none"
    auth = f' \\\n  -H "Authorization: Bearer {key}"' if keyed else ""
    return [
        {"id": "openai-py", "title": "OpenAI SDK (Python)", "lang": "python", "code":
            f'from openai import OpenAI\n\nclient = OpenAI(base_url="{base}/v1", api_key="{key}")\nresp = '
            f'client.chat.completions.create(\n    model="{model}",\n    messages=[{{"role": "user", "content": '
            '"Hello"}],\n)\nprint(resp.choices[0].message.content)'},
        {"id": "curl", "title": "curl", "lang": "shell", "code":
            f"curl {base}/v1/chat/completions{auth} \\\n  -H \"Content-Type: application/json\" \\\n  -d '{{\"model\": \"{model}\", "
            "\"messages\": [{\"role\": \"user\", \"content\": \"Hello\"}]}'"},
        {"id": "lmstudio", "title": "LM Studio / OpenAI-compatible clients", "lang": "text", "code":
            f"Interface type: OpenAI Compatible\nBase URL: {base}/v1\nAPI key: {key}\nModel name: {model}"},
        {"id": "claude-code", "title": "Claude Code (Anthropic API)", "lang": "powershell", "code":
            f'$env:ANTHROPIC_BASE_URL = "{base}"\n$env:ANTHROPIC_AUTH_TOKEN = "{key}"\nclaude --model "{model}"'},
    ]
