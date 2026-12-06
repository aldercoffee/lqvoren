"""Profiles: named sets of parameters, one JSON file each in data/profiles.

    {
      "id": "p-1a2b3c", "name": "Default", "description": "",
      "models": [{"path": "D:/Models/X.basalt", "params": {"kv": "fp8", "max-context": 8192}}],
      "params": {"temperature": 0.7},              # model options and engine flags shared by every model
      "server": {"port": 8080},                    # the "server" block
      "lan": false,                                # listen on 0.0.0.0 with the launcher's API key
      "extra": {},                                 # other engine flags, as in a config file
      "baseline": {"max-context": 131072},         # this profile's own default values (what "restore defaults" goes back
                                                   # to); null = none, then the plain Basalt defaults
      "builtin": false,                            # the default profile: it cannot be deleted
      "created": 0, "updated": 0
    }
Per-model keys (params.per_model) live in models[i].params; the first model is the main one. A profile holds how to
start, not what with: the Basalt version is the setting "basalt_version", the same for every profile.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path

from . import params as P, versions
from . import paths
from .jsonstore import read_json, write_json

_lock = threading.RLock()
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _file(pid: str) -> Path:
    if not ID_RE.match(pid):
        raise ValueError("Invalid profile id")
    return paths.PROFILES_DIR / f"{pid}.json"


def new_id() -> str:
    return "p-" + secrets.token_hex(3)


def blank(name: str = "New profile") -> dict:
    now = int(time.time())
    return {"id": new_id(), "name": name, "description": "", "models": [], "params": {},
            "server": {"port": paths.DEFAULT_BASALT_PORT}, "lan": False, "extra": {}, "baseline": None,
            "backend": "basalt", "external": None, "engines": {}, "builtin": False,
            "created": now, "updated": now}


def _merge_same(models: list) -> list:
    """One entry per model file: Basalt refuses the same file twice (they would share a cache folder). The first entry
    stays, so the main model stays the main one, and takes from the later ones the settings it does not have itself."""
    out, at = [], {}
    for m in models:
        if not isinstance(m, dict) or not m.get("path"):
            out.append(m)
            continue
        key = str(m["path"]).replace("\\", "/").lower()
        if key in at:
            first = out[at[key]]
            first["params"] = dict(m.get("params") or {}, **(first.get("params") or {}))
        else:
            at[key] = len(out)
            out.append(dict(m))
    return out


def _healed(d: dict) -> dict:
    """A profile read from disk, without the double entries an earlier version could save."""
    if isinstance(d.get("models"), list):
        d["models"] = _merge_same(d["models"])
    return d


def normalize(prof: dict) -> dict:
    """Fill missing keys, drop unknown ones, keep values as given (the generator checks them)."""
    if not isinstance(prof, dict):
        raise ValueError("Profile must be a JSON object")
    b = blank()
    out = {k: copy.deepcopy(prof.get(k, b[k])) for k in b}
    out["id"] = prof.get("id") or b["id"]
    if not ID_RE.match(out["id"]):
        raise ValueError("Invalid profile id")
    out["name"] = str(out["name"] or "Unnamed profile").strip()[:60]
    out["description"] = str(out["description"] or "")[:500]
    if not isinstance(out["models"], list):
        raise ValueError("models must be a list")
    models = []
    for m in out["models"]:
        if isinstance(m, str):
            m = {"path": m}
        if not isinstance(m, dict) or not isinstance(m.get("path"), str):
            raise ValueError("Each model must have a path")
        mp = m.get("params") or {}
        if not isinstance(mp, dict):
            raise ValueError("Model parameters must be an object")
        models.append({"path": m["path"].replace("\\", "/"), "params": mp})
    out["models"] = _merge_same(models)
    for k in ("params", "server", "extra"):
        if not isinstance(out[k], dict):
            raise ValueError(f"{k} must be an object")
    out["lan"] = bool(out["lan"])
    out["builtin"] = bool(out["builtin"])
    if not isinstance(out["backend"], str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", out["backend"] or ""):
        out["backend"] = "basalt"
    if out["external"] is not None:
        if not isinstance(out["external"], dict):
            raise ValueError("external must be an object")
        out["external"] = {k: str(v).strip() for k, v in out["external"].items() if k in ("url", "key", "model") and v is not None}
    if not isinstance(out["engines"], dict) or not all(isinstance(v, dict) for v in out["engines"].values()):
        raise ValueError("engines must be an object")
    if out["baseline"] is not None and not isinstance(out["baseline"], dict):
        raise ValueError("baseline must be an object")
    # a per-model key given at profile level moves to every model; a server key given anywhere moves to server
    for key in list(out["params"]):
        d = P.BY_KEY.get(key)
        if d and d["where"] == "server":
            out["server"].setdefault(key, out["params"].pop(key))
        elif d and d.get("per_model"):
            v = out["params"].pop(key)
            for m in out["models"]:
                m["params"].setdefault(key, v)
    return out


def _canon(v):
    """Copy a value without what cannot change a start: no None, no "", no empty object, whole floats as ints."""
    if isinstance(v, dict):
        out = {}
        for k, val in v.items():
            c = _canon(val)
            if c is None or c == "" or c == {}:
                continue
            out[k] = c
        return out
    if isinstance(v, list):
        return [_canon(x) for x in v]
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


# launch_key and _canon: drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude
def launch_key(prof: dict) -> str:
    """Fingerprint of what decides how the server is started: same key, same start."""
    p = normalize(dict(prof))                      # never touch the caller's dict
    backend = p["backend"]
    if backend == "basalt":
        part = {k: p[k] for k in ("backend", "models", "params", "server", "lan", "extra")}
    else:
        engines = p.get("engines") or {}
        engine = engines[backend] if backend in engines else p.get("external")
        part = {"backend": backend, "server": p["server"], "lan": p["lan"], "engine": engine}
    blob = json.dumps(_canon(part), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def list_all() -> list[dict]:
    with _lock:
        out = []
        for f in sorted(paths.PROFILES_DIR.glob("*.json")):
            d = read_json(f)
            if isinstance(d, dict) and d.get("id") == f.stem:
                out.append(_healed(d))
        out.sort(key=lambda d: (not d.get("builtin"), d.get("created", 0), d.get("name", "")))
        return out


def get(pid: str) -> dict | None:
    with _lock:
        d = read_json(_file(pid))
        return _healed(d) if isinstance(d, dict) else None


def save(prof: dict) -> dict:
    with _lock:
        prof = normalize(prof)
        raw = read_json(_file(prof["id"]), None, strict=True)    # can't be read right now: refuse, don't guess "new"
        old = _healed(raw) if isinstance(raw, dict) else None
        if old:
            prof["created"] = old.get("created", prof["created"])
            prof["builtin"] = bool(old.get("builtin"))        # an edit cannot give or take it
            if prof["builtin"]:
                prof["name"] = old.get("name", prof["name"])  # nor rename it: its name is the translated one
        prof["updated"] = int(time.time())
        write_json(_file(prof["id"]), prof)
        return prof


def create(prof: dict | None = None, name: str | None = None, builtin: bool = False) -> dict:
    p = normalize(dict(prof or {}, id=new_id()))
    p["builtin"] = builtin                          # a copy or an import is the user's own
    if name:
        p["name"] = name
    p["created"] = time.time_ns() // 1000          # keeps creation order within one second
    return save(p)


def delete(pid: str) -> None:
    with _lock:
        f = _file(pid)
        if (get(pid) or {}).get("builtin"):
            raise ValueError("The Default profile cannot be deleted")
        if f.exists():
            f.unlink()


def duplicate(pid: str) -> dict:
    src = get(pid)
    if not src:
        raise KeyError(pid)
    return create(src, name=src.get("name", "Profile") + " copy")


def import_profile(data: dict) -> dict:
    """An exported profile (or a list of them) becomes new profiles with fresh ids."""
    if isinstance(data, dict) and data.get("kind") == "lqvoren-profiles":
        items = data.get("profiles") or []
    elif isinstance(data, list):
        items = data
    else:
        items = [data]
    made = [create(it) for it in items if isinstance(it, dict)]
    if not made:
        raise ValueError("No profiles available to import")
    return {"imported": made}


def export(pids: list[str] | None = None) -> dict:
    items = [p for p in list_all() if not pids or p["id"] in pids]
    return {"kind": "lqvoren-profiles", "format": 1, "exported": int(time.time()), "profiles": items}


# The one profile lqvoren makes itself. It cannot be deleted; every other profile is the user's own. Its name and
# description are the only ones the interface translates.
DEFAULT_NAME = "Default"
DEFAULT_DESCRIPTION = "The profile lqvoren starts with"
# what lqvoren stored while its own source language was Chinese
OLD_NAME = "默认"


def _kv_for(model_info: dict | None) -> str | None:
    if not model_info:
        return None
    from . import archs
    kv = archs.of(model_info)["kv"]
    return "fp8" if "fp8" in kv else ("int8" if "int8" in kv else None)


def assign_baselines(models: list[dict]) -> int:
    """Give the default profile, when it has no baseline yet, its own: the cache format its model takes. Values are not
    touched, only what "restore defaults" will go back to. Returns how many profiles got one."""
    by_path = {str(m.get("path", "")).replace("\\", "/").lower(): m for m in models}
    n = 0
    with _lock:
        for p in list_all():
            if p.get("baseline") is not None or not p.get("builtin"):
                continue
            main = (p.get("models") or [{}])[0]
            kv = _kv_for(by_path.get(str(main.get("path", "")).replace("\\", "/").lower()))
            p["baseline"] = {"kv": kv} if kv else {}
            write_json(_file(p["id"]), p)           # `updated` stays as it was: nothing the person did
            n += 1
    return n


def ensure_builtin() -> None:
    """Profiles saved before the default one was marked: the one named Default (else the oldest) becomes it."""
    with _lock:
        allp = list_all()
        for p in allp:                  # made by a Chinese-language lqvoren: the stored names are data, rename them
            if p.get("builtin") and p.get("name") == OLD_NAME:
                p["name"] = DEFAULT_NAME
                write_json(_file(p["id"]), p)
        if not allp or any(p.get("builtin") for p in allp):
            return
        p = next((x for x in allp if x.get("name") in (DEFAULT_NAME, OLD_NAME)), allp[0])
        p["builtin"] = True
        p["name"] = DEFAULT_NAME if p.get("name") == OLD_NAME else p.get("name")
        write_json(_file(p["id"]), p)


def take_versions(active_id: str | None) -> str | None:
    """Profiles saved before the Basalt version became one setting each had a "version". Remove it from every file and
    return the one the active profile had (None: it followed the newest)."""
    with _lock:
        allp = list_all()
        active = next((p for p in allp if p["id"] == active_id), allp[0] if allp else None)
        had = (active or {}).get("version")
        for p in allp:
            if "version" in p:
                del p["version"]
                write_json(_file(p["id"]), p)
        return had


def seed_defaults(models: list[dict], version_id: str | None) -> list[dict]:
    """First run: the default profile, from the engine's own basalt_config.json when it has one (its port and first
    model), else the first model with kv fp8 when it takes it. Does nothing once any profile exists."""
    with _lock:
        if list_all():
            return []
        old = read_json(versions.folder_of(version_id) / "basalt_config.json") if version_id else None
        main = None
        if isinstance(old, dict) and old.get("models"):
            e = old["models"][0]
            main = {"path": str(e.get("model", "")).replace("\\", "/"),
                    "params": {k: v for k, v in e.items() if k not in ("model",)}}
            port = (old.get("server") or {}).get("port", paths.DEFAULT_BASALT_PORT)
        else:
            port = paths.DEFAULT_BASALT_PORT
        usable = [m for m in models if not m.get("error")]
        if not main and usable:
            m = usable[0]
            from . import archs
            a = archs.of(m)
            kv = "fp8" if "fp8" in a["kv"] else ("int8" if "int8" in a["kv"] else None)
            main = {"path": m["path"], "params": {"kv": kv} if kv else {}}
        base = {"server": {"port": port}, "models": [main] if main else []}
        return [create(dict(base, name=DEFAULT_NAME, description=DEFAULT_DESCRIPTION,
                            baseline=dict(main["params"]) if main else {}), builtin=True)]
