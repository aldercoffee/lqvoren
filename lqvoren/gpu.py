"""GPU readings from nvidia-smi (cached for a second so many clients cost one call)."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FIELDS = ["index", "name", "driver_version", "memory.total", "memory.used", "memory.free", "temperature.gpu",
          "power.draw", "power.limit", "utilization.gpu", "pcie.link.gen.current", "pcie.link.width.current"]
CAP_FIELD = "compute_cap"        # drivers before R510 do not know it: the query then falls back without it
_lock = threading.Lock()
_cache: tuple[float, dict] = (0.0, {})


def _num(s: str):
    s = s.strip()
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


def query(max_age: float = 1.0) -> dict:
    global _cache
    with _lock:
        if time.monotonic() - _cache[0] < max_age and _cache[1]:
            return _cache[1]
        exe = shutil.which("nvidia-smi")
        if not exe:
            res = {"ok": False, "error": "nvidia-smi not found (NVIDIA driver not installed?)", "gpus": []}
        else:
            try:
                fields = FIELDS + [CAP_FIELD]
                r = subprocess.run([exe, "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=6, creationflags=NO_WINDOW, errors="replace")
                if r.returncode != 0 and CAP_FIELD in (r.stdout + r.stderr):
                    fields = FIELDS
                    r = subprocess.run([exe, "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=6, creationflags=NO_WINDOW, errors="replace")
                gpus = []
                for line in r.stdout.strip().splitlines():
                    v = [x.strip() for x in line.split(",")]
                    if len(v) < len(fields):
                        continue
                    g = dict(zip(fields, v))
                    gpus.append({
                        "index": _num(g["index"]), "name": g["name"], "driver": g["driver_version"],
                        "compute_cap": g.get(CAP_FIELD),
                        "mem_total_mib": _num(g["memory.total"]), "mem_used_mib": _num(g["memory.used"]),
                        "mem_free_mib": _num(g["memory.free"]), "temp_c": _num(g["temperature.gpu"]),
                        "power_w": _num(g["power.draw"]), "power_limit_w": _num(g["power.limit"]),
                        "util_pct": _num(g["utilization.gpu"]),
                        "pcie": f"Gen{g['pcie.link.gen.current']} x{g['pcie.link.width.current']}",
                    })
                res = {"ok": bool(gpus), "error": None if gpus else (r.stderr.strip() or "nvidia-smi returned no GPU"),
                       "gpus": gpus}
            except (OSError, subprocess.TimeoutExpired) as e:
                res = {"ok": False, "error": f"nvidia-smi failed: {e}", "gpus": []}
        res["at"] = time.time()
        _cache = (time.monotonic(), res)
        return res


def apps() -> list[dict]:
    """Processes holding VRAM (pid, name, MiB). On Windows with WDDM, per-process figures are often N/A."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=6, creationflags=NO_WINDOW, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.strip().splitlines():
        v = [x.strip() for x in line.split(",")]
        if len(v) >= 3:
            out.append({"pid": _num(v[0]), "name": v[1], "mib": _num(v[2])})
    return out


# ---------------------------------------------------------------- can this card run Basalt?
# Only about Basalt, one engine among others: what it needs, said plainly. No plans or dates, and nothing outside lqvoren to
# point at: the way on is another engine of lqvoren's.
_BASALT_NEEDS = "Basalt runs on NVIDIA RTX 50 series and RTX PRO Blackwell cards (compute capability 12.0)."
OTHER_ENGINE = "Choose another engine for this profile on the Run page."


def indices(g: dict | None = None) -> list[int]:
    """The numbers of the cards in this computer, as nvidia-smi numbers them."""
    g = g or query()
    return [c["index"] for c in g.get("gpus") or [] if c.get("index") is not None]


def best_card(g: dict | None = None, platform: str | None = None) -> int:
    """The first card that can run Basalt, else the first card."""
    import sys
    from . import gpucap
    g = g or query()
    cards = g.get("gpus") or []
    for c in cards:
        if gpucap.classify(c.get("compute_cap"), platform or sys.platform) == "ok":
            return c["index"]
    return cards[0]["index"] if cards else 0


def probe_card() -> int:
    """The card to name when only asking the engine about a model (nothing is loaded)."""
    try:
        return best_card()
    except Exception:                                   # noqa: BLE001 (asking must not fail over this)
        return 0


def support(g: dict | None = None, platform: str | None = None, cards: list[int] | None = None,
            mode: str | None = None) -> dict:
    """Whether the cards of a run (`cards`, main first; the first card when None) can run Basalt, and if not, why.
    level: ok | warn (try it, it may work) | fail (Basalt will not start). Asked only when a profile uses Basalt."""
    import sys
    g = g or query()
    platform = platform or sys.platform
    if not g.get("ok") or not g.get("gpus"):
        return dict(level="fail", code="none", title="Basalt needs an NVIDIA graphics card",
                    why=f"No NVIDIA card was found on this computer. {_BASALT_NEEDS}", hint=OTHER_ENGINE)
    by_index = {c.get("index"): c for c in g["gpus"]}
    chosen = [by_index[i] for i in cards or [] if i in by_index] or [g["gpus"][0]]
    result = _judge(chosen[0], platform)
    for card in chosen[1:]:
        other = _judge(card, platform)
        if other["level"] == "ok":
            continue
        # an Ada card may serve as a peer in an engine built for it; only the engine knows
        if other["level"] == "fail" and mode == "peer" and card.get("compute_cap") == "8.9":
            other = dict(other, level="warn", title=f"{other['card']} needs an engine built for it",
                         why="An RTX 40 card can only help as a peer, and only in an engine version built with that "
                             "support. Starting will say so if this one is not.")
        if (other["level"] == "fail") > (result["level"] == "fail") or result["level"] == "ok":
            result = other
    able = best_card(g, platform)
    if result["level"] == "fail" and able not in (c.get("index") for c in chosen):
        spare = by_index.get(able) or {}
        if _judge(spare, platform)["level"] == "ok":
            # its own field: the interface translates whole sentences, so nothing is glued onto "why"
            result = dict(result, other=f"Another card here can run it: GPU {able}. Choose it under Graphics cards.")
    return result


def _judge(card: dict, platform: str) -> dict:
    """`support` for one card."""
    from . import gpucap
    name, cap = card.get("name") or "This GPU", card.get("compute_cap")
    code = gpucap.classify(cap, platform)
    d = {"card": name, "compute_cap": cap, "code": code}
    if code == "ok":
        return dict(d, level="ok", title=f"{name} can run Basalt", why=f"Compute capability {cap} (Blackwell).")
    if code in ("older", "blackwell_dc", "arm_only"):
        return dict(d, level="fail", title=f"Basalt can't run on {name}",
                    why=f"{_BASALT_NEEDS} {name} has compute capability {cap}.", hint=OTHER_ENGINE)
    if code == "newer":
        return dict(d, level="warn", title=f"{name} is newer than this Basalt version",
                    why=f"Compute capability {cap}. {_BASALT_NEEDS} A newer card may need a newer Basalt release: try it, "
                        "and if it doesn't start, update Basalt under Settings → Inference engines.")
    if code == "unsupported_os":
        return dict(d, level="fail", title="lqvoren runs Basalt on Windows only", why="Basalt is managed by lqvoren on Windows.",
                    hint=OTHER_ENGINE)
    return dict(d, level="warn", title=f"Can't read the compute capability of {name}",
                why="nvidia-smi didn't report a compute capability (driver too old?), so it isn't known whether Basalt can "
                    f"run on this card; you can try it. {_BASALT_NEEDS}")
