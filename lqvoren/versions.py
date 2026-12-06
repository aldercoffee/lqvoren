"""Installed Basalt versions: every basalt-v* folder in LQVOREN_HOME/engines/basalt, plus those still directly in
LQVOREN_HOME (where they lived before). The version number comes from the folder name."""
from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path

from . import paths, settings

FOLDER_RE = re.compile(r"^basalt-v(\d+)\.(\d+)\.(\d+)([-.][\w.-]+)?$")
_flags_cache: dict[str, tuple[float, set[str]]] = {}
_lock = threading.Lock()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _suffix(tail: str | None) -> str:
    """A pre-release tag stays in the label; the platform part every Windows archive has does not."""
    tail = (tail or "").replace("-windows-x64", "")
    return tail


def _exe(root: Path, name: str) -> Path:
    return root / "bin" / (name + ".exe")


def venv_python(root: Path) -> Path:
    return root / ".venv" / "Scripts" / "python.exe"


def scan() -> list[dict]:
    out, seen = [], set()
    found = [d for base in (paths.BASALT_DIR, paths.HOME) if base.is_dir() for d in base.iterdir()]
    for d in found:
        m = FOLDER_RE.match(d.name)
        if not d.is_dir() or not m or d.name in seen:           # the same version in both places: the engines one wins
            continue
        seen.add(d.name)
        ver = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
        out.append({
            "id": d.name, "version": ver, "label": "v" + ver + _suffix(m.group(4)), "path": paths.posix(d),
            "sort": [int(m.group(1)), int(m.group(2)), int(m.group(3))],
            "has_engine": _exe(d, "basalt").is_file(), "has_probe": _exe(d, "basalt-probe").is_file(),
            "has_bench": _exe(d, "basalt-bench").is_file(),
            "has_venv": venv_python(d).is_file(),
            "deps_marker": (d / ".venv" / ".basalt_deps_ok").is_file(),
            "changelog": (d / "docs" / "changelog" / f"{ver}.md").is_file(),
        })
    out.sort(key=lambda v: v["sort"], reverse=True)
    return out


def get(version_id: str | None) -> dict | None:
    vs = scan()
    if not vs:
        return None
    if version_id:
        for v in vs:
            if v["id"] == version_id or v["version"] == version_id or v["label"] == version_id:
                return v
        return None
    return vs[0]


def current() -> dict | None:
    """The version chosen in the settings (the newest installed one when none is). None when it is gone."""
    return get(settings.load()["basalt_version"])


def root_of(v: dict) -> Path:
    return Path(v["path"])


def folder_of(version_id: str) -> Path:
    """Where an installed version is; for one that is not installed, where it would be put."""
    v = next((x for x in scan() if x["id"] == version_id), None)
    return root_of(v) if v else paths.BASALT_DIR / version_id


def engine_flags(v: dict) -> set[str] | None:
    """The long flags the engine binary accepts, read the way Basalt's own server reads them (serve/config.py)."""
    exe = _exe(root_of(v), "basalt")
    try:
        mt = exe.stat().st_mtime
    except OSError:
        return None
    with _lock:
        c = _flags_cache.get(str(exe))
        if c and c[0] == mt:
            return c[1]
        data = exe.read_bytes()
        flags = {m.decode() for m in re.findall(rb"(?<![\x21-\x7e])--[a-z0-9][a-z0-9-]*(?![\x21-\x7e])", data)}
        _flags_cache[str(exe)] = (mt, flags)
        return flags


_SLOT_RE = re.compile(r"""add_argument\(\s*["']--(max-running|parallel)["']""")


def slot_setting(v: dict) -> str | None:
    """What this version calls the number of concurrent requests, as its own server declares it (never by version
    number: a build of one's own answers for itself). None when it cannot be told."""
    try:
        text = (root_of(v) / "serve" / "config.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = set(_SLOT_RE.findall(text))
    return "max-running" if "max-running" in found else "parallel" if "parallel" in found else None


def gpu_modes(v: dict | None) -> list[str]:
    """The ways this version can use several cards, as its own server lists them, without those its documentation calls
    reserved (no model runs them)."""
    if not v:
        return []
    root = root_of(v)
    try:
        text = (root / "serve" / "engine" / "vision.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = re.search(r"^GPU_MODES\s*=\s*\(([^)]*)\)", text, re.M)
    modes = re.findall(r"[\"']([a-z]+)[\"']", m.group(1)) if m else []
    try:
        doc = (root / "docs" / "configuration" / "gpus.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        doc = ""
    reserved = set(re.findall(r"\*\*([a-z]+):\*\*[^\n]*reserved", doc))
    return [x for x in modes if x not in reserved]


def validate_with_basalt(v: dict, config_path: Path, extra_cli: list[str] | None = None, timeout: float = 30) -> dict:
    """Run the version's own config parser over the generated file (no model is loaded). This is the authority:
    the launcher's checks catch most mistakes early, this catches what a newer Basalt changed.
    Returns {"ok": bool, "error": str|None, "skipped": reason|None}."""
    py = venv_python(root_of(v))
    if not py.is_file():
        return {"ok": True, "error": None, "skipped": "This version has no .venv; skipping Basalt's own "
                                                      "configuration check"}
    code = (
        "import sys, json\n"
        "root = sys.argv[1]; sys.path.insert(0, root)\n"
        "from serve.config import build_parser, model_settings, engine_flags_of, check_engine_flags\n"
        "ap = build_parser()\n"
        "cli = ['--config', sys.argv[2]] + json.loads(sys.argv[3])\n"
        "known = engine_flags_of(root + '/bin/basalt.exe')\n"
        "for a, argv, fw, cw in model_settings(ap, cli):\n"
        "    check_engine_flags(fw + cw, known, 'config')\n"
        "print('OK')\n"
    )
    try:
        r = subprocess.run([str(py), "-I", "-c", code, v["path"], str(config_path), _json(extra_cli or [])],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=NO_WINDOW, cwd=v["path"])
    except subprocess.TimeoutExpired:
        return {"ok": True, "error": None, "skipped": "Basalt configuration check timed out; skipped"}
    except OSError as e:
        return {"ok": True, "error": None, "skipped": f"Can't run this Python version: {e}"}
    if r.returncode == 0 and "OK" in r.stdout:
        return {"ok": True, "error": None, "skipped": None}
    err = (r.stderr or r.stdout).strip().splitlines()
    # argparse errors end with "error: ..."; ValueError tracebacks end with "ValueError: ..."
    last = next((ln for ln in reversed(err) if ln.strip()), "Unknown error")
    if "ModuleNotFoundError" in last or "ImportError" in last:
        return {"ok": True, "error": None, "skipped": "This version's venv is missing dependencies, skipping the "
                                                      f"config check ({last})"}
    last = re.sub(r"^\w+Error: ", "", last)
    return {"ok": False, "error": last, "skipped": None}


def _json(x) -> str:
    import json
    return json.dumps(x)


def read_changelog(v: dict) -> str | None:
    f = root_of(v) / "docs" / "changelog" / f"{v['version']}.md"
    try:
        return f.read_text(encoding="utf-8")
    except OSError:
        return None
