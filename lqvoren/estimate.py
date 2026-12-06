"""VRAM estimate: KV cache size for a context, and about how many experts end up in RAM (run by the CPU,
slower). Constants come from the docs and one measured Inkling 2 Mini run; a launch through the launcher replaces
them with that model's own measured figures (calibration.py).

Qwen4-35B-A3B has its own constants (archs.py) because the engine keeps all experts in RAM and most of the file is
a table read from disk."""
from __future__ import annotations

import math

from . import archs, calibration, sysmem

MIB = 2 ** 20

# Inkling 2 Mini on an RTX 5060 Ti 16 GB, kv fp8, 8192 context (engine log of 2026-12-01)
INKLING_DEFAULTS = {"base_mib": 2563.0, "other_mib": 2141.0, "staging_mib": 596.0, "rings_mib": 164.0,
                    "slot_own_mib": 125.7, "ram_blob_mib": 5.21}
GENERIC = {"other_mib": 1500.0, "staging_mib": 512.0, "rings_mib": 0.0, "slot_own_mib": 0.0}


def kv_mib(arch: dict, kv: str, positions: int, parallel: int, rings: float) -> float | None:
    per = (arch.get("kv_bytes") or {}).get(kv)
    if per is None:
        return None
    slots = 1 if arch.get("kv_pool") else parallel
    return rings + per * positions * slots / MIB


