"""Environment check: driver, CUDA 13 runtime, Python and the venv of a Basalt version, ports, disk."""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import gpu, netutil, versions

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CUDA_DLLS = ("cudart64_13.dll", "cublas64_13.dll")
# what requirements.txt pins, by import name
IMPORTS = ["numpy", "jinja2", "markupsafe", "regex", "yaml", "tqdm", "PIL", "pypdf", "psutil"]


def cuda_bin_dirs() -> list[str]:
    """Folders holding the CUDA 13 runtime DLLs: PATH first, then CUDA_PATH*, then the toolkit's default install."""
    cands: list[str] = []
    cands += [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for k, v in os.environ.items():
        if k.upper().startswith("CUDA_PATH") and v:
            cands.append(os.path.join(v, "bin"))
            cands.append(os.path.join(v, "bin", "x64"))
    base = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "NVIDIA GPU Computing Toolkit", "CUDA")
    for d in sorted(glob.glob(os.path.join(base, "v13*")), reverse=True):
        cands += [os.path.join(d, "bin"), os.path.join(d, "bin", "x64")]
    out = []
    for d in cands:
        if d not in out and os.path.isfile(os.path.join(d, CUDA_DLLS[0])):
            out.append(d)
    return out


def cuda_on_path() -> bool:
    return any(os.path.isfile(os.path.join(p, CUDA_DLLS[0])) for p in os.environ.get("PATH", "").split(os.pathsep) if p)


