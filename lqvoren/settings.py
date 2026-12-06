"""The launcher's own settings (data/settings.json).

Read on nearly every request (the gateway, the plugins), so the file is kept in memory and read again only when it
changed on disk. A file that cannot be read right now is never overwritten (jsonstore)."""
from __future__ import annotations

import copy
import re

from . import paths
from .jsonstore import CachedJson, UnreadableFile

FILE = paths.DATA_DIR / "settings.json"
DEFAULTS = {
    "models_dirs": [str(paths.DEFAULT_MODELS_DIR)],   # folders scanned for .basalt files
    "launcher_port": 8770,
    "active_profile": None,
    "basalt_version": None,                             # the version folder every profile starts; None: the newest installed
    "seed_color": "#5B5BD6",
    "scheme_variant": "vibrant",                        # vibrant (primary keeps the seed hue) | expressive
    "theme": "system",                                  # system | light | dark
    "auto_port": True,                                  # pick a free port when the profile's is taken
    "instance_id": None,                                # this launcher's fixed id (made on first use)
    "instance_name": None,                              # the name phones show; default: the computer name
    "remote_manage": False,                             # may a device start/stop and switch over the remote door? (off)
    "remote_plugin": None,                              # which access plugin opens the remote door
    "remote_port": None,                                # the remote door's port, chosen once so a device's address stays valid
    "direct_mode": False,                               # True: the engine listens on the public port itself (no gateway)
    "open_webui_on_ready": False,
    "comfyui_url": "http://127.0.0.1:8188",
    # reference API prices per million tokens (local use costs nothing; this is what an API would have charged)
    "prices": {"input": 0.0, "output": 0.0, "cache_write": None, "cache_hit": None, "currency": "$"},
    "kwh_price": 0.30,
    "power_currency": "€",
    "language": "auto",                                 # interface language: auto (the browser's) | en | zh
    "integrations": {},                                 # plugin id -> {"enabled", "auto_sync", "agreed"}; all off by default
}
_store = CachedJson(lambda: FILE, dict)


def load() -> dict:
    data = _store.peek()
    if not isinstance(data, dict):
        data = {}
    out = copy.deepcopy(DEFAULTS)                       # nested defaults are never shared with a caller
    out.update(copy.deepcopy({k: v for k, v in data.items() if k in DEFAULTS}))
    # the models folder counts as confirmed once the user has chosen one (first-run dialog or the settings page)
    out["models_dirs_confirmed"] = "models_dirs" in data
    return out


def save(changes: dict) -> dict:
    """Merge `changes` (only known keys, each checked) into the file; ValueError names a bad value. Only keys the
    user set are written, so a default can change later and a key that was never set stays "unset"."""
    checked = {}
    for k, v in changes.items():
        if k not in DEFAULTS:
            raise ValueError(f"Unknown setting: {k}")
        checked[k] = _check(k, v)

    def merge(raw):
        raw = raw if isinstance(raw, dict) else {}
        raw.update(checked)
        return raw
    try:
        _store.update(merge)
    except UnreadableFile as e:
        raise ValueError(f"The settings file can't be read right now, so nothing was changed (try again): {e}") from None
    return load()


def _check(key: str, v):
    if key == "models_dirs":
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise ValueError("Model directory must be a list of paths")
        return [x.strip() for x in v]
    if key == "launcher_port":
        if not isinstance(v, int) or not 1024 <= v <= 65535:
            raise ValueError("lqvoren port should be between 1024 and 65535")
        return v
    if key == "seed_color":
        if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise ValueError("Seed color format should be #RRGGBB")
        return v.upper()
    if key == "scheme_variant":
        if v not in ("expressive", "vibrant"):
            raise ValueError("Color scheme can only be expressive or vibrant")
        return v
    if key == "theme":
        if v not in ("system", "light", "dark"):
            raise ValueError("Theme can only be system, light, or dark")
        return v
    if key in ("auto_port", "open_webui_on_ready", "direct_mode", "remote_manage"):
        return bool(v)
    if key in ("instance_id", "instance_name", "remote_plugin"):
        return None if v is None else str(v)[:80]
    if key == "remote_port":
        if v is not None and (not isinstance(v, int) or not 1024 <= v <= 65535):
            raise ValueError("Remote access port should be between 1024 and 65535")
        return v
    if key == "basalt_version":
        return str(v)[:120] if v else None
    if key == "active_profile":
        return v if (v is None or isinstance(v, str)) else str(v)
    if key == "prices":
        if not isinstance(v, dict):
            raise ValueError("Invalid price format")
        out = {}
        for k in ("input", "output", "cache_write", "cache_hit"):
            x = v.get(k)
            if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float)) or x < 0):
                raise ValueError(f"Price {k} should be a non-negative number")
            out[k] = x
        out["currency"] = str(v.get("currency") or "$")[:3]
        return out
    if key == "kwh_price":
        if not isinstance(v, (int, float)) or v < 0:
            raise ValueError("Electricity price should be a non-negative number")
        return float(v)
    if key == "integrations":
        if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, dict) for k, x in v.items()):
            raise ValueError("Invalid plugin settings format")
        out = {}
        for k, x in v.items():
            out[k] = {"enabled": bool(x.get("enabled")), "auto_sync": bool(x.get("auto_sync")) and bool(x.get("enabled"))}
            if isinstance(x.get("agreed"), dict):             # the permissions the user accepted (plugins.py reads them)
                out[k]["agreed"] = x["agreed"]
        return out
    if key == "language":
        if v not in ("auto", "en", "zh"):
            raise ValueError("Language should be auto, en or zh")
        return v
    if key == "power_currency":
        return str(v)[:3] or "€"
    if key == "comfyui_url":
        if not isinstance(v, str) or not re.match(r"^https?://", v):
            raise ValueError("ComfyUI address should start with http://")
        return v.rstrip("/")
    return v
