"""Ports, the API key file and LAN addresses."""
from __future__ import annotations

import ipaddress
import os
import re
import secrets
import socket
import subprocess

from . import paths

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KEY_FILE = paths.SECRETS_DIR / "api_key.txt"


# ---------------------------------------------------------------- ports

def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """True when nothing listens on `port`: a bind to the wildcard address (as 0.0.0.0 would need) and a connect to
    loopback both say so. Windows lets a bind succeed beside some listeners, so the connect is the real check."""
    for target in ("127.0.0.1",):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.12)   # a listener answers within a millisecond; Windows takes the whole timeout to refuse a closed port
            try:
                if s.connect_ex((target, port)) == 0:
                    return False
            except OSError:
                pass
    bind_host = "0.0.0.0" if host in ("0.0.0.0", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((bind_host, port))
        except OSError:
            return False
    return True

# the service type for LAN discovery (docs/network.md); the broadcast itself is not built yet
MDNS_SERVICE = "_lqvoren._tcp"


def find_free_port(start: int, host: str = "127.0.0.1", avoid=(8080,), limit: int = 200) -> int | None:
    for p in range(max(1024, start), min(65535, start + limit)):
        if p in avoid:
            continue
        if port_free(p, host):
            return p
    return None


def listener_pid(port: int) -> int | None:
    """The PID listening on a TCP port (netstat -ano), or None."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=5,
                             creationflags=NO_WINDOW, errors="replace").stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(f":{port}"):
            try:
                return int(parts[4])
            except ValueError:
                pass
    return None


def process_name(pid: int) -> str | None:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             timeout=5, creationflags=NO_WINDOW, errors="replace").stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.match(r'"([^"]+)"', out)
    return m.group(1) if m else None


# ---------------------------------------------------------------- API key

def read_key() -> str | None:
    try:
        k = KEY_FILE.read_text(encoding="utf-8").splitlines()[0].strip()
        return k or None
    except (OSError, IndexError):
        return None


def ensure_key() -> str:
    k = read_key()
    return k if k else new_key()


def new_key() -> str:
    paths.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    k = "sk-basalt-" + secrets.token_urlsafe(32)
    tmp = KEY_FILE.with_suffix(".tmp")
    tmp.write_text(k + "\n", encoding="utf-8")
    os.replace(tmp, KEY_FILE)
    return k


def mask(k: str | None) -> str | None:
    if not k:
        return None
    return k[:10] + "…" + k[-4:]


# ---------------------------------------------------------------- LAN

def lan_addresses() -> list[str]:
    """This machine's private IPv4 addresses, the one with the default route first."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))          # no packet is sent; picks the outgoing interface
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.is_private and not ip.is_loopback and not ip.is_link_local and a not in out:
            out.append(a)
    return out
