"""Who may use this computer's AI, and from where: the gateway's identity check, devices and pairing, the launcher's
/api/v1 for devices, and the remote door (docs/network.md). Part of the App (a mixin), kept apart from the rest of the
service layer because every line here is security-relevant and should be reviewable on its own.

Uses from the App: runner, gateway, devices, plugins, start(), stop(), active_profile(), _remote_checked.
"""
from __future__ import annotations

import hmac
import random
import time

from . import __version__, netutil, plugins, settings
from . import gateway as gateway_mod
from .errors import UserError


class AccessMixin:
    # ------------------------------------------------------------------ the gateway
    def _gw_authorize(self, headers, peer: str, remote: bool):
        """Who is calling. This machine is trusted on the main door; anyone else needs the API key (until device
        tokens replace it). A remote door trusts nobody by address. A caller that shows a valid token is that device,
        even on this machine (so a local client with its own token is counted as itself)."""
        got = (headers.get("Authorization") or "").removeprefix("Bearer ").strip() or (headers.get("x-api-key") or "").strip()
        via = "remote" if remote else ("local" if gateway_mod.is_loopback(peer) else "lan")
        dev = self.devices.verify(got, via, peer) if got else None
        if dev:
            return {"id": dev["id"], "name": dev["name"], "scopes": dev["scopes"]}
        # this machine is trusted by its address, but not a web page in its browser (another site, or a name that
        # rebinds to 127.0.0.1): such a request needs a token like any other caller
        if not remote and gateway_mod.is_loopback(peer) and gateway_mod.browser_safe(headers):
            return {"id": "local", "name": "This computer", "scopes": list(gateway_mod.SCOPES)}
        key = netutil.read_key()
        if not remote and key and got and hmac.compare_digest(got.encode(), key.encode()):     # the one LAN key of the first versions
            return {"id": "key", "name": "API key", "scopes": list(gateway_mod.SCOPES)}
        return None

    # ------------------------------------------------------------------ devices, pairing, the launcher's /api/v1 for devices
    def instance(self) -> dict:
        import socket as _s
        import uuid
        s = settings.load()
        if not s.get("instance_id"):
            s = settings.save({"instance_id": str(uuid.uuid4())})
        return {"id": s["instance_id"], "name": s.get("instance_name") or _s.gethostname(), "v": __version__, "api": 1}

    def endpoints(self) -> list[dict]:
        out = []
        port = self.gateway.port()
        prof = self.active_profile() or {}
        port = port or (prof.get("server") or {}).get("port")
        lan = bool(self.runner.info.get("lan")) if self.runner.running() else bool(prof.get("lan"))
        if port and lan:
            out += [{"url": f"http://{ip}:{port}", "kind": "lan", "tls": False, "stable": False, "note": "Same Wi-Fi / LAN"} for ip in netutil.lan_addresses()]
        out += self.remote_endpoints()
        return out

    def devices_list(self) -> dict:
        use = self.gateway.usage
        items = []
        for d in self.devices.list():
            u = use.get(d["id"]) or {}
            items.append(dict(d, session_requests=u.get("requests", 0), session_input=u.get("input", 0), session_output=u.get("output", 0)))
        return {"devices": items, "pairing": self.devices.pairing_state(), "notices": self.devices.notices[-5:],
                "remote_manage": bool(settings.load().get("remote_manage")), "instance": self.instance()}

    def device_create(self, body: dict) -> dict:
        try:
            dev, token = self.devices.create(body.get("name"), body.get("scopes"), body.get("expires_days"))
        except ValueError as e:
            raise UserError(str(e)) from None
        ep = self.endpoints()
        base = (ep[0]["url"] if ep else f"http://127.0.0.1:{self.gateway.port() or (self.active_profile() or {}).get('server', {}).get('port', 8080)}") + "/v1"
        return {"device": dev, "token": token, "base_url": base, "endpoints": ep,
                "env": {"OPENAI_BASE_URL": base, "OPENAI_API_KEY": token, "ANTHROPIC_BASE_URL": base.removesuffix("/v1"), "ANTHROPIC_API_KEY": token}}

    def device_update(self, did: str, body: dict) -> dict:
        try:
            kw = {}
            if "expires_days" in body:
                kw["expires_days"] = body["expires_days"]
            return self.devices.update(did, body.get("name"), body.get("scopes"), **kw)
        except KeyError:
            raise UserError("No such device", status=404) from None
        except ValueError as e:
            raise UserError(str(e)) from None

    def device_revoke(self, did: str) -> dict:
        if not self.devices.revoke(did):
            raise UserError("No such device", status=404)
        self.plugins.emit("device.revoked", {"id": did})
        return {"ok": True}

    def pairing_decide(self, rid: str, body: dict) -> dict:
        try:
            r = self.devices.decide(rid, bool(body.get("allow")), body.get("scopes"))
        except KeyError:
            raise UserError("This pairing request is no longer available", status=404) from None
        if r["state"] == "approved":
            self.plugins.emit("device.paired", {"id": r["device"]["id"], "name": r["device"]["name"]})
        return r

    def _gw_api(self, method: str, path: str, body: dict, who, peer: str, remote: bool):
        """The launcher's /api/v1/* as seen from the gateway (phones, laptops). Pairing needs no token; the rest does."""
        import re as _re
        if path == "/api/v1/ping" and method == "GET":
            return 200, dict(self.instance(), ok=True, pair=self.devices.pairing_state()["open"], auth="device")
        if path == "/api/v1/pair" and method == "POST":
            try:
                rid = self.devices.request_pair(str(body.get("code") or ""), str(body.get("name") or ""), peer, "remote" if remote else "lan")
            except ValueError as e:
                return 401 if "Invalid pairing code" in str(e) else 403, {"error": str(e)}
            return 202, {"request_id": rid, "message": 'Wait for the person on the computer to click "Allow"'}
        m = _re.fullmatch(r"/api/v1/pair/(r-[0-9a-f]+)", path)
        if m and method == "GET":
            try:
                return 200, self.devices.poll_pair(m.group(1))
            except KeyError:
                return 404, {"error": "This pairing request does not exist"}
        if not who:
            return 401, {"error": "Device token required"}
        scopes = who.get("scopes") or []
        if path == "/api/v1/endpoints" and method == "GET":
            return 200, dict(self.instance(), endpoints=self.endpoints())
        need = "monitor" if (path in ("/api/v1/status", "/api/v1/usage") and method == "GET") else "manage"
        if need not in scopes:
            return 403, {"error": f"This token doesn't have the '{need}' permission"}
        if need == "manage" and remote and not settings.load().get("remote_manage"):
            return 403, {"error": 'Remote access does not have the "Manage" permission (on the computer: the '
                                  'Remote access page, under Advanced)'}
        if path == "/api/v1/status":
            snap = self.runner.snapshot()
            return 200, {"state": snap["state"], "detail": snap["detail"], "models": (snap.get("info") or {}).get("model_names") or [],
                         "uptime_s": snap.get("uptime_s"), "percent": snap.get("percent"), "activity": snap.get("activity")}
        if path == "/api/v1/usage":
            return 200, {"usage": self.gateway.usage, "recent": [{k: r.get(k) for k in ("ts", "name", "path", "model", "status", "wall_s", "usage")} for r in self.gateway.recent(30)]}
        try:
            if path == "/api/v1/server/start" and method == "POST":
                return 200, self.start({})
            if path == "/api/v1/server/stop" and method == "POST":
                return 200, self.stop()
        except UserError as e:
            return e.status if hasattr(e, "status") else 409, {"error": str(e)}
        return 404, {"error": "No such endpoint"}

    def _close_engine_door(self) -> None:
        """The engine is going away (or another one is coming): close the local door and forget the engine. The remote
        door is open for as long as remote access is, and answers "engine is not running" meanwhile."""
        self.gateway.close("main")
        self.gateway.set_upstream(None)
        self._direct_upstream = False

    # ------------------------------------------------------------------ the remote door (docs/network.md)
    def _access_plugin(self):
        want = settings.load().get("remote_plugin")
        cands = self.plugins.by_kind("access")
        for p in cands:
            if not want or p.id == want:
                return p
        return None

    def remote_endpoints(self) -> list[dict]:
        if not self.gateway.running("remote"):
            return []
        pl = self._access_plugin()
        if not pl:
            return []
        try:
            return list((self.plugins.call(pl.id, "endpoints") or {}).get("endpoints", []))
        except plugins.PluginError:
            return []

    def remote_status(self) -> dict:
        pl = self._access_plugin()
        door = self.gateway.servers.get("remote")
        out = {"open": bool(door), "plugin": pl.id if pl else None, "plugin_name": pl.name if pl else None,
               "entry": {"host": door.server_address[0], "port": door.server_address[1]} if door else None, "manage": bool(settings.load().get("remote_manage"))}
        if pl:
            try:
                out["access"] = self.plugins.call(pl.id, "status")
                out["setup_steps"] = (self.plugins.call(pl.id, "setup_steps") or {}).get("steps", [])
                out["endpoints"] = self.remote_endpoints()
            except plugins.PluginError as e:
                out["error"] = str(e)
        return out

    def remote_open(self) -> dict:
        pl = self._access_plugin()
        if not pl:
            raise UserError("Remote access is not set up yet: set it up on the Remote access page first")
        st = self.plugins.call(pl.id, "status") or {}
        if st.get("exposed"):
            raise UserError("Detected that this channel was exposed to the internet; opening was refused. Turn off "
                            "Funnel in Tailscale first.")
        self.gateway.close("remote")                     # (opening again: our own door must not count as "port taken")
        port = self._remote_port(st.get("ips") or [])
        try:
            self.gateway.open("remote", "127.0.0.1", port, remote=True)
        except OSError as e:
            raise UserError(f"Can't open 127.0.0.1:{port}: {e}") from None
        entry = {"host": "127.0.0.1", "port": port}
        try:
            res = self.plugins.call(pl.id, "open", entry)
        except plugins.PluginError as e:
            self.gateway.close("remote")
            raise UserError(str(e)) from None
        if res.get("bind"):                              # no HTTPS names: the door itself listens on the private network's address
            try:
                self.gateway.open("remote", res["bind"], port, remote=True)
            except OSError as e:
                self.remote_close()
                raise UserError(f"Can't open {res['bind']}:{port}: {e}") from None
            entry = {"host": res["bind"], "port": port}
        self.plugins.emit("remote.opened", {"plugin": pl.id})
        return dict(self.remote_status(), result=res)

    def remote_app(self) -> dict:
        """Bring up the networking tool's own window (to sign in there), when the access plugin can."""
        pl = self._access_plugin()
        if not pl:
            raise UserError("Remote access is not set up yet: set it up on the Remote access page first")
        try:
            res = self.plugins.call(pl.id, "open_app", optional=True)
        except plugins.PluginError as e:
            raise UserError(str(e)) from None
        return res or {"opened": False}

    def _remote_port(self, ips: list) -> int:
        """The remote door's port: the one used before whenever it is free (a device's address then stays valid),
        else a new one, which is remembered."""
        free = lambda p: all(netutil.port_free(p, host) for host in ["127.0.0.1", *ips[:1]])
        port = settings.load().get("remote_port")
        if port and free(port):
            return port
        for _ in range(5):
            port = netutil.find_free_port(random.randint(40000, 50000), "127.0.0.1", avoid=()) or 0
            if port and free(port):
                break
        if port:
            settings.save({"remote_port": port})
        return port

    def remote_close(self) -> dict:
        pl = self._access_plugin()
        if pl:
            try:
                self.plugins.call(pl.id, "close")
            except plugins.PluginError as e:
                self.runner.log.add(f"Plugin error while disabling external access: {e}", src="launcher", level="warn")
        self.gateway.close("remote")
        self.plugins.emit("remote.closed", {})
        return self.remote_status()

    def _remote_guard(self) -> None:
        """While the remote door is open, ask the access plugin every half minute whether it is still private; if it was
        made public, close everything at once."""
        if not self.gateway.running("remote") or time.time() - self._remote_checked < 30:
            return
        self._remote_checked = time.time()
        pl = self._access_plugin()
        if not pl:
            return
        try:
            st = self.plugins.call(pl.id, "status") or {}
        except plugins.PluginError:
            return
        if st.get("exposed"):
            self.remote_close()
            self.plugins.emit("remote.exposed", {"plugin": pl.id})
            self.runner.log.add("The remote access channel was exposed to the internet; remote access has been "
                                "turned off immediately", src="launcher", level="error")

    def gateway_info(self) -> dict:
        """The gateway's state for the pages: doors, the engine behind it, recent requests (no bodies), usage per caller."""
        gw = self.gateway
        return {"enabled": self._use_gateway(), "running": gw.running(), "port": gw.port(),
                "engine_port": self.runner.info.get("engine_port") if gw.running() else None,
                "doors": {n: {"port": s.server_address[1], "host": s.server_address[0], "remote": s.remote} for n, s in gw.servers.items()},
                "recent": gw.recent(50), "usage": gw.usage}

    def _gw_resolve(self, name: str):
        """The stable alias "default" means whichever model this server runs first."""
        if name in ("default", "auto"):
            names = self.runner.info.get("model_names") or []
            return names[0] if names else None
        return None
