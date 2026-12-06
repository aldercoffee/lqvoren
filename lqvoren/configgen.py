"""Turns a profile into basalt_config.json (v2) and the command line, checking Basalt's rules first.

Rules enforced here (from Basalt's own docs/configuration in its version folder):
- api-key / api-key-file only on the command line, never in the file;
- host 0.0.0.0 only with a key (LAN mode always passes --api-key-file);
- idle-sleep and model-cache-mib are Linux only; vram-reserve-mib >= 256 on Windows;
- no --model / --alias with --config: models go in "models", with absolute paths;
- every key is checked against the schema, the model's architecture and the engine binary's own flags.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

from . import archs, gpuset, netutil, paths, versions
from . import params as P

IS_WINDOWS = sys.platform == "win32"
CONFIG_FILE = paths.GENERATED_DIR / "basalt_config.json"
PREVIEW_FILE = paths.GENERATED_DIR / "preview_config.json"


class Issues:
    def __init__(self):
        self.errors: list[dict] = []
        self.warnings: list[dict] = []

    def err(self, field: str, msg: str):
        item = {"field": field, "message": msg}
        if item not in self.errors:
            self.errors.append(item)

    def warn(self, field: str, msg: str):
        item = {"field": field, "message": msg}
        if item not in self.warnings:
            self.warnings.append(item)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) or (isinstance(v, float) and v.is_integer())


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _empty(v) -> bool:
    return v is None or v == "" or v == []


def check_value(d: dict, value, arch_info: dict, model: dict | None, where: str, iss: Issues):
    """`value` checked against the schema entry `d`; returns the value to write (normalized) or None to drop it."""
    t, key = d["type"], d["key"]
    label = f"{d['label']} ({key})"
    if t in ("int", "ctx"):
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            value = int(value.strip())
        if not _is_int(value):
            iss.err(where, f"{label} must be an integer")
            return None
        value = int(value)
    elif t == "float":
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                pass
        if not _is_num(value):
            iss.err(where, f"{label} must be a number")
            return None
    elif t == "bool":
        if not isinstance(value, bool):
            iss.err(where, f"{label} must be on or off")
            return None
        return value
    elif t == "auto_int":
        if value == "auto":
            return value
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value)
        if not _is_int(value) or value < 0:
            iss.err(where, f"{label} must be auto or a non-negative integer")
            return None
        return int(value)
    elif t == "num_or_true":
        if value is True:
            return True
        if value is False:
            return None
        if not _is_num(value):
            iss.err(where, f"{label} must be on (true) or a number")
            return None
    elif t == "list":
        if isinstance(value, str):
            value = [x.strip() for x in value.split(",") if x.strip()]
        if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
            iss.err(where, f"{label} must be a list of strings")
            return None
        return value or None
    elif t == "text":
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            iss.err(where, f"{label} must be a string")
            return None
        value = str(value).strip()
        return value or None
    elif t == "enum":
        value = str(value)
        opts = _options(d, arch_info, model)
        if opts is not None and value not in opts:
            shown = ", ".join(opts) if opts else "(none)"
            iss.err(where, f"{label} can't be {value}; this model supports: {shown}")
            return None
        if key == "draft-experts":
            return int(value)
        return value
    # range checks
    if _is_num(value):
        lo, hi = d.get("min"), d.get("max")
        if key == "max-context":
            lo, hi = arch_info["ctx_min"], arch_info["ctx_max"]
        if key == "parallel":
            hi = min(hi or 64, arch_info["parallel_max"])
        if lo is not None and value < lo:
            iss.err(where, f"{label} minimum {lo}")
            return None
        if hi is not None and value > hi:
            iss.err(where, f"{label} maximum {hi}" + (" (this model's limit)" if key in ("parallel", "max-context") else ""))
            return None
    return value


def _options(d: dict, arch_info: dict, model: dict | None):
    src = d.get("options_from")
    if src == "kv":
        return arch_info["kv"] or None
    if src == "efforts":
        return arch_info["efforts"]
    if src == "drafters":
        # which drafter is only a choice for the qwen4exp loader (--drafter mtp|dflash2); every model can go without one
        own = (model or {}).get("drafters") or [] if (model or {}).get("arch") == "qwen4exp" else []
        return list(own) + ["off"]
    if src == "vision":
        modes = list(arch_info["vision"])
        if model is not None and not model.get("has_vision"):
            modes = ["off"]
        out = [m for m in modes if m != "gpu"]
        if "gpu" in modes:
            out += [str(i) for i in range(8)]
        return out
    return d.get("options")


def _concurrency(entry: dict, info: dict, version: dict | None, where: str, iss: Issues) -> None:
    """The profile's "Concurrent requests" (`parallel`) under the name the selected version has for it. Where that is
    `max-running`, 1 is written when nothing is set: left out, the engine opens as many slots as the model has."""
    if not version or versions.slot_setting(version) != "max-running":
        return                          # `parallel` is the name already; a version that cannot be told gets it as is
    wanted = entry.pop("parallel", None)
    takes = (info.get("caps") or {}).get("many_slots")
    if takes is False:
        if (wanted or 1) > 1:
            iss.err(f"{where}.parallel", "This model handles one request at a time with this engine version; leave "
                                         "concurrent requests at 1 or unset")
        return
    if "max-running" in entry:          # written by hand in "Extra engine options"
        return
    if entry.get("kv-pool") is False and (wanted or 1) < 2:
        iss.err(f"{where}.parallel", "With the shared KV pool off, set concurrent requests to 2 or more")
        return
    if wanted is not None or takes:     # nothing set and the engine could not be asked: add no flag it may not know
        entry["max-running"] = wanted or 1


def build(profile: dict, model_infos: dict[str, dict], version: dict | None, *, port_override: int | None = None,
          key_file: Path | None = None, internal_port: int | None = None, cards: list[int] | None = None) -> dict:
    """{config, config_text, argv, cmdline, errors, warnings, host, port, lan, version}. Nothing is written.
    With `internal_port` the engine listens there on the loopback address only and without a key (the gateway is the
    door: host, port and lan in the result are the gateway's, `engine_port` is the engine's). `cards` are the graphics
    card numbers of this computer, to check a choice against; None: not checked."""
    iss = Issues()
    if version is None:
        iss.err("version", "Basalt is not installed yet: download it under Settings → Inference engines")
    elif not version.get("has_engine"):
        iss.err("version", f"{version['label']} is missing bin\\basalt.exe")
    flags = versions.engine_flags(version) if version and version.get("has_engine") else None
    modes = versions.gpu_modes(version) or None                  # None: the version does not say

    server_cfg: dict = {}
    for key, value in (profile.get("server") or {}).items():
        d = P.BY_KEY.get(key)
        if key in P.MANAGED:
            iss.err(f"server.{key}", f"{key} is managed by lqvoren (LAN toggle / key file) and can't be set by hand")
            continue
        if not d or d["where"] != "server":
            iss.err(f"server.{key}", f"Unknown server option: {key}")
            continue
        if _empty(value):
            continue
        if d.get("platform") == "linux" and IS_WINDOWS:
            iss.err(f"server.{key}", f"{d['label']} ({key}) is Linux only; Basalt will refuse to start on Windows")
            continue
        v = check_value(d, value, archs.UNKNOWN, None, f"server.{key}", iss)
        if v is not None:
            server_cfg[key] = v
    if port_override:
        server_cfg["port"] = port_override
    server_cfg.setdefault("port", 8080)
    public_port = server_cfg["port"]
    lan = bool(profile.get("lan"))
    host = "0.0.0.0" if lan else "127.0.0.1"
    server_cfg["host"] = "127.0.0.1" if internal_port else host
    if internal_port:
        server_cfg["port"] = internal_port
        key_file = None
    if lan and not key_file and not internal_port:
        iss.err("lan", "LAN access requires an API key")

    models_cfg = []
    entries = profile.get("models") or []
    if not entries:
        iss.err("models", "No model selected in the profile")
    aliases: dict[str, int] = {}
    seen_paths: set[str] = set()
    shared = profile.get("params") or {}
    for i, m in enumerate(entries):
        where = f"models[{i}]"
        path = m.get("path", "")
        info = model_infos.get(path.lower()) or model_infos.get(path)
        if not info:
            iss.err(where, f"Model file not found: {path}")
            continue
        if info.get("error"):
            iss.err(where, f"{info['file']}: {info['error']}")
        if info["path"].lower() in seen_paths:
            iss.err(where, f"{info['file']} is duplicated: the same model file can't be mounted twice (they would share a "
                           "cache directory)")
        seen_paths.add(info["path"].lower())
        a = archs.of(info)
        need_engine = info.get("min_engine")
        if need_engine and version and (version.get("sort") or [0, 0, 0]) < need_engine:
            iss.err(where, f"{info['file']}: {info.get('arch_label')} requires Basalt {'.'.join(map(str, need_engine))} or newer; you're currently using {version['label']}. Switch to a newer "
                           "version in \"Settings\" (install it first if it isn't), or pick a different "
                           "model.")
        entry = {"model": info["path"]}
        merged = [(k, v, "params") for k, v in shared.items()] + [(k, v, "model") for k, v in (m.get("params") or {}).items()]
        # model's own values win over shared ones
        final: dict = {}
        basalt_reserve = False
        no_drafter = False
        for key, value, src in merged:
            if _empty(value):
                if src == "model":
                    final.pop(key, None)
                continue
            final[key] = (value, src)
        for key, (value, src) in final.items():
            if key in gpuset.KEYS:              # the three belong together: see below
                continue
            f = f"{where}.{key}" if src == "model" else f"params.{key}"
            d = P.BY_KEY.get(key)
            if key in P.MANAGED:
                iss.err(f, f"{key} is managed by lqvoren and cannot be set by hand")
                continue
            if not d:
                iss.err(f, f'Unknown option: {key} (put other engine options in "Extra engine options")')
                continue
            if d["where"] == "server":
                iss.err(f, f"{key} is a server option and belongs in server")
                continue
            if d.get("platform") == "linux" and IS_WINDOWS:
                iss.err(f, f"{d['label']} ({key}) is Linux only; Basalt will refuse to start on Windows")
                continue
            if d["archs"] and info.get("arch") not in d["archs"]:
                msg = f"{d['label']} ({key}) has no effect on {a['label']}; skipped"
                (iss.warn if src == "params" else iss.err)(f, msg if src == "params" else
                                                            f"{d['label']} ({key}) has no effect on {a['label']}")
                continue
            if key == "vram-reserve-mib" and value == 0:        # "cautious": leave it to Basalt's own default
                basalt_reserve = True
                continue
            v = check_value(d, value, a, info, f, iss)
            if v is None:
                continue
            if key == "drafter" and v == "off":
                no_drafter = True
                continue
            if d["where"] == "engine" and flags is not None and f"--{key}" not in flags:
                iss.err(f, f"The engine for {version['label']} does not recognize --{key}")
                continue
            entry[key] = v
        if no_drafter:                      # --spec 0: nothing is drafted and the drafter is not loaded
            entry["spec"] = 0
        # the launcher's default VRAM headroom ("balanced") unless the profile chose Basalt's own
        if "vram-reserve-mib" not in entry and not basalt_reserve and (flags is None or "--vram-reserve-mib" in flags):
            entry["vram-reserve-mib"] = archs.DEFAULT_RESERVE_MIB
        # which graphics cards, and how they work together
        chosen = {key: value for key, (value, _) in final.items() if key in gpuset.KEYS}
        settings, problems = gpuset.resolve(chosen, available=cards, modes=modes,
                                            max_gpus=(info.get("caps") or {}).get("max_gpus"))
        entry.update(settings)
        for key, message in problems:
            iss.err(f"{where}.{key}" if final.get(key, (None, ""))[1] == "model" else f"params.{key}", message)
        # rules that span keys
        if IS_WINDOWS and "vram-reserve-mib" in entry and entry["vram-reserve-mib"] < 256:
            iss.err(f"{where}.vram-reserve-mib", "On Windows, reserve at least 256 MiB of VRAM")
        par = entry.get("parallel", 1)
        need = a.get("parallel_needs_kv")
        if need and par > 1 and entry.get("kv", a["kv_default"]) != need:
            iss.err(f"{where}.parallel", f"When {a['label']} concurrency is above 1, kv must be {need}")
        if entry.get("vision", "off") != "off" and not info.get("has_vision"):
            iss.err(f"{where}.vision", f"{info['file']} has no vision projector (vision/mmproj); image input cannot be enabled")
        if "rope-scale" in entry and entry.get("rope-scaling") in (None, "none"):
            iss.warn(f"{where}.rope-scale", "RoPE extension multiplier is set, but the extension mode is none, so "
                                            "the multiplier has no effect")
        lossy = [k for k in entry if (P.BY_KEY.get(k) or {}).get("lossy")]
        if lossy:
            iss.warn(f"{where}", "These parameters will change the model output: " + ", ".join(lossy))
        alias = entry.get("alias") or info.get("name") or info["file"]
        if alias in aliases:
            iss.err(f"{where}.alias", f'Model name "{alias}" is duplicated; with more than one model, give each a '
                                      'different alias')
        aliases[alias] = i
        # extra engine flags, as a config file writes them
        for key, value in (profile.get("extra") or {}).items():
            k = str(key).strip().lower().replace("_", "-").lstrip("-")
            f = f"extra.{key}"
            if k in P.MANAGED or k in P.SERVER_KEYS or k == "engine-bin":
                iss.err(f, f"{k} cannot be put in Extra engine options")
                continue
            if k in P.BY_KEY:
                iss.err(f, f"{k} has its own setting; change it in the options panel")
                continue
            if flags is not None and f"--{k}" not in flags:
                iss.err(f, f"The engine does not recognize --{k}")
                continue
            if isinstance(value, bool) or _is_num(value) or (isinstance(value, str) and value.strip()):
                entry[k] = value
            elif isinstance(value, list) and all(isinstance(x, (str, int, float)) for x in value):
                entry[k] = value
            else:
                iss.err(f, f"The value of {k} must be true/false, a number, or text")
        _concurrency(entry, info, version, where, iss)
        models_cfg.append(entry)

    if "model-cache-mib" in server_cfg and len(models_cfg) < 2:
        iss.err("server.model-cache-mib", "Keeping switched-out models in RAM needs two or more models")

    config = {"version": 2, "models": models_cfg, "server": server_cfg}
    exe = str(Path(version["path"]) / "bin" / "basalt.exe") if version else "basalt.exe"
    argv = [exe, "serve", "--config", str(CONFIG_FILE)]
    if lan and key_file and not internal_port:
        argv += ["--api-key-file", str(key_file)]
    return {
        "config": config, "config_text": json.dumps(config, ensure_ascii=False, indent=2),
        "argv": argv, "cmdline": subprocess.list2cmdline(argv), "cwd": version["path"] if version else None,
        "errors": iss.errors, "warnings": iss.warnings, "ok": not iss.errors,
        "host": host, "port": public_port,
        "engine_port": internal_port or server_cfg["port"], "gateway": bool(internal_port), "lan": lan, "version": version["id"] if version else None,
        "version_label": version["label"] if version else None,
    }


def write(result: dict, path: Path = CONFIG_FILE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result["config_text"] + "\n", encoding="utf-8")
    return path


def key_file_for(profile: dict) -> Path | None:
    """The key file to pass: only with LAN on; it is created on first need."""
    if not profile.get("lan"):
        return None
    netutil.ensure_key()
    return netutil.KEY_FILE
