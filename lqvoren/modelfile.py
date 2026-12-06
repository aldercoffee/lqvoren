"""Reads what the launcher needs from a .basalt file: the header's section table and the `meta` section.

Layout (docs/model-file.md, tools/model_file.py): a 64 KiB header, magic BASALTMF, version 2, then up to 511 entries
of (name, offset, size, sha256). Only the header and the meta section are read, never the weights.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import threading
from pathlib import Path

from . import archs, paths
from .jsonstore import read_json, write_json

MAGIC = b"BASALTMF"
HEADER = struct.Struct("<8sIIQ40s")
ENTRY = struct.Struct("<64sQQ32s16s")
HEADER_BYTES = 64 << 10
CACHE_FILE = paths.CACHE_DIR / "models.json"
_lock = threading.Lock()

SAMPLING_KV = {"general.sampling.temp": "temperature", "general.sampling.top_p": "top-p", "general.sampling.top_k": "top-k",
               "general.sampling.min_p": "min-p", "general.sampling.penalty_repeat": "repetition-penalty",
               "general.sampling.penalty_last_n": "penalty-last-n"}


class ModelFileError(Exception):
    pass


def read_sections(path: str) -> tuple[int, dict]:
    """(format version, {name: (offset, size, sha256 bytes)})."""
    with open(path, "rb") as f:
        head = f.read(HEADER_BYTES)
    if len(head) < HEADER.size or head[:8] != MAGIC:
        raise ModelFileError("Not a .basalt model file (bad file header)")
    magic, version, count, _end, _ = HEADER.unpack_from(head, 0)
    if count > (HEADER_BYTES - HEADER.size) // ENTRY.size:
        raise ModelFileError("File header corrupt: segment count is implausible")
    sections = {}
    for i in range(count):
        name, off, size, digest, _ = ENTRY.unpack_from(head, HEADER.size + i * ENTRY.size)
        sections[name.rstrip(b"\0").decode("utf-8", "replace")] = (off, size, digest)
    return version, sections


def _read(path: str, sec: tuple) -> bytes:
    off, size, _ = sec
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(size)


def _round(v):
    return round(v, 6) if isinstance(v, float) else v


def inspect(path: str) -> dict:
    """Everything the UI shows about one model file. Never raises: a bad file comes back with `error`."""
    p = Path(path)
    st = p.stat()
    out = {"path": paths.posix(p), "file": p.name, "size": st.st_size, "mtime": int(st.st_mtime), "error": None,
           # what the UI shows when the file cannot be read; replaced below when it can
           "name": p.stem, "arch": None, "arch_key": None, "arch_label": archs.UNKNOWN["label"], "arch_known": False}
    try:
        version, sections = read_sections(str(p))
        out["format_version"] = version
        out["sections"] = {k: v[1] for k, v in sections.items()}
        if version != 2:
            out["error"] = f"Model file format v{version}: this Basalt only reads v2 (convert with tools/migrations)"
        if "meta" not in sections:
            raise ModelFileError("Missing meta segment")
        meta = json.loads(_read(str(p), sections["meta"]))
        kv = meta.get("gguf_kv") or {}
        arch = meta.get("arch") or kv.get("general.architecture")
        key = archs.variant(arch, kv) or arch
        a = archs.info(key)
        out.update({
            "name": meta.get("name") or kv.get("general.name") or p.stem,
            "arch": arch, "arch_key": key, "arch_label": a["label"], "arch_known": not a.get("unknown"),
            "min_engine": a.get("min_engine"),
            "license": kv.get("general.license"),
            "context_length": kv.get(f"{arch}.context_length"),
            "layers": kv.get(f"{arch}.block_count"),
            "experts_per_layer": kv.get(f"{arch}.expert_count"),
            "experts_used": kv.get(f"{arch}.expert_used_count"),
            "has_vision": "vision/mmproj" in sections,
            # draft models the pack carries (--drafter picks one of these)
            "drafters": [n for n, there in (("mtp", any(k.startswith("mtp/") for k in sections)),
                                            ("dflash2", "dflash2" in sections)) if there],
            "has_drafter": any(k.startswith(f"{arch}.dspark.") or ".nextn" in k or "mtp" in k for k in kv),
            "sampling": {field: _round(kv[key]) for key, field in SAMPLING_KV.items() if kv.get(key) is not None},
            "cache_id": sections["meta"][2].hex()[:16],      # Basalt's ~/.cache/basalt/<id> folder
        })
        experts_bytes = sections.get("experts", (0, 0, b""))[1]
        out["experts_bytes"] = experts_bytes
        out["dense_bytes"] = sections.get("gguf", (0, 0, b""))[1]
        out["vision_bytes"] = sections.get("vision/mmproj", (0, 0, b""))[1]
        # experts.layout: a header line, then one line per layer that has routed experts
        if experts_bytes and "experts.layout" in sections and out["experts_per_layer"]:
            lines = [ln for ln in _read(str(p), sections["experts.layout"]).decode("utf-8", "replace").splitlines() if ln.strip()]
            expert_layers = max(0, len(lines) - 1)
            total = expert_layers * int(out["experts_per_layer"])
            out["expert_layers"] = expert_layers
            out["expert_total"] = total
            out["expert_blob_bytes"] = experts_bytes // total if total else None
    except (OSError, ValueError, ModelFileError, struct.error) as e:
        out["error"] = out.get("error") or f"Can't read model file: {e}"
    return out


def _key(st) -> str:
    return f"{st.st_size}:{int(st.st_mtime)}:5"          # the last number: raise it when inspect() learns something new


def scan(dirs: list[str], refresh: bool = False) -> dict:
    """{"models": [...], "other": [...]} for every .basalt in `dirs` (not recursive into huge trees: one level of
    sub-folders). `other` lists files Basalt cannot use (.gguf, .safetensors) so the UI can say why they are absent."""
    with _lock:
        cache = {} if refresh else (read_json(CACHE_FILE, {}) or {})
        models, other, seen, missing = [], [], set(), []
        for d in dirs:
            root = Path(d)
            if not root.is_dir():
                missing.append(d)
                continue
            candidates = list(root.glob("*.basalt")) + list(root.glob("*/*.basalt"))
            for f in sorted(candidates):
                key = paths.posix(f)
                if key in seen:
                    continue
                seen.add(key)
                st = f.stat()
                c = cache.get(key)
                if c and c.get("_k") == _key(st):
                    models.append({k: v for k, v in c.items() if k != "_k"})
                    continue
                info = inspect(str(f))
                cache[key] = dict(info, _k=_key(st))
                models.append(info)
            for pat in ("*.gguf", "*.safetensors"):
                for f in sorted(root.glob(pat))[:50]:
                    other.append({"path": paths.posix(f), "file": f.name, "size": f.stat().st_size,
                                  "why": "Basalt only reads .basalt model packs"})
        cache = {k: v for k, v in cache.items() if k in seen}
        write_json(CACHE_FILE, cache)
        return {"models": models, "other": other, "missing_dirs": missing}


def find(path: str, dirs: list[str]) -> dict | None:
    """One model's info by path (scanned folders first, else read directly)."""
    want = paths.posix(path)
    for m in scan(dirs)["models"]:
        if m["path"].lower() == want.lower():
            return m
    if os.path.isfile(path):
        return inspect(path)
    return None


def sha256_file(path: str, progress=None, cancelled=None) -> str:
    """The whole file's SHA-256 (minutes for a 20 GB pack); `progress(done, total)`."""
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            if cancelled and cancelled():
                raise InterruptedError("Cancelled")
            b = f.read(16 << 20)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                progress(done, total)
    return h.hexdigest()
