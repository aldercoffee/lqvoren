# Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
"""Ask the installed engine what a model file supports, so the UI options follow the engine version."""
from __future__ import annotations

import json
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import envcheck, gpu, paths, versions
from .jsonstore import read_json, write_json

CACHE_FILE = paths.CACHE_DIR / "caps.json"
KV_CANDIDATES = ["fp16", "fp8", "int8", "q4_0", "nvfp4", "k8v4", "k8v5"]
BOGUS_KV = "lqvoren-probe"

_PROBE_WORKERS = 4
_TIMEOUT = 20
_lock = threading.Lock()
_mem: dict[str, dict] = {}   # every result this session, failures ({}) included
_disk: dict[str, dict] = {}  # successes only, mirrored to CACHE_FILE
_loaded = False


def run_plan(exe: str, args: list[str]) -> tuple[int, str]:
    """Run the engine and return (exit code, stdout). Tests replace this; nothing else launches the engine."""
    proc = subprocess.run(
        [exe, *args],
        env=envcheck.child_env(),
        timeout=_TIMEOUT,
        creationflags=versions.NO_WINDOW,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout or ""


_plans: dict[tuple, str | None] = {}                # what the engine said about a choice of several cards


def gpu_plan_error(version: dict | None, model_path: str, settings: dict, words: list[str] | None = None) -> str | None:
    """The engine's own objection to using `settings` (gpu / gpu-mode / gpu-share, two or more cards) for this model,
    or None when it has none or cannot tell. Planning only: nothing is loaded. `words` are other engine flags of the
    model that decide this."""
    cards = settings.get("gpu")
    if not version or not version.get("path") or not (cards == "all" or isinstance(cards, list) and len(cards) > 1):
        return None
    exe = Path(str(version["path"])) / "bin" / "basalt.exe"
    if not exe.exists():
        return None
    join = lambda x: ",".join(str(i) for i in x) if isinstance(x, list) else str(x)      # noqa: E731
    mode, share = settings.get("gpu-mode"), settings.get("gpu-share")
    if mode == "pool":          # the server asks about each card on its own; the engine program has no "pool"
        if cards == "all":
            return None
        runs = [["--gpu", str(i)] for i in cards]
    else:
        runs = [["--gpu", join(cards)] + (["--gpu-mode", str(mode)] if mode else [])
                + (["--gpu-share", join(share)] if share else [])]
    for run in runs:
        args = ["--model", model_path, *(words or []), *run, "--gpu-plan"]
        key = (str(exe), exe.stat().st_mtime_ns, *args)
        if key not in _plans:
            code, out = _call(str(exe), args)
            if code is None:
                continue
            _plans[key] = str((_last_json(out) or {}).get("error") or "") or None
        if _plans[key]:
            return _plans[key]
    return None


def attach(models, version: dict | None) -> None:
    """Put what `version` says about each model file into its "caps" (archs.of reads it)."""
    for m in models:
        m["caps"] = detect(version, m)


def detect(version: dict | None, model: dict) -> dict:
    """What `model` supports under `version`. Only keys that were really queried are present; {} when nothing is."""
    try:
        return _detect(version, model)
    except Exception:
        return {}


def _detect(version: dict | None, model: dict | None) -> dict:
    if not isinstance(version, dict) or not version.get("id") or not version.get("path"):
        return {}
    model = model if isinstance(model, dict) else {}
    if model.get("error") or not model.get("path"):
        return {}
    need = model.get("min_engine")      # an older engine takes such a pack for another model
    if need and (version.get("sort") or need) < need:
        return {}
    vroot = Path(str(version["path"]))
    exe = vroot / "bin" / "basalt.exe"
    if not exe.exists():
        return {}

    key = _key(version, exe, model)
    hit = _cache_get(key)
    if hit is not None:
        return hit
    result = _query(str(exe), vroot, model)
    _cache_put(key, result)
    return dict(result)


def _key(version: dict, exe: Path, model: dict) -> str:
    server = Path(str(version["path"])) / "serve" / "config.py"
    return "|".join(
        str(part)
        for part in (
            "3",                    # what a result holds: raise it when a new question is asked
            server.stat().st_mtime_ns if server.is_file() else 0,
            version["id"],
            exe.stat().st_mtime_ns,
            model.get("path"),
            model.get("size"),
            model.get("mtime"),
        )
    )


def _load_locked() -> None:
    """Called with _lock held. Mirrors the on-disk cache into memory once."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    data = read_json(CACHE_FILE, {})
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, dict):
                _mem[key] = value
                _disk[key] = value


def _cache_get(key: str) -> dict | None:
    """Copy of a known result ({} for a remembered failure), or None when this key was never resolved."""
    with _lock:
        _load_locked()
        hit = _mem.get(key)
        return dict(hit) if hit is not None else None


def _cache_put(key: str, result: dict) -> None:
    """Remember a result; only non-empty ones are mirrored to disk."""
    with _lock:
        _load_locked()
        _mem[key] = dict(result)
        if result:
            _disk[key] = dict(result)
            write_json(CACHE_FILE, _disk)


def _query(exe: str, vroot: Path, model: dict) -> dict:
    plan = _basic(exe, model["path"])
    if plan is None:
        return {}
    result: dict = {}
    engine_model = plan.get("model")
    if isinstance(engine_model, str) and engine_model:
        result["engine_model"] = engine_model
    count = plan.get("visible_count")
    if isinstance(count, int) and not isinstance(count, bool):
        result["gpus"] = count

    kv = _kv(exe, vroot, model["path"], result.get("engine_model"))
    if kv:
        result["kv"], result["kv_source"] = kv
    result.update(_spec(vroot, result.get("engine_model")))
    if versions.slot_setting({"path": str(vroot)}) == "max-running":
        many = _takes_slots(exe, model["path"])
        if many is not None:
            result["many_slots"] = many
    return result


def _takes_slots(exe: str, model_path: str) -> bool | None:
    """Whether the engine has a concurrent-request setting for this model: for a one-slot model it does not know the
    flag at all. None when the engine cannot tell (it accepts anything, or a query did not run)."""
    base = _args(model_path)[:-1]                           # without --gpu-plan, which goes last
    codes = [_call(exe, base + [flag, "1", "--gpu-plan"])[0] for flag in ("--max-running", "--lqvoren-probe")]
    if None in codes or codes[1] == 0:
        return None
    return codes[0] == 0


def _basic(exe: str, model_path: str) -> dict | None:
    code, out = _call(exe, _args(model_path))
    if code != 0:
        return None
    return _last_json(out)


def _args(model_path: str, kv: str | None = None) -> list[str]:
    args = ["--model", model_path, "--gpu", str(gpu.probe_card())]
    if kv is not None:
        args += ["--kv", kv]
    return args + ["--gpu-plan"]


def _call(exe: str, args: list[str]) -> tuple[int | None, str]:
    """Engine launch that never raises; a None exit code means the query did not run."""
    try:
        code, out = run_plan(exe, args)
    except Exception:
        return None, ""
    return code, out or ""


def _last_json(text: str) -> dict | None:
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


# --- kv detection ---

def _kv(exe: str, vroot: Path, model_path: str, engine_model: str | None) -> tuple[list[str], str] | None:
    """Probe the engine, and fall back to the documented values when it cannot tell."""
    cell = _kv_cell(vroot)
    candidates = _candidates(cell)

    def from_docs():
        return _pack(_ordered(_doc_values(cell, engine_model), candidates), "docs")

    # Any non-zero exit means the engine really checks --kv and rejected the bogus value.
    # Exit 0 (anything passes) or a query that never ran means probing is useless here.
    code = _call(exe, _args(model_path, BOGUS_KV))[0]
    if code == 0 or code is None:
        return from_docs()

    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        codes = list(pool.map(lambda kv: _call(exe, _args(model_path, kv))[0], candidates))
    if None in codes:                   # a probe that never ran says nothing: do not drop its format for that
        return from_docs()
    found = [kv for kv, code in zip(candidates, codes) if code == 0]
    return _pack(found, "engine") or from_docs()


def _pack(values: list[str], source: str) -> tuple[list[str], str] | None:
    return (list(values), source) if values else None


def _kv_cell(vroot: Path) -> str:
    try:
        text = (vroot / "docs" / "configuration" / "index.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.startswith("| `kv` |"):
            cells = line.split("|")
            return cells[3] if len(cells) > 3 else ""
    return ""


def _segments(cell: str):
    """Yield (name, [values]) for every "Name: `a`, `b`" segment of the kv cell."""
    for part in cell.split(";"):
        if ":" not in part:
            continue
        name, values = part.split(":", 1)
        yield name.strip(), [v for v in re.findall(r"`([^`]+)`", values) if v]


def _candidates(cell: str) -> list[str]:
    out = list(KV_CANDIDATES)
    for _, values in _segments(cell):
        out.extend(v for v in values if v not in out)
    return out


def _norm(name: str) -> str:
    return name.replace(" ", "-").strip()


def _doc_values(cell: str, engine_model: str | None) -> list[str]:
    if not engine_model:
        return []
    model = _norm(engine_model)
    for name, values in _segments(cell):
        doc = _norm(name)
        if doc and (model == doc or model.endswith("-" + doc) or model.startswith(doc + "-")):
            return values
    return []


def _ordered(values: list[str], order: list[str]) -> list[str]:
    rank = {v: i for i, v in enumerate(order)}
    return sorted(values, key=lambda v: rank.get(v, len(rank)))


# --- docs/models/models.json ---

def _spec(vroot: Path, engine_model: str | None) -> dict:
    data = read_json(vroot / "docs" / "models" / "models.json", {})
    if not isinstance(data, dict) or not engine_model:
        return {}
    entry = next(
        (m for m in data.get("models") or [] if isinstance(m, dict) and m.get("id") == engine_model),
        None,
    )
    if entry is None:
        return {}
    out: dict = {}
    ctx = entry.get("maxContext")
    if isinstance(ctx, int) and not isinstance(ctx, bool):
        out["ctx_max"] = ctx
    inputs = entry.get("input")
    inputs = inputs if isinstance(inputs, list) else []
    out["images"] = "image" in inputs
    out["video"] = "video" in inputs
    cards = entry.get("maxGpus")
    if isinstance(cards, int) and not isinstance(cards, bool) and cards >= 1:
        out["max_gpus"] = cards
    return out