def estimate(model: dict, entry: dict, gpu_total_mib: float | None, gpu_free_mib: float | None,
             ram: dict | None = None, disk: dict | None = None, report_host: bool = True) -> dict:
    """`entry` is the model's merged settings (max-context, kv, parallel, vram-reserve-mib, vision). With
    `report_host` False, `out["host"]` holds only the experts that stay in RAM (no memory or disk verdict)."""
    a = archs.of(model)
    kv = entry.get("kv") or a.get("kv_default")
    ctx = int(entry.get("max-context") or 8192)
    parallel = int(entry.get("parallel") or 1)
    reserve = archs.effective_reserve(a, entry)
    cal = calibration.get(model)
    own_vram = a.get("vram_mib")
    if own_vram:
        k = dict(own_vram)
        source = "docs"
    elif model.get("arch") == "inkling2":
        k = dict(INKLING_DEFAULTS)
        source = "docs"
    else:
        k = dict(GENERIC, base_mib=(model.get("dense_bytes") or 0) / MIB + 600.0)
        source = "rough"
    if cal:
        k.update({x: cal[x] for x in ("base_mib", "other_mib", "staging_mib", "rings_mib", "slot_own_mib", "ram_blob_mib")
                  if cal.get(x) is not None})
        source = "measured"
    out = {"arch": a["id"], "arch_label": a["label"], "kv": kv, "max_context": ctx, "parallel": parallel,
           "reserve_mib": reserve, "source": source, "calibrated_at": cal.get("at") if cal else None,
           "gpu_total_mib": gpu_total_mib, "gpu_free_mib": gpu_free_mib, "notes": []}
    initial = min(ctx, a.get("kv_initial_positions") or ctx)
    kv_full = kv_mib(a, kv, ctx, parallel, k["rings_mib"])
    kv_start = kv_mib(a, kv, initial, parallel, k["rings_mib"])
    out["kv_mib"] = kv_full
    out["kv_start_mib"] = kv_start
    out["kv_per_position_bytes"] = (a.get("kv_bytes") or {}).get(kv)
    if kv_full is None:
        out["notes"].append(f"The docs don't give the per-position size for {a['label']} at kv={kv}, so KV can't be estimated"
                            if kv else "The KV cache format of this model is not known, so KV can't be estimated")
    experts_mib = (model.get("experts_bytes") or 0) / MIB
    total = model.get("expert_total") or 0
    blob = k.get("ram_blob_mib") or (experts_mib / total if total else None)
    out["experts_mib"] = experts_mib
    out["expert_total"] = total
    out["weights_mib"] = (model.get("dense_bytes") or 0) / MIB + experts_mib
    if gpu_free_mib is None or gpu_total_mib is None:
        out["notes"].append("Cannot read GPU information (nvidia-smi)")
        host_estimate(out, model, blob, ram, disk, a, k, report_host)
        return out
    plan_free = gpu_free_mib - k["base_mib"]
    out["plan_free_mib"] = plan_free

    def ram_experts(kv_now):
        if kv_now is None or not total or not blob:
            return None
        budget = plan_free - kv_now - k["slot_own_mib"] * parallel - reserve - k["other_mib"] - k["staging_mib"]
        need = experts_mib - max(0.0, budget)
        return max(0, min(total, math.ceil(need / blob))) if need > 0 else 0

    too_busy = False
    if own_vram:
        need = (k["base_mib"] + (kv_start or 0) + k["slot_own_mib"] * parallel + reserve + k["other_mib"]
                + k["staging_mib"])
        too_busy = gpu_free_mib < need
    if too_busy:
        out["ram_experts_start"] = out["ram_experts_full"] = None
        out["notes"].append(f"Only {gpu_free_mib / 1024:.1f} GiB of VRAM is free, which can't hold the model's resident part (about {need / 1024:.1f} "
                            "GiB), so the expert count can't be estimated; close programs using the GPU first")
    elif total:
        out["ram_experts_start"] = ram_experts(kv_start)
        out["ram_experts_full"] = ram_experts(kv_full)
        if out["ram_experts_full"] is not None:
            out["ram_share_full"] = out["ram_experts_full"] / total
        # bar segments, in MiB of the card
        on_card = experts_mib - (out["ram_experts_start"] or 0) * (blob or 0)
        out["bar"] = {"total": gpu_total_mib, "other": gpu_total_mib - gpu_free_mib, "base": k["base_mib"],
                      "experts": max(0.0, on_card), "kv": kv_start or 0, "reserve": reserve,
                      "spare": max(0.0, k["other_mib"] + k["staging_mib"] + k["slot_own_mib"] * parallel)}
    else:                                           # a dense model: everything must fit
        need = out["weights_mib"] + (kv_full or 0) + reserve + 1024
        out["fits"] = need <= gpu_free_mib
        out["bar"] = {"total": gpu_total_mib, "other": gpu_total_mib - gpu_free_mib, "base": out["weights_mib"],
                      "experts": 0, "kv": kv_full or 0, "reserve": reserve, "spare": 1024}
        if not out["fits"]:
            out["notes"].append("Weights + KV exceed free VRAM, so startup may fail; lower the context or use a "
                                "more efficient kv")
    host_estimate(out, model, blob, ram, disk, a, k, report_host)
    if source == "rough":
        out["notes"].append("This model has no measured data yet, so the result is an estimate; after starting it "
                            "once with lqvoren, it will be corrected from the actual logs")
    if own_vram and (entry.get("drafter") in ("mtp", "off") or entry.get("spec") == 0):
        out["notes"].append("These figures were measured with the default draft model; with another one, or with "
                            "drafting off, actual use will differ")
    if (a.get("kv_pool") or own_vram) and ctx > initial:
        out["notes"].append(f"KV starts out covering only the first {initial:,} positions and grows as the conversation "
                            "gets longer, pushing experts back into RAM")
    return out


def host_estimate(out: dict, model: dict, blob_mib: float | None, ram: dict | None, disk: dict | None,
                  arch: dict | None = None, k: dict | None = None, report: bool = True) -> None:
    """Memory and disk the model will take beyond the card, put into `out["host"]` (and its notes)."""
    start, full = experts_in_ram(out, blob_mib, arch or {}, k)
    if report:
        host_report(out, model, start, full, ram, disk, arch)
    else:
        out["host"] = {"experts_start_mib": start, "experts_full_mib": full}


def experts_in_ram(out: dict, blob_mib: float | None, arch: dict, k: dict | None) -> tuple[float | None, float | None]:
    """MiB of experts that stay in RAM, at startup and with the context full; None where it cannot be told."""
    start_n, full_n = out.get("ram_experts_start"), out.get("ram_experts_full")
    if blob_mib and start_n is not None and full_n is not None:
        start, full = start_n * blob_mib, full_n * blob_mib
    else:
        start = full = 0.0 if not out.get("expert_total") else None
    spare = arch.get("ram_spare_blobs")
    if spare and out.get("expert_total"):
        experts_mib = out.get("experts_mib") or 0.0
        if start_n == 0 and full_n == 0:
            start = full = 0.0
        else:
            small_card = (out.get("gpu_total_mib") is not None and k and k.get("base_mib") is not None
                          and out["gpu_total_mib"] < k["base_mib"] + experts_mib)
            if blob_mib and ((full_n or 0) > 0 or small_card):
                start = full = experts_mib + spare * blob_mib
            else:
                start = full = None
    return start, full


