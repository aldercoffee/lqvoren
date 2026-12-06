"""Diagnostics: one block of text a person can paste into an issue — system, card, driver, Basalt and launcher versions, the
current profile, the environment check and the recent errors — with the user name, home folder, keys, tokens and LAN
addresses taken out (redact). Nothing here is sent anywhere; the page shows it and the person copies it.
The report is English whatever the interface language is, like every message the backend writes."""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import sys
import time
from pathlib import Path

from . import __version__

_TOKEN_RES = [
    (re.compile(r"hf_[A-Za-z0-9]{8,}"), "hf_<token>"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "<api-key>"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-~+/=]{8,}"), r"\1 <token>"),
    (re.compile(r"""(?i)\b(api[-_ ]?key|token|secret|password)(["']?\s*[:=]\s*["']?)[^\s"',}]{6,}"""), r"\1\2<hidden>"),
]
_LAN_IP = re.compile(r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|169\.254(?:\.\d{1,3}){2})\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_USERS_DIR = re.compile(r"(?i)([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\s\"']+")
_HOME_DIR = re.compile(r"(?i)(/home/|/Users/)[^/\s\"']+")


def redact(text: str, home: str | None = None, user: str | None = None, secrets=()) -> str:
    """Take personal things out of `text`: the home folder and user name, the secrets given, token-like strings, e-mail
    addresses and private network addresses (127.0.0.1 stays: it says nothing about the person)."""
    for s in sorted({x for x in secrets if x and len(x) >= 6}, key=len, reverse=True):
        text = text.replace(s, "<hidden>")
    if home:
        for variant in {home, home.replace("\\", "/"), home.replace("/", "\\")}:
            text = re.sub(re.escape(variant), "%USERPROFILE%", text, flags=re.I)
    text = _USERS_DIR.sub(r"\1<user>", text)
    text = _HOME_DIR.sub(r"\1<user>", text)
    if user and len(user) >= 3:
        text = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])", "<user>", text)
    for rx, rep in _TOKEN_RES:
        text = rx.sub(rep, text)
    text = _EMAIL.sub("<email>", text)
    return _LAN_IP.sub("<lan-ip>", text)


def _user() -> str | None:
    try:
        return getpass.getuser()
    except Exception:                                   # noqa: BLE001
        return os.environ.get("USERNAME") or os.environ.get("USER")


def _line(label: str, value) -> str:
    return f"- {label}: {value}"


def _mib(m) -> str:
    return "—" if m is None else (f"{m / 1024:.1f} GiB" if m >= 1024 else f"{m:.0f} MiB")


def _drive(path: str | None) -> str:
    if not path:
        return "—"
    return Path(path).anchor or "—"


def build(app) -> str:
    """The report for the running launcher `app`."""
    from . import gpu, sysmem, versions, netutil, hub, settings  # noqa: PLC0415 (late: keeps the module importable alone)
    out = ["# lqvoren diagnostics", f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')} (local time)", ""]
    secrets = [netutil.read_key(), hub.read_token()]

    out += ["## System", _line("lqvoren", f"{__version__} (Python {platform.python_version()})"),
            _line("OS", f"{platform.system()} {platform.release()} {platform.version()} {platform.machine()}")]
    g = gpu.query()
    cards = g.get("gpus") or []
    for card in cards:
        label = f"GPU {card.get('index')}" if len(cards) > 1 else "GPU"
        out.append(_line(label, f"{card['name']} · driver {card['driver']} · compute capability {card.get('compute_cap') or '—'} · "
                                f"VRAM {_mib(card['mem_total_mib'])} ({_mib(card['mem_used_mib'])} used)"))
        try:
            sup = gpu.support(g, cards=[card.get("index")])
            out.append(_line(f"{label} support", f"{sup['level']} / {sup.get('code')}"))
        except Exception as e:                           # noqa: BLE001
            out.append(_line(f"{label} support", f"error: {e}"))
    if not cards:
        out.append(_line("GPU", f"not detected ({g.get('error')})"))
    ram = sysmem.memory()
    if ram:
        out.append(_line("RAM", f"{_mib(ram['total_mib'])} total, {_mib(ram['avail_mib'])} free; "
                                f"can still be allocated {_mib(ram.get('commit_avail_mib'))}"))
    dirs = settings.load().get("models_dirs") or []
    for d in dirs[:3]:
        disk = sysmem.disk(d)
        if disk:
            out.append(_line(f"Model drive {_drive(d)}", f"{_mib(disk['free_mib'])} free of {_mib(disk['total_mib'])}"))
    out.append("")

    prof = app.active_profile() or {}
    v = versions.current()
    chosen = settings.load()["basalt_version"]
    out += ["## Basalt and profile", _line("Basalt version", v["label"] if v else
                                           f"{chosen} (not installed)" if chosen else "none installed")]
    if prof:
        out.append(_line("Profile", prof.get("name")))
        for m in prof.get("models") or []:
            out.append(_line("Model pack", Path(m.get("path", "")).name or "—"))
        srv = {k: x for k, x in (prof.get("server") or {}).items() if k != "key"}
        out.append(_line("Port / LAN", f"{srv.get('port', 'default')} / {'on' if prof.get('lan') else 'off'}"))
        params = dict(prof.get("params") or {})
        for m in prof.get("models") or []:
            params.update(m.get("params") or {})
        if params:
            out.append(_line("Parameters", json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)))
    out.append("")

    try:
        env = app.env()
        mark = {"ok": "OK", "warn": "WARN", "fail": "FAIL", "info": "INFO"}
        out.append("## Environment check")
        for it in env["items"]:
            detail = str(it.get("detail") or "").splitlines()[0][:200] if it.get("detail") else ""
            out.append(f"- [{mark.get(it['status'], it['status'])}] {it['label']}" + (f": {detail}" if detail else ""))
        out.append("")
    except Exception as e:                               # noqa: BLE001
        out += ["## Environment check", f"- could not read: {e}", ""]

    st = app.runner.snapshot()
    out += ["## Engine", _line("State", st.get("state"))]
    if st.get("detail"):
        out.append(_line("Detail", st["detail"]))
    if st.get("exit_code") is not None:
        out.append(_line("Exit code", st["exit_code"]))
    if st.get("error"):
        out.append(_line("Error", st["error"].get("message")))
    lines = app.runner.log.since(0, 2000)
    bad = [x for x in lines if x["level"] in ("error", "warn")][-40:]
    if bad:
        out += ["", "### Recent warnings and errors"] + [f"[{x['level']}] {x['text'][:400]}" for x in bad]
    tail = lines[-15:]
    if tail:
        out += ["", "### Last 15 log lines"] + [x["text"][:400] for x in tail]
    return redact("\n".join(out), home=str(Path.home()), user=_user(), secrets=secrets) + "\n"