def child_env(extra: dict | None = None) -> dict:
    """The environment Basalt is started with: UTF-8 Python output, and the CUDA 13 folder put on PATH when it is
    installed but missing from PATH (the launcher fixes that for its child without touching the system)."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if not cuda_on_path():
        dirs = cuda_bin_dirs()
        if dirs:
            env["PATH"] = os.pathsep.join(dirs[:2]) + os.pathsep + env.get("PATH", "")
    if extra:
        env.update(extra)
    return env


def _run(args, timeout=20, cwd=None) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                           errors="replace", cwd=cwd)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def _item(id_, label, status, detail, fix=None, fix_label=None, hint=None):
    return {"id": id_, "label": label, "status": status, "detail": detail, "fix": fix, "fix_label": fix_label,
            "hint": hint}


def check(version: dict | None, models_dirs: list[str], port: int | None = None) -> list[dict]:
    """The whole check for Basalt: what Basalt needs, then what every engine needs."""
    return basalt_items(version) + common_items(models_dirs, port)


def gpu_items() -> list[dict]:
    """The graphics card as it is, without Basalt's requirements (for the other engines, which say themselves what
    they need of it)."""
    g = gpu.query(max_age=0)
    if not g["ok"]:
        return [_item("gpu", "Graphics card", "info", "No NVIDIA card found (" + str(g["error"])[:120] + ")",
                      hint="Engines that run on other cards or on the CPU don't need one.")]
    return [_item("gpu", "Graphics card", "ok", f"{c['name']}, driver {c['driver']}, VRAM {c['mem_total_mib']} MiB")
            for c in g["gpus"]]


def common_items(models_dirs: list[str], port: int | None = None, local: bool = True) -> list[dict]:
    """What every engine needs: room for its models (not for a service elsewhere), its port, and lqvoren itself."""
    items = []
    for d in models_dirs if local else []:
        p = Path(d)
        if not p.is_dir():
            items.append(_item("models:" + d, "Models folder", "fail", f"{d} does not exist", hint="Change the model directory in Settings."))
            continue
        free = shutil.disk_usage(p).free / 2 ** 30
        items.append(_item("disk:" + d, "Disk space for the model directory", "ok" if free > 25 else "warn", f"{d}: {free:.1f} GiB free",
                           hint=None if free > 25 else "Downloading a model pack usually requires more than 20 GB."))
    if port:
        free = netutil.port_free(port)
        items.append(_item("port", f"Port {port}", "ok" if free else "warn", "Free" if free else "In use",
                           hint=None if free else 'A free port can be picked automatically at startup ("Find a '
                                                  'free port automatically" in Settings).'))
    items.append(_item("launcher-python", "lqvoren Python", "ok", f"{sys.version.split()[0]} ({sys.executable})"))
    return items


def basalt_items(version: dict | None) -> list[dict]:
    """What Basalt needs: driver, a Blackwell card, the CUDA 13 runtime, its files, its Python environment."""
    items = []
    # driver and card
    g = gpu.query(max_age=0)
    if not g["ok"]:
        items.append(_item("driver", "NVIDIA driver", "fail", g["error"], hint="Install an R580 or newer NVIDIA driver."))
    else:
        best = gpu.best_card(g)                      # with several cards, the one that can run Basalt is what counts
        card = next((c for c in g["gpus"] if c.get("index") == best), g["gpus"][0])
        drv = card["driver"]
        try:
            major = int(str(drv).split(".")[0])
        except ValueError:
            major = 0
        st = "ok" if major >= 580 else "fail"
        items.append(_item("driver", "NVIDIA driver", st, f"{card['name']}, driver {drv}, VRAM {card['mem_total_mib']} MiB",
                           hint=None if st == "ok" else "Basalt requires an R580 or newer driver."))
        sup = gpu.support(g, cards=[best])
        items.append(_item("gpu-support", "Whether the GPU can run Basalt", {"ok": "ok", "warn": "warn", "fail": "fail"}[sup["level"]],
                           sup["title"] + ". " + sup["why"] if sup["level"] != "ok" else f"{card['name']}: compute capability {card.get('compute_cap')} (Blackwell)",
                           hint=sup.get("hint")))
    # CUDA 13
    dirs = cuda_bin_dirs()
    if cuda_on_path():
        items.append(_item("cuda", "CUDA 13 runtime", "ok", "Found on PATH " + CUDA_DLLS[0]))
    elif dirs:
        items.append(_item("cuda", "CUDA 13 runtime", "warn", f"Installed but not on PATH: {dirs[0]}",
                           hint="When lqvoren starts the inference engine, it automatically adds this directory to "
                                "its PATH; no system settings need to be changed."))
    else:
        items.append(_item("cuda", "CUDA 13 runtime", "fail", "cudart64_13.dll / cublas64_13.dll not found",
                           hint="Install CUDA Toolkit 13.x (or just the runtime), then restart lqvoren."))
    # Basalt version
    if not version:
        items.append(_item("basalt", "Basalt", "fail", "Basalt is not installed yet",
                           hint="Download it under Settings → Inference engines."))
    else:
        root = Path(version["path"])
        missing = [n for n in ("basalt", "basalt-probe", "basalt-bench", "basalt-vision") if not (root / "bin" / f"{n}.exe").is_file()]
        items.append(_item("basalt", f"Basalt {version['label']}", "fail" if "basalt" in missing else ("warn" if missing else "ok"),
                           "All programs present" if not missing else "Missing: " + ", ".join(m + ".exe" for m in missing)))
        items += _venv_items(version)
    # TDR delay (a display-attached card can hit the driver's timeout)
    tdr = _tdr_delay()
    if tdr is None:
        items.append(_item("tdr", "GPU timeout (TDR)", "warn", "TdrDelay not set (default 2 seconds)",
                           hint=r"If this card drives a display, long computations can trigger a driver timeout. "
                                r"You can set TdrDelay (e.g. 60) under "
                                "HKLM\\SYSTEM\\CurrentControlSet\\Control\\GraphicsDrivers; this needs administrator "
                                r"rights and a restart."))
    else:
        items.append(_item("tdr", "GPU timeout (TDR)", "ok" if tdr >= 10 else "warn", f"TdrDelay = {tdr} s"))
    # FFmpeg (video only)
    ff = shutil.which("ffmpeg")
    items.append(_item("ffmpeg", "FFmpeg (for video input)", "ok" if ff else "info",
                       ff or "Not found; only some models need it to read video, so otherwise you can ignore this"))
    return items


def required_python(root: Path) -> tuple[int, int]:
    """The oldest Python this engine version runs on, read from the version itself: the check its server makes at
    start (`sys.version_info < (3, 12)`), else its README ("Python 3.12+"), else 3.10. A newer engine can raise it, as
    0.7.0 did, and a venv built for the old minimum then fails at start."""
    for f, pat in ((root / "serve" / "server.py", r"sys\.version_info\s*<\s*\(\s*3\s*,\s*(\d+)"),
                   (root / "README.md", r"Python\s+3\.(\d+)\s*\+")):
        try:
            m = re.search(pat, f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if m:
            return 3, int(m.group(1))
    return 3, 10


def _need(v: tuple[int, int]) -> str:
    return f"Python {v[0]}.{v[1]} or newer"


def _repair_fix(root: Path) -> tuple[str, str]:
    """What rebuilds a venv for this version: with a suitable Python installed, the venv; without one, Python first."""
    if system_python(required_python(root)):
        return "venv-rebuild", "Recreate .venv"
    return "repair", "Install Python and repair"


def _venv_items(version: dict) -> list[dict]:
    root = Path(version["path"])
    py = versions.venv_python(root)
    need = required_python(root)
    out = []
    if not py.is_file():
        fix, label = _repair_fix(root)
        return [_item("venv", "Basalt's Python environment (.venv)", "fail", f"{root / '.venv'} does not exist",
                      fix=fix, fix_label="Create .venv and install dependencies" if fix == "venv-rebuild" else label)]
    rc, ver = _run([str(py), "-I", "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"])
    if rc != 0:
        fix, label = _repair_fix(root)
        return [_item("venv", "Basalt's Python environment (.venv)", "fail", "python.exe cannot run: " + ver[-300:],
                      fix=fix, fix_label=label)]
    ok_ver = tuple(int(x) for x in ver.split(".")[:2]) >= need
    if ok_ver:
        out.append(_item("venv", "Basalt's Python environment (.venv)", "ok", f"Python {ver}"))
    else:
        fix, label = _repair_fix(root)
        out.append(_item("venv", "Basalt's Python environment (.venv)", "fail",
                         f"Python {ver}; {version['label']} needs {_need(need)}",
                         hint="The .venv was made with an older Python. Recreating it uses a newer Python "
                              "installed on this computer" + ("" if fix == "venv-rebuild" else
                                                               ", and none is installed yet: it is installed first"),
                         fix=fix, fix_label=label))
        return out                                  # its packages are for the old Python: rebuilding replaces them
    # scripts with an old absolute path (the folder was moved): pip.exe, hf.exe ...
    stale = _stale_scripts(root)
    if stale:
        out.append(_item("venv-scripts", "Scripts in .venv", "warn", "These scripts contain hardcoded old paths: " + ", ".join(stale),
                         hint="Does not affect starting the inference engine; use python -m pip when pip is "
                              "needed. You can also recreate .venv.",
                         fix="venv-rebuild", fix_label="Recreate .venv"))
    rc, txt = _run([str(py), "-I", "-c", "import importlib,sys\nbad=[]\nfor m in sys.argv[1:]:\n"
                    "    try: importlib.import_module(m)\n    except Exception as e: bad.append(m)\nprint(' '.join(bad))",
                    *IMPORTS], timeout=60)
    bad = txt.split() if rc == 0 else IMPORTS
    out.append(_item("deps", "Basalt's dependencies (requirements.txt)", "ok" if not bad else "fail",
                     "All importable" if not bad else "Missing: " + ", ".join(bad),
                     fix=None if not bad else "deps-install", fix_label=None if not bad else "Install dependencies"))
    return out


def _stale_scripts(root: Path) -> list[str]:
    scripts = root / ".venv" / "Scripts"
    want = str(scripts).lower().encode()
    out = []
    for name in ("pip.exe", "hf.exe"):
        f = scripts / name
        if not f.is_file():
            continue
        try:
            data = f.read_bytes().lower()          # launcher exe, then the shebang line, then a zip
        except OSError:
            continue
        m = re.search(rb"#!([^\x00\n\r]*python\.exe)", data)
        if m and want.replace(b"\\", b"/") not in m.group(1).replace(b"\\", b"/").replace(b'"', b""):
            out.append(name)
    return out


def _tdr_delay():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers") as k:
            v, _ = winreg.QueryValueEx(k, "TdrDelay")
            return int(v)
    except (OSError, ImportError, ValueError):
        return None


_PY_PROBE = ("import sys, os; print(sys.prefix != sys.base_prefix, '%d.%d' % sys.version_info[:2], "
             "os.path.join(sys.base_prefix, 'python.exe'))")
# Engines pin their dependencies, and the newest Python often has no builds of them yet (3.15 and markupsafe 3.0.3,
# which pip then builds from source), so among the Pythons new enough the ones engines are made for come first.
PREFERRED = ((3, 12), (3, 13))
_pythons_cache: tuple[float, list] = (0.0, [])


def pythons(max_age: float = 30) -> list[dict]:
    """The Pythons installed on this computer (not venvs): [{version: (3, 12), argv: [...]}], one per version."""
    global _pythons_cache
    import time
    if time.time() - _pythons_cache[0] < max_age:
        return list(_pythons_cache[1])
    cands: list[list[str]] = []
    py = shutil.which("py")
    if py:
        rc, out = _run([py, "-0p"])
        for m in re.finditer(r"-V:(\d+\.\d+)\S*\s+\*?\s*(\S.*\.exe)", out if rc == 0 else ""):
            cands.append([m.group(2).strip()])
        cands.append([py, "-3"])
    for name in ("python", "python3"):
        exe = shutil.which(name)
        if exe:
            cands.append([exe])
    found: dict[tuple, dict] = {}
    for argv in cands:
        rc, out = _run([*argv, "-c", _PY_PROBE])
        parts = out.split(None, 2) if rc == 0 else []
        if len(parts) < 3 or not re.fullmatch(r"\d+\.\d+", parts[1]):
            continue
        ver = tuple(int(x) for x in parts[1].split("."))
        if parts[0] == "True":                      # a venv's python: build from the Python it was made from
            if not os.path.isfile(parts[2].strip()):
                continue
            argv = [parts[2].strip()]
        found.setdefault(ver, {"version": ver, "argv": argv})
    _pythons_cache = (time.time(), list(found.values()))
    return list(found.values())


def system_python(minimum: tuple[int, int] = (3, 10)) -> list[str] | None:
    """A Python new enough to build a venv with (not a venv's own python)."""
    ok = [p for p in pythons() if p["version"] >= tuple(minimum)]
    ok.sort(key=lambda p: (p["version"] not in PREFERRED, p["version"]))
    return ok[0]["argv"] if ok else None


def pip_install(vpy, requirements) -> list[str]:
    """Install an engine's packages. --prefer-binary: for what is not pinned exactly (a dependency's dependency), a
    version with a ready build beats compiling a newer one from source, which on Windows needs a compiler."""
    return [str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary", "-r", str(requirements)]


def python_to_install(minimum: tuple[int, int]) -> str:
    """The Python release to install when none is new enough: the oldest preferred one that is, so the pinned
    dependencies have builds for it."""
    for v in PREFERRED:
        if v >= tuple(minimum):
            return f"{v[0]}.{v[1]}"
    return f"{minimum[0]}.{minimum[1]}"


# ---------------------------------------------------------------- before a start
_ready_cache: dict[str, tuple] = {}


def _stamp(root: Path) -> tuple:
    """Changes whenever the venv or its packages change (pip touches site-packages), or the engine's requirements do."""
    out = []
    for p in (root / ".venv" / "Scripts" / "python.exe", root / ".venv" / "Lib" / "site-packages",
              root / "requirements.txt", root / "serve" / "server.py"):
        try:
            out.append(p.stat().st_mtime_ns)
        except OSError:
            out.append(None)
    return tuple(out)


def blocking(version: dict | None) -> list[dict]:
    """What would make Basalt fail at start, checked before starting it: the problems of the environment check that
    stop the engine, each with its fix. A second start with nothing changed is answered from memory."""
    if not version:
        return [_item("basalt", "Basalt", "fail", "Basalt is not installed yet",
                      hint="Download it under Settings → Inference engines.")]
    root = Path(version["path"])
    if not (root / "bin" / "basalt.exe").is_file():
        return [_item("basalt", f"Basalt {version['label']}", "fail", "Missing: basalt.exe",
                      hint="Download this version again under Settings → Inference engines.")]
    if not (root / "requirements.txt").is_file():   # an engine with no Python part has no venv to check
        return []
    key, stamp = str(root), _stamp(root)
    hit = _ready_cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    bad = [x for x in _venv_items(version) if x["status"] == "fail"]
    _ready_cache[key] = (stamp, bad)
    return bad


def repair_steps(version: dict) -> list[str]:
    """What "Repair" does for this version, in order: install a Python, rebuild the venv, install the packages."""
    root = Path(version["path"])
    bad = {x["id"]: x for x in blocking(version)}
    if not bad:
        return []
    need = required_python(root)
    steps = []
    if not system_python(need):
        steps.append("python-install")
    venv = bad.get("venv")
    if venv or steps:
        steps.append("venv-rebuild")
    steps.append("deps-install")
    return steps