def host_report(out: dict, model: dict, start: float | None, full: float | None, ram: dict | None, disk: dict | None,
                arch: dict | None = None) -> None:
    """`out["host"]` for experts taking `start` / `full` MiB of RAM: what of that does not fit in the free RAM (it ends
    up in the page file on the disk, and is much slower), and the model file itself."""
    arch = arch or {}
    h = {"experts_start_mib": start, "experts_full_mib": full}
    if ram:
        commit = ram.get("commit_avail_mib", ram["avail_mib"] + ram["swap_avail_mib"])
        h.update(ram_total_mib=ram["total_mib"], ram_avail_mib=ram["avail_mib"],
                 swap_total_mib=ram["swap_total_mib"], swap_avail_mib=ram["swap_avail_mib"], commit_avail_mib=commit)
        if full is not None:
            h["spill_start_mib"] = max(0.0, start - ram["avail_mib"])
            h["spill_full_mib"] = max(0.0, full - ram["avail_mib"])
            if h["spill_full_mib"] > 0:
                over = h["spill_full_mib"]
                amount = f"{over / 1024:.1f} GiB" if over >= 1024 else f"{over:.0f} MiB"
                out["notes"].append(f"The experts don't fit in the free RAM: about {amount} will spill into the page "
                                    "file on disk and get noticeably slower; close other programs, or lower the "
                                    "VRAM reserve or shorten the context to keep more experts on the card")
            if h["spill_full_mib"] > 0 and full > commit:
                out["notes"].append("The excess does not fit even in virtual memory, so startup may fail")
    else:
        out["notes"].append("Cannot read memory information")
    size = model.get("size")
    h["model_file_mib"] = size / MIB if size else None
    if arch.get("table_on_disk"):
        h["table_on_disk"] = True
    if disk:
        h.update(disk_free_mib=disk["free_mib"], disk_total_mib=disk["total_mib"], disk_where=disk["where"])
    out["host"] = h


# ---------------------------------------------------------------- several graphics cards
# Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
PEER_RESERVE_MIB = 600.0   # VRAM a peer card keeps free (the engine's documented peer-reserve-mib default)
PEER_BUFFERS_MIB = 200.0   # a peer card's prompt buffers (documented, about)
SPLIT_STAGING_MIB = 512.0  # staging buffers an extra card needs in split mode (no published figure for it)

_SEVERAL_NOTE = "Estimate for several cards: not measured on real hardware, so treat it as a rough guide"
_POOL_NOTE = ("Each card loads its own copy of the model, so the RAM they need adds up; the card figures are for "
              "the card with the least room")
_DENSE_PEER_NOTE = "Peer cards add no room for this model: it has to fit on the main card"
_PEER_IDLE_NOTE = ("The main card already holds every expert, so a peer adds nothing; some models refuse to "
                     "start like that")


def _card_list(cards: list[dict]) -> list[dict]:
    """The `cards` field of the result, in the order given; the first one is the main card."""
    return [{"index": c.get("index"), "name": c.get("name"), "total_mib": c.get("total_mib"),
             "free_mib": c.get("free_mib"), "main": i == 0} for i, c in enumerate(cards)]


def _several_cards_note(out: dict) -> dict:
    """Put the multi-card warning at the start of `out["notes"]`, working on a copy of the list."""
    out["notes"] = list(out.get("notes") or [])
    out["notes"].insert(0, _SEVERAL_NOTE)
    return out


def _host_sum(per_card: list[dict], key: str) -> float | None:
    """A host figure added over all cards (a pool keeps one copy per card); None if any card cannot tell it."""
    total = 0.0
    for one in per_card:
        v = (one.get("host") or {}).get(key)
        if v is None:
            return None
        total += v
    return total


def _worst_card(per_card: list[dict], cards: list[dict]) -> int:
    """Which card gives the headline: the largest ram_experts_full, None counting as worst of all, and among
    equals the card with the least free memory."""
    def key(i: int) -> tuple:
        v = per_card[i].get("ram_experts_full")
        free = cards[i].get("free_mib")
        return (0 if v is None else 1, 0.0 if v is None else -v, math.inf if free is None else free)

    return min(range(len(per_card)), key=key)


