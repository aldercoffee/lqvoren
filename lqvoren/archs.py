"""What each Basalt model architecture accepts, from the v0.6.0 docs (docs/models/index.md, docs/configuration/index.md).

This table is the fallback: what the installed engine says about a model file (capabilities.py, in the model's
"caps") wins. What no engine can be asked (memory sizes, parallel limits, efforts) is only here, so check it after a
Basalt upgrade. Unknown architectures still load: the launcher then shows every option and lets Basalt decide.
"""
from __future__ import annotations

import re

KIB = 1024

# kv_bytes: bytes per context position for each --kv value, the part that grows with --max-context
# (None where the docs give no figure; the estimate then says so instead of guessing).
ARCHS: dict[str, dict] = {
    "qwen4exp": {
        "label": "Qwen3.8-Flash-Next", "kv": ["fp16", "int8", "q4_0", "k8v4"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 8, "parallel_needs_kv": "int8",
        "vision": ["off", "dynamic"], "video": True,
        "efforts": ["none", "low", "medium", "high", "max"],
        "spec_default": 8, "kv_pool": False,
        "kv_bytes": {"fp16": None, "int8": None, "q4_0": None, "k8v4": None},
    },
    # Qwen4-35B-A3B: says `qwen4exp` like Flash-Next, but its own widths and limits (docs/models/qwen4-35b-a3b.md on main).
    # Not an architecture id of a model file: variant() picks it.
    "qwen4exp-a3b": {
        # the guide names int8 and fp16; the engine takes k8v4 too and ran with it (RTX 5060 Ti, 2026-12-05)
        "label": "Qwen4-35B-A3B", "kv": ["fp16", "int8", "k8v4"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 64,
        "vision": ["off", "dynamic"], "video": True,
        "efforts": ["none", "low", "medium", "high", "xhigh", "max"],
        "spec_default": 8, "kv_pool": False,
        # Memory, from the engine log of an RTX 5060 Ti 16 GB (0.7.0 main, one card, DFlash 2, 64 slots, 2026-12-05).
        # kv_bytes per position of one conversation, indexer and drafter included: int8 and k8v4 as the log counts them
        # ("elastic KV: ... the other N GiB of KV"); fp16 from the engine's pool sizes (decode/layer.cpp: 20,480 B of K/V)
        # plus the same 1,728 B the other two carry. Only the first 4,096 positions are backed at start.
        "kv_bytes": {"fp16": 22208, "int8": 12288, "k8v4": 9888}, "kv_initial_positions": 4096,
        # base: 15,885 MiB free before the start, 11,387 MiB before the expert cache was sized, less the first
        # conversation's state and first positions; other: "+494 MiB for what loads after"; slot_own: per conversation
        "vram_mib": {"base_mib": 4396.0, "other_mib": 494.0, "staging_mib": 0.0, "rings_mib": 0.0, "slot_own_mib": 63.7},
        # every expert stays page-locked in RAM, with 384 places to spare ("17.55 GiB page-locked cache complement")
        "ram_spare_blobs": 384,
        # most of the pack is the n-gram table, read from the disk as needed (docs/models/qwen4-35b-a3b.md)
        "table_on_disk": True,
        "min_engine": [0, 7, 0],
    },
    "deepseek41": {
        "label": "DeepSeek-V4.1-Flash", "kv": ["fp8", "fp16"], "kv_default": "fp8",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 8,
        "vision": ["off", "dynamic"], "video": False,
        "efforts": ["none", "low", "medium", "high", "max"],
        "spec_default": 6, "kv_pool": False,
        "kv_bytes": {"fp8": 920, "fp16": 3200},
    },
    "qwen35": {
        "label": "Qwen3.8-27B", "kv": ["fp16", "int8", "nvfp4"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 262144, "parallel_max": 32,
        "vision": ["off", "dynamic"], "video": True,
        "efforts": ["none", "low", "medium", "high", "max"],
        "spec_default": 16, "kv_pool": False, "dense": True,
        "kv_bytes": {"fp16": 64 * KIB, "int8": 33 * KIB, "nvfp4": 18 * KIB},
    },
    "hy4flash": {
        "label": "Hy4-flash", "kv": ["fp16", "fp8"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 8,
        "vision": ["off", "dynamic"], "video": False,
        "efforts": ["none", "low", "medium", "high", "max"],
        "spec_default": 6, "kv_pool": False,
        "kv_bytes": {"fp16": None, "fp8": None},
    },
    "inkling2": {
        "label": "Inkling 2 Mini", "kv": ["fp16", "fp8", "int8", "nvfp4"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 64,
        "vision": ["off", "dynamic"], "video": False,
        "efforts": ["none", "low", "medium", "high", "xhigh", "max"],
        "spec_default": 8, "kv_pool": True,
        # 8 full-attention visits + the drafter's full layer (4 KiB)
        "kv_bytes": {"fp16": 36 * KIB, "fp8": 20 * KIB, "int8": 22 * KIB, "nvfp4": 14 * KIB},
        # what the engine keeps on the card apart from experts and KV, and how big the caches start (docs/models/inkling2.md)
        "kv_initial_positions": 32768, "reserve_default_mib": 1024, "reserve_extra_mib": 256,
    },
    "ernie55": {
        "label": "ERNIE-5.5-Flash", "kv": ["fp8", "fp16"], "kv_default": "fp8",
        "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 8,
        "vision": ["off"], "video": False,
        "efforts": ["none", "low", "medium", "high", "max"],
        "spec_default": 8, "kv_pool": False,
        "kv_bytes": {"fp8": 4608, "fp16": 8909},
    },
    "gemma4": {
        "label": "Gemma 4", "kv": ["fp16", "fp8"], "kv_default": "fp16",
        "ctx_min": 1024, "ctx_max": 262144, "parallel_max": 8,
        "vision": ["off", "dynamic"], "video": False,
        "efforts": ["none"],
        "spec_default": None, "kv_pool": False,
        "kv_bytes": {"fp16": None, "fp8": None},
    },
}

UNKNOWN = {
    "label": "Unknown architecture", "kv": [], "kv_default": None, "ctx_min": 1024, "ctx_max": 1048576, "parallel_max": 64,
    "vision": ["off", "dynamic"], "video": False,
    "efforts": ["none", "low", "medium", "high", "xhigh", "max"], "spec_default": None, "kv_pool": False,
    "kv_bytes": {}, "unknown": True,
}


def variant(arch: str | None, kv: dict) -> str | None:
    """The ARCHS key for a model that shares an architecture id with another one, else None."""
    # Qwen4-35B-A3B has 2048-wide layers: Basalt 0.6.2 stops with "expert layout: ... blob is N B but its formats make M"
    sizes = (kv.get("qwen4exp.embedding_length"), kv.get("qwen4exp.expert_feed_forward_length"))
    if arch == "qwen4exp" and sizes == (2048, 512):
        return "qwen4exp-a3b"
    return None


def of(model: dict) -> dict:
    """info() for a scanned model file, with what the installed engine said about it (model["caps"]) on top."""
    a = info(model.get("arch_key") or model.get("arch"))
    caps = model.get("caps") or {}
    if caps.get("kv"):
        a["kv"] = list(caps["kv"])
        if a["kv_default"] and a["kv_default"] not in a["kv"]:
            a["kv_default"] = a["kv"][0]
    if caps.get("ctx_max"):
        a["ctx_max"] = caps["ctx_max"]
    if "images" in caps:
        a["vision"] = (a["vision"] if len(a["vision"]) > 1 else ["off", "dynamic"]) if caps["images"] else ["off"]
    if "video" in caps:
        a["video"] = caps["video"]
    return a


_LAYOUT_ERROR = re.compile(r"expert layout: layer \d+ blob is \d+ B but its formats make \d+")


def error_hint(message: str) -> str | None:
    """Plain words for an engine error that says little by itself."""
    if _LAYOUT_ERROR.search(message or ""):
        return "The engine cannot read the expert data in this model pack: the model is most likely newer than the selected Basalt version. Upgrade Basalt or use another model."
    return None


def info(arch: str | None) -> dict:
    a = ARCHS.get(arch or "")
    return dict(a, id=arch) if a else dict(UNKNOWN, id=arch)


# What the launcher uses when a profile does not set `vram-reserve-mib` ("balanced"). 0 in a profile means "leave it to
# Basalt's own default" (the cautious ~1 GiB), so the key is then not written to the config at all.
DEFAULT_RESERVE_MIB = 512


def effective_reserve(arch_info: dict, entry: dict) -> float:
    """VRAM (MiB) the engine keeps free after loading: with a value (the launcher's default 512 when unset), that value
    plus what the model also keeps for kernels that load later (Inkling 2 Mini: 256 MiB, docs/models/inkling2.md#memory);
    0 means Basalt's own default."""
    v = entry.get("vram-reserve-mib")
    if v is None:
        v = DEFAULT_RESERVE_MIB
    if v:
        return float(v) + float(arch_info.get("reserve_extra_mib") or 0)
    return float(arch_info.get("reserve_default_mib") or 700)


def table() -> dict:
    return {k: dict(v, id=k) for k, v in ARCHS.items()}
