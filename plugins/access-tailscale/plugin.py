"""Tailscale as the remote-access path (docs/network.md, "Remote access: Tailscale private network").

Only a private network is used. `tailscale serve` forwards https://<name>.<tailnet>.ts.net to the gateway's remote-only
entry (a loopback port the kernel opens); without HTTPS certificates the kernel binds that entry to the Tailscale
address instead. This plugin never enables Funnel, never logs the person in, never accepts terms for them, and when it
finds the forward made public (AllowFunnel) it reports `exposed`, which makes the kernel close remote access at once.

Interface (kind = access): support, setup_steps, status, open, endpoints, close, open_app.
"""
import json
import os
import shutil

STATE = "state"          # what this plugin set up: {"mode": "serve" | "ip", "port": n, "bind": ip}


def _exe(ctx):
    given = ctx.settings.get("exe")
    if given and os.path.exists(given):
        return given
    found = shutil.which("tailscale")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            p = os.path.join(base, "Tailscale", "tailscale.exe")
            if os.path.exists(p):
                return p
    return None


def _gui(ctx):
    """Tailscale's own window program (it sits next to the command line tool on Windows), or None."""
    exe = _exe(ctx)
    if not exe:
        return None
    p = os.path.join(os.path.dirname(exe), "tailscale-ipn.exe")
    return p if os.path.exists(p) else None


def open_app(ctx):
    """Bring up Tailscale's window so the person can sign in there. Signing in stays theirs."""
    gui = _gui(ctx)
    if not gui or not hasattr(ctx, "launch"):
        return {"opened": False, "reason": "Open Tailscale from the Start menu"}
    ctx.launch([gui])
    return {"opened": True}


def _run(ctx, args, timeout=20):
    exe = _exe(ctx)
    if not exe:
        raise ValueError("Tailscale not found: install it first (https://tailscale.com/download)")
    return ctx.run([exe] + args, timeout=timeout)


def _json(ctx, args):
    r = _run(ctx, args)
    if r["returncode"] != 0:
        raise ValueError((r["stderr"] or r["stdout"] or "tailscale error").strip()[:300])
    try:
        return json.loads(r["stdout"] or "{}")
    except ValueError:
        raise ValueError("Cannot parse tailscale output (version too old or too new?)") from None


def _serve_config(ctx):
    try:
        return _json(ctx, ["serve", "status", "--json"]) or {}
    except ValueError:
        return {}


def _exposed(cfg, port):
    """True when a funnel is open for a forward that points at our entry (or, without a known port, any funnel)."""
    funnel = cfg.get("AllowFunnel") or {}
    for hostport, on in funnel.items():
        if not on:
            continue
        if not port:
            return True
        handlers = ((cfg.get("Web") or {}).get(hostport) or {}).get("Handlers") or {}
        if any(f":{port}" in str(h.get("Proxy", "")) for h in handlers.values()):
            return True
    return False


def support(ctx, hw):
    if not _exe(ctx):
        return {"level": "no", "reason": "Tailscale is not installed", "alternatives": ["Install and log in to Tailscale first, "
                                                                           "then come back and enable it"]}
    return {"level": "best", "reason": "Tailscale is installed", "alternatives": []}


def status(ctx):
    out = {"installed": False, "running": False, "login_needed": False, "dns": None, "ips": [], "https": False,
           "serving": False, "exposed": False, "mode": None, "error": None, "app_name": "Tailscale",
           "download_url": "https://tailscale.com/download", "has_app": bool(_gui(ctx)) and hasattr(ctx, "launch")}
    if not _exe(ctx):
        return out
    out["installed"] = True
    try:
        st = _json(ctx, ["status", "--json"])
    except ValueError as e:
        out["error"] = str(e)
        return out
    state = st.get("BackendState")
    out["running"] = state == "Running"
    out["login_needed"] = state in ("NeedsLogin", "NoState", "NeedsMachineAuth")
    me = st.get("Self") or {}
    out["dns"] = (me.get("DNSName") or "").rstrip(".") or None
    out["ips"] = [ip for ip in (st.get("TailscaleIPs") or me.get("TailscaleIPs") or []) if "." in ip]
    out["https"] = bool(st.get("CertDomains"))
    mine = ctx.settings.get(STATE) or {}
    out["mode"] = mine.get("mode")
    if mine.get("mode") == "serve":
        cfg = _serve_config(ctx)
        out["serving"] = any(f":{mine.get('port')}" in str(h.get("Proxy", ""))
                             for web in (cfg.get("Web") or {}).values() for h in (web.get("Handlers") or {}).values())
        out["exposed"] = _exposed(cfg, mine.get("port"))
    elif mine.get("mode") == "ip":
        out["serving"] = True
    if not out["running"]:
        out["error"] = "Tailscale is not connected: devices outside cannot connect now" if mine else None
    return out