def estimate_cards(model: dict, entry: dict, cards: list[dict], mode: str | None,
                   ram: dict | None = None, disk: dict | None = None) -> dict:
    """Estimate for a run over `cards` (the main card first); `mode` is "peer", "split" or "pool", None with a
    single card. The result is what estimate() gives, plus `mode` and `cards`."""
    cards = list(cards or [])
    info = _card_list(cards)

    if not cards:                                  # nothing to work with: a bare estimate
        out = estimate(model, entry, None, None, ram, disk)
        out["cards"], out["mode"] = [], None
        return out

    if len(cards) == 1:                            # one card: exactly the single-card estimate
        c = cards[0]
        out = estimate(model, entry, c.get("total_mib"), c.get("free_mib"), ram, disk)
        out["cards"], out["mode"] = info, None
        return out

    if any(c.get("total_mib") is None or c.get("free_mib") is None for c in cards):
        # A card whose memory cannot be read: only the card list and the mode survive.
        out = estimate(model, entry, None, None, ram, disk)
        out["cards"], out["mode"] = info, mode
        return _several_cards_note(out)

    if mode == "pool":
        # Every card holds its own full copy, so the card with the least room gives the headline.
        per_card = [estimate(model, entry, c["total_mib"], c["free_mib"], ram, disk, report_host=False)
                    for c in cards]
        i = _worst_card(per_card, cards)
        out = per_card[i]
        out["cards"], out["mode"] = info, mode
        out["bar_card"] = cards[i].get("index")
        for item, one in zip(info, per_card):
            item["ram_experts_full"] = one.get("ram_experts_full")
        out["notes"] = list(out.get("notes") or [])     # a copy, host_report appends to it
        host_report(out, model, _host_sum(per_card, "experts_start_mib"),
                    _host_sum(per_card, "experts_full_mib"), ram, disk, archs.of(model))
        out["notes"].append(_POOL_NOTE)
        return _several_cards_note(out)

    sum_total = sum(c["total_mib"] for c in cards)
    sum_free = sum(c["free_mib"] for c in cards)
    main = cards[0]
    dense = not model.get("expert_total")
    # What one extra card costs besides the memory the model itself needs.
    if mode == "peer":
        overhead = float(entry.get("peer-reserve-mib") or PEER_RESERVE_MIB) + PEER_BUFFERS_MIB
    elif mode == "split":
        overhead = archs.effective_reserve(archs.of(model), entry) + SPLIT_STAGING_MIB
    else:
        overhead = 0.0
    # An extra card cannot cost more room than it has free itself.
    spent = sum(min(c["free_mib"], overhead) for c in cards[1:])

    if dense and mode == "peer":
        # A dense model sits on one card, so the peers add no capacity.
        out = estimate(model, entry, main["total_mib"], main["free_mib"], ram, disk)
        out["cards"], out["mode"] = info, mode
        out["notes"] = list(out.get("notes") or [])
        out["notes"].append(_DENSE_PEER_NOTE)
        return _several_cards_note(out)

    out = estimate(model, entry, sum_total, sum_free - spent, ram, disk)
    out["cards"], out["mode"] = info, mode
    if out.get("bar"):
        out["bar"]["other"] = sum_total - sum_free      # what the other programs hold
        out["bar"]["spare"] = out["bar"].get("spare", 0.0) + spent
    out["gpu_free_mib"] = sum_free
    out["gpu_total_mib"] = sum_total

    if mode == "peer" and not dense:
        alone = estimate(model, entry, main["total_mib"], main["free_mib"], ram, disk)
        if alone.get("ram_experts_full") == 0:
            out["notes"].append(_PEER_IDLE_NOTE)
        if "ram_experts_full" in alone and alone["ram_experts_full"] is None and model.get("expert_total"):
            # The main card cannot even hold the resident part of the model.
            out["ram_experts_start"] = out["ram_experts_full"] = None
            out.pop("bar", None)
            out.pop("ram_share_full", None)
            host_report(out, model, None, None, ram, disk, archs.of(model))
            for note in alone["notes"]:
                if note not in out["notes"]:
                    out["notes"].append(note)
    return _several_cards_note(out)
