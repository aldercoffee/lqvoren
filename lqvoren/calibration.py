"""Reads the engine log's planning lines and keeps what they say per model, so the VRAM estimate is corrected by
real runs: after startup the engine log, not the guess, has the last word."""
from __future__ import annotations

import re
import time

from . import archs, paths
from .jsonstore import read_json, write_json

FILE = paths.CACHE_DIR / "calibration.json"
GIB = 1024.0  # MiB per GiB

PATTERNS = [
    ("card_plan", re.compile(r"card plan: ([\d.]+) GiB free; experts ([\d.]+) GiB, the slots' own ([\d.]+) GiB "
                             r"\(([\d.]+) MiB each\), shared and spare ([\d.]+) GiB(?:, the least pool ([\d.]+) GiB)?")),
    ("experts", re.compile(r"experts: (\d+) of (\d+) in RAM \(([\d.]+) GiB[^)]*\), ([\d.]+) GiB on the card"
                           r"(?: with (\d+) MiB of prompt staging)?")),
    ("experts_all", re.compile(r"experts: all (\d+) on the card|every expert on the card")),
    ("kv_pool", re.compile(r"KV pool: (\d+) MiB, (\d+) positions across the (\d+) slot")),
    ("weights", re.compile(r"weights on the GPU: dense ([\d.]+) GiB, experts ([\d.]+) GiB")),
    ("workers", re.compile(r"experts in RAM run on the CPU: (\d+) pool workers")),
    ("static_spill", re.compile(r"static spill: (\d+) of (\d+) RAM experts copied back")),
    ("copies", re.compile(r"expert copies \d+ -> (\d+) .*?; (\d+) MiB free")),
    ("free_loaded", re.compile(r"(\d+) MiB of VRAM free with everything loaded")),
    ("ssd", re.compile(r"(\d+) experts on SSD \(([\d.]+) GiB\)")),
]


def parse_engine_line(line: str) -> dict | None:
    for name, rx in PATTERNS:
        m = rx.search(line)
        if not m:
            continue
        g = m.groups()
        if name == "card_plan":
            return {"plan_free_mib": float(g[0]) * GIB, "experts_mib": float(g[1]) * GIB,
                    "slots_mib": float(g[2]) * GIB, "slot_own_mib": float(g[3]),
                    "shared_spare_mib": float(g[4]) * GIB, "least_pool_mib": float(g[5] or 0) * GIB}
        if name == "experts":
            ram, total = int(g[0]), int(g[1])
            ram_mib = float(g[2]) * GIB
            return {"ram_experts": ram, "expert_total": total, "ram_experts_mib": ram_mib,
                    "card_experts_mib": float(g[3]) * GIB, "staging_mib": float(g[4] or 0),
                    "ram_blob_mib": ram_mib / ram if ram else None}
        if name == "experts_all":
            return {"ram_experts": 0}
        if name == "kv_pool":
            return {"kv_pool_mib": float(g[0]), "kv_positions": int(g[1]), "kv_slots": int(g[2])}
        if name == "weights":
            return {"dense_gpu_mib": float(g[0]) * GIB}
        if name == "workers":
            return {"pool_workers": int(g[0])}
        if name == "static_spill":
            return {"copied_back": int(g[0])}
        if name == "copies":
            return {"copies_now": int(g[0]), "free_now_mib": int(g[1])}
        if name == "free_loaded":
            return {"free_after_load_mib": int(g[0])}
        if name == "ssd":
            return {"ssd_experts": int(g[0]), "ssd_gib": float(g[1])}
    return None


def save_run(info: dict, actual: dict) -> None:
    """Derive the estimate's constants from one run and keep them for its main model."""
    models = info.get("models") or []
    if not models or "plan_free_mib" not in actual or len(info.get("cards") or []) > 1:
        return                  # the estimate's constants are for one card: a run on several does not measure them
    m = models[0]
    entry = (info.get("config") or {}).get("models", [{}])[0]
    a = archs.of(m)
    kv = entry.get("kv") or a.get("kv_default")
    per_pos = (a.get("kv_bytes") or {}).get(kv)
    reserve = archs.effective_reserve(a, entry)
    parallel = entry.get("max-running") or entry.get("parallel", 1)      # the name depends on the version
    c = {"at": int(time.time()), "kv": kv, "max_context": entry.get("max-context", 8192), "parallel": parallel,
         "reserve_mib": reserve}
    free0 = info.get("gpu_free_at_start_mib")
    if free0:
        c["base_mib"] = free0 - actual["plan_free_mib"]
    kv_pool = actual.get("kv_pool_mib", 0)
    if per_pos and actual.get("kv_positions"):
        c["rings_mib"] = max(0.0, kv_pool - per_pos * actual["kv_positions"] / 2 ** 20)
    if "card_experts_mib" in actual:
        slots = actual.get("slot_own_mib", 0) * parallel
        c["other_mib"] = actual["plan_free_mib"] - kv_pool - actual["card_experts_mib"] - reserve - slots
        c["staging_mib"] = actual.get("staging_mib", 0)
        c["slot_own_mib"] = actual.get("slot_own_mib", 0)
    if actual.get("ram_blob_mib"):
        c["ram_blob_mib"] = actual["ram_blob_mib"]
    c["observed"] = {k: actual.get(k) for k in ("ram_experts", "copied_back", "free_after_load_mib", "kv_pool_mib",
                                                 "kv_positions", "plan_free_mib")}
    data = read_json(FILE, {}, strict=True) or {}         # strict: never write back over a file that could not be read
    data[m.get("cache_id") or m.get("path")] = c
    write_json(FILE, data)


def get(model: dict) -> dict | None:
    data = read_json(FILE, {}) or {}
    return data.get(model.get("cache_id") or "") or data.get(model.get("path") or "")