def setup_steps(ctx):
    st = status(ctx)
    return {"steps": [
        {"id": "install", "text": "Install Tailscale on this computer and sign in", "done": st["installed"] and st["running"],
         "url": "https://tailscale.com/download", "manual": True,
         "note": "lqvoren does not sign in for you or accept Tailscale's terms for you."},
        {"id": "https", "text": "Turn on MagicDNS and HTTPS certificates in the Tailscale admin console (optional)", "done": st["https"],
         "url": "https://login.tailscale.com/admin/dns", "manual": True,
         "note": "After enabling it, use https://computer-name.xxx.ts.net to access; the mobile app does not need "
                 "an exception for plaintext HTTP; if disabled, use the Tailscale address (http://100.x.y.z), and "
                 "traffic is still encrypted by Tailscale."},
        {"id": "devices", "text": "Install Tailscale on phones and laptops and sign in with the same account (or "
                                  "share this computer with a family account)", "done": False, "manual": True},
        {"id": "pair", "text": "Create a key for each device on the Remote access page", "done": False, "manual": True},
        {"id": "test", "text": 'Turn off home Wi-Fi, open the test address below on mobile data and look for '
                               '"Connection successful"', "done": False, "manual": True},
    ]}


def open(ctx, entry):
    st = status(ctx)
    if not st["installed"]:
        raise ValueError("Tailscale is not installed")
    if st["login_needed"] or not st["running"]:
        raise ValueError("Tailscale is not logged in or connected: log in within Tailscale first")
    port = int(entry["port"])
    if st["https"] and st["dns"]:
        r = _run(ctx, ["serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"])
        if r["returncode"] != 0:
            raise ValueError("tailscale serve failed: " + (r["stderr"] or r["stdout"]).strip()[:300])
        ctx.settings.set(STATE, {"mode": "serve", "port": port})
        after = status(ctx)
        if after["exposed"]:
            close(ctx)
            raise ValueError("This forwarding was exposed to the internet (Funnel) and has been revoked. Turn off "
                             "Funnel in Tailscale first.")
        return {"mode": "serve", "url": f"https://{st['dns']}"}
    if st["ips"]:
        ctx.settings.set(STATE, {"mode": "ip", "port": port, "bind": st["ips"][0]})
        return {"mode": "ip", "bind": st["ips"][0], "url": f"http://{st['ips'][0]}:{port}"}
    raise ValueError("Could not read this computer's Tailscale address")


def endpoints(ctx):
    mine = ctx.settings.get(STATE) or {}
    st = status(ctx)
    out = []
    if mine.get("mode") == "serve" and st["dns"]:
        out.append({"url": f"https://{st['dns']}", "tls": True, "stable": True, "note": "Tailscale domain (with a proper "
                                                                                        "certificate)"})
    if mine.get("mode") == "ip" and mine.get("bind"):
        out.append({"url": f"http://{mine['bind']}:{mine['port']}", "tls": False, "stable": True, "note": "Tailscale address (traffic encrypted)"})
    elif st["ips"] and mine.get("port") and mine.get("mode") == "serve":
        pass
    return {"endpoints": out}


def close(ctx):
    """Take back only what this plugin added; the person stays logged in."""
    mine = ctx.settings.get(STATE) or {}
    if mine.get("mode") == "serve":
        cfg = _serve_config(ctx)
        ours = any(f":{mine.get('port')}" in str(h.get("Proxy", ""))
                   for web in (cfg.get("Web") or {}).values() for h in (web.get("Handlers") or {}).values())
        if ours:
            _run(ctx, ["serve", "--https=443", "off"])
    ctx.settings.set(STATE, None)
    return {"closed": True}
