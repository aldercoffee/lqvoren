"""Auto-tune (bin/basalt-probe) and benchmark (bin/basalt-bench) runs and their parsing."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import params as P
from . import paths

TUNABLE = ("pool-workers", "adapt-every", "adapt-swaps", "adapt-decay", "prefill-cpu-share", "expert-profile-save")
SUGGEST_RE = re.compile(r"--(" + "|".join(TUNABLE) + r")[ =]+([^\s,;]+)")


def engine_args(entry: dict) -> list[str]:
    """The engine flags of one generated model entry, as command-line words for probe and bench."""
    words: list[str] = []
    entry = dict(entry)
    # the cards, written as the engine program reads them; it has no "pool" (that is the server's), so then the main card
    cards, mode, share = (entry.pop(k, None) for k in ("gpu", "gpu-mode", "gpu-share"))
    if cards not in (None, "", []):
        cards = cards if isinstance(cards, list) else [cards]
        if mode == "pool":
            cards, mode, share = cards[:1], None, None
        words += ["--gpu", ",".join(str(n) for n in cards)]
        if mode:
            words += ["--gpu-mode", str(mode)]
        if share:
            words += ["--gpu-share", ",".join(str(n) for n in share)]
    for key, value in entry.items():
        d = P.BY_KEY.get(key)
        if key in ("model", "alias") or (d and d["where"] != "engine"):
            continue
        if value is True:
            words.append("--" + key)
        elif value is False or value is None:
            continue
        elif isinstance(value, list):
            words += ["--" + key, *map(str, value)]
        else:
            words += ["--" + key, str(value)]
    return words


def parse_probe(lines: list[str]) -> dict:
    """{"suggestions": {flag: value}, "rates": [...lines]}: the suggested values the probe printed."""
    sugg: dict[str, str] = {}
    in_block = False
    for line in lines:
        low = line.lower()
        if "suggest" in low:
            in_block = True
        if in_block or "suggest" in low:
            for k, v in SUGGEST_RE.findall(line):
                sugg[k] = v.strip().rstrip(".")
    if not sugg:                                    # a probe that prints them without a heading
        for line in lines:
            for k, v in SUGGEST_RE.findall(line):
                sugg[k] = v.strip().rstrip(".")
    rates = [ln for ln in lines if re.search(r"t/s|tok/s|GB/s|GiB/s", ln)]
    return {"suggestions": sugg, "highlights": rates[-20:]}


def apply_suggestions(profile: dict, sugg: dict) -> dict:
    """Suggested values go into the profile: schema keys into params, the rest into the extra engine flags."""
    prof = json.loads(json.dumps(profile))
    for k, v in sugg.items():
        val: object = v
        try:
            val = int(v)
        except ValueError:
            try:
                val = float(v)
            except ValueError:
                pass
        if k in P.BY_KEY:
            prof.setdefault("params", {})[k] = val
        else:
            prof.setdefault("extra", {})[k] = val
    return prof


def save_run(kind: str, meta: dict, lines: list[str], result: dict | None) -> Path:
    paths.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    f = paths.RUNS_DIR / f"{kind}-{stamp}.json"
    f.write_text(json.dumps({"kind": kind, "at": int(time.time()), "meta": meta, "result": result, "output": lines},
                            ensure_ascii=False, indent=1), encoding="utf-8")
    return f


def list_runs(kind: str | None = None) -> list[dict]:
    out = []
    for f in sorted(paths.RUNS_DIR.glob("*.json"), reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if kind and d.get("kind") != kind:
            continue
        out.append({"file": f.name, "kind": d.get("kind"), "at": d.get("at"), "meta": d.get("meta"),
                    "result": d.get("result")})
    return out[:100]


def parse_bench(lines: list[str]) -> dict:
    """Pull the per-fixture decode rates from the bench table (rows naming conv / struct / prose and a t/s figure)."""
    rows = {}
    for ln in lines:
        m = re.search(r"\b(conv|struct|prose|prefill[\w-]*|\d+k?)\b.*?([\d.]+)\s*t/s", ln)
        if m:
            rows[m.group(1)] = float(m.group(2))
    return {"rates": rows}
