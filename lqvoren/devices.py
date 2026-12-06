"""Devices and access tokens (docs/network.md, "Devices and pairing").

A device is a caller of the gateway: a phone, a laptop, a script, a client plugin. Each has its own token; only the
SHA-256 of a token is stored, the token itself is shown once, when it is made. Scopes: chat < monitor < manage.

Pairing: the person opens "add device" on this computer (a code, valid for minutes, usable once); the device sends the
code and its name; the person on this computer presses "allow"; the device then collects its token once.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from . import paths
from .jsonstore import CachedJson

FILE = paths.DATA_DIR / "devices.json"
SCOPES = ("chat", "monitor", "manage")
PAIR_MINUTES = 5
TOKEN_PREFIX = "bsk_"
_lock = threading.RLock()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_days(days):
    """Days until a token expires: None (never) or a positive number up to ten years."""
    if days in (None, "", 0):
        return None
    if isinstance(days, bool) or not isinstance(days, (int, float)) or not 0 < days <= 3650:
        raise ValueError("Expiry should be a number of days between 1 and 3650, or empty for never")
    return float(days)


def clean_scopes(scopes) -> list[str]:
    s = [x for x in (scopes or ["chat"]) if x in SCOPES]
    if not s:
        raise ValueError("At least one permission is required (chat / monitor / manage)")
    top = max(SCOPES.index(x) for x in s)
    return list(SCOPES[:top + 1])                       # a higher scope includes the lower ones


class Devices:
    def __init__(self, file=None):
        self.file = file or FILE
        self._store = CachedJson(lambda: self.file, lambda: {"devices": []})    # read on every request: kept in memory
        self._touched: dict[str, float] = {}
        self._via: dict[str, tuple] = {}
        self._dirty = False
        self._flushed = 0.0
        self.pairing: dict | None = None               # {"code", "until"} while "add device" is open
        self.pending: dict[str, dict] = {}              # request id -> {"name","ip","via","t","state","token"}
        self.notices: list[dict] = []                   # things the person should see (a first remote connection)

    # ------------------------------------------------------------------ storage
    @staticmethod
    def _devices_of(d) -> list[dict]:
        devs = d.get("devices", []) if isinstance(d, dict) else []
        return [x for x in devs if isinstance(x, dict) and isinstance(x.get("id"), str) and isinstance(x.get("hash"), str)]

    def _read(self) -> list[dict]:
        """A copy of the devices, for reading."""
        return self._devices_of(self._store.get())

    def _change(self, fn) -> None:
        """Read the file (refusing to go on when it cannot be read: writing then would drop every device), let
        fn(devices) change the list in place, write it."""
        def edit(d):
            devs = self._devices_of(d)
            fn(devs)
            return {"devices": devs}
        self._store.update(edit)

    def list(self) -> list[dict]:
        with _lock:
            return [{k: v for k, v in d.items() if k != "hash"} for d in self._read()]

    # ------------------------------------------------------------------ tokens
    def create(self, name: str, scopes=None, expires_days: float | None = None, via: str = "token") -> tuple[dict, str]:
        name = (name or "").strip()[:60] if isinstance(name, str) or name is None else str(name)[:60]
        expires_days = clean_days(expires_days)
        if not name:
            raise ValueError("Give this token a name")
        token = TOKEN_PREFIX + secrets.token_urlsafe(30)
        now = time.time()
        dev = {"id": "d-" + secrets.token_hex(4), "name": name, "scopes": clean_scopes(scopes), "created": now,
               "expires": (now + expires_days * 86400) if expires_days else None, "last_used": None, "last_via": None,
               "last_ip": None, "requests": 0, "remote_seen": False, "kind": via, "hash": _hash(token)}
        with _lock:
            self._change(lambda devs: devs.append(dev))
        return {k: v for k, v in dev.items() if k != "hash"}, token

    def verify(self, token: str, via: str = "local", ip: str | None = None) -> dict | None:
        """The device a token belongs to (not revoked, not expired), or None. Remembers when and how it was used."""
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        h = _hash(token)
        now = time.time()
        with _lock:
            for d in self._devices_of(self._store.peek()):         # no copy: read on every request, never changed here
                if hmac.compare_digest(d["hash"], h):
                    if d.get("expires") and d["expires"] < now:
                        return None
                    self._remember(d["id"], via, ip, now)
                    return {k: v for k, v in d.items() if k != "hash"}
        return None

    def _remember(self, did: str, via: str, ip: str | None, now: float) -> None:
        """Usage is kept in memory and written at most every ten seconds (a request must not cost a disk write)."""
        self._touched[did] = now
        self._dirty = True
        first = self._via.get(did) is None
        self._via[did] = (via, ip)
        if via == "remote":
            self._maybe_notice(did)
        if first or now - self._flushed > 10:
            self.flush()

    def _maybe_notice(self, did: str) -> None:
        seen = [d for d in self._read() if d["id"] == did and not d.get("remote_seen")]
        if not seen:
            return
        name = seen[0]["name"]

        def mark(devs):
            for d in devs:
                if d["id"] == did:
                    d["remote_seen"] = True
        try:
            self._change(mark)
        except OSError:
            return                                        # told next time
        self.notices.append({"t": time.time(), "device": name, "id": did,
                             "text": f"\"{name}\" connected to this computer over an external network (private "
                                     "network) for the first time"})
        del self.notices[:-20]

    def flush(self) -> None:
        with _lock:
            if not self._dirty:
                return
            via = self._via

            def touch(devs):
                for d in devs:
                    t = self._touched.get(d["id"])
                    if t:
                        d["last_used"] = t
                        d["last_via"], d["last_ip"] = via.get(d["id"], (d.get("last_via"), d.get("last_ip")))
            self._flushed = time.time()                    # also after a failure: not again on every request
            try:
                self._change(touch)
            except OSError:
                return                                    # kept in memory; written next time
            self._dirty = False

    def update(self, did: str, name: str | None = None, scopes=None, expires_days=...) -> dict:
        new_scopes = clean_scopes(scopes) if scopes is not None else None
        if expires_days is not ...:
            expires_days = clean_days(expires_days)
        if name is not None and not isinstance(name, str):
            name = str(name)
        found: list[dict] = []

        def edit(devs):
            for d in devs:
                if d["id"] == did:
                    if name is not None:
                        d["name"] = name.strip()[:60] or d["name"]
                    if new_scopes is not None:
                        d["scopes"] = new_scopes
                    if expires_days is not ...:
                        d["expires"] = (time.time() + expires_days * 86400) if expires_days else None
                    found.append({k: v for k, v in d.items() if k != "hash"})
        with _lock:
            if not any(d["id"] == did for d in self._read()):
                raise KeyError(did)
            self._change(edit)
        if not found:
            raise KeyError(did)
        return found[0]

    def revoke(self, did: str) -> bool:
        with _lock:
            if not any(d["id"] == did for d in self._read()):
                return False
            self._change(lambda devs: devs.__setitem__(slice(None), [d for d in devs if d["id"] != did]))
            return True

    # ------------------------------------------------------------------ pairing
    def open_pairing(self, minutes: float = PAIR_MINUTES) -> dict:
        code = "".join(secrets.choice("0123456789") for _ in range(8))
        self.pairing = {"code": code, "until": time.time() + minutes * 60, "tries": 0}
        return {"code": code, "until": self.pairing["until"]}

    def close_pairing(self) -> None:
        self.pairing = None

    def _prune(self) -> None:
        """Pairing requests older than ten minutes go, with a token never collected: it is not kept in memory."""
        now = time.time()
        for k in [k for k, v in self.pending.items() if now - v["t"] > 600]:
            del self.pending[k]

    def pairing_state(self) -> dict:
        self._prune()
        p = self.pairing
        if p and p["until"] < time.time():
            self.pairing = p = None
        return {"open": bool(p), "code": p["code"] if p else None, "until": p["until"] if p else None,
                "pending": [dict(v, id=k, token=None) for k, v in self.pending.items() if v["state"] == "waiting"]}

    def request_pair(self, code: str, name: str, ip: str, via: str) -> str:
        """A device sends the code; the request waits for "allow". Raises ValueError with a reason that is safe to show."""
        p = self.pairing
        if not p or p["until"] < time.time():
            raise ValueError("This computer is not currently adding devices")
        p["tries"] += 1
        if p["tries"] > 10:
            self.pairing = None
            raise ValueError("Too many incorrect pairing code attempts; closed. Reopen it on the computer")
        if not hmac.compare_digest(str(code or ""), p["code"]):
            raise ValueError("Invalid pairing code")
        self.pairing = None                              # a code works once
        rid = "r-" + secrets.token_hex(6)
        self.pending[rid] = {"name": (name or "Unnamed device").strip()[:60], "ip": ip, "via": via, "t": time.time(), "state": "waiting", "token": None}
        self._prune()
        return rid

    def decide(self, rid: str, allow: bool, scopes=None) -> dict:
        r = self.pending.get(rid)
        if not r or r["state"] != "waiting":
            raise KeyError(rid)
        if not allow:
            r["state"] = "denied"
            return {"state": "denied"}
        dev, token = self.create(r["name"], scopes or ["chat"], None, via="pair")
        r.update(state="approved", token=token, device=dev["id"])
        return {"state": "approved", "device": dev}

    def poll_pair(self, rid: str) -> dict:
        """What the device asks for: waiting / denied / approved (the token once, then it is gone)."""
        self._prune()
        r = self.pending.get(rid)
        if not r:
            raise KeyError(rid)
        out = {"state": r["state"]}
        if r["state"] == "approved" and r.get("token"):
            out["token"] = r["token"]
            r["token"] = None
            r["state"] = "delivered"
        return out
