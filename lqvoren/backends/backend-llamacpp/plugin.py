"""llama.cpp: where its Windows builds come from (GitHub Releases of ggml-org/llama.cpp).

engine_releases() says what can be downloaded (the kernel downloads, checks the SHA-256 and unpacks into
engines\\llamacpp\\<tag>\\<build>\\); process_spec() says how to start the installed llama-server.exe for a profile.
A profile keeps its settings in profile["engines"]["llamacpp"].
"""
import json
import re
import shlex
from pathlib import Path

API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=6"
BUILD = re.compile(r"^llama-(?P<tag>b\d+)-bin-win-(?P<variant>[a-z0-9.\-]+?)-x64\.zip$")
CUDART = re.compile(r"^cudart-llama-bin-win-cuda-(?P<ver>[0-9.]+)-x64\.zip$")
LABELS = {
    "cpu": ("CPU only", "Works on any computer; slowest"),
    "vulkan": ("Vulkan (NVIDIA / AMD / Intel graphics cards)", "Works with any graphics card; no CUDA install needed"),
    "rocm-10.0": ("AMD ROCm 10.0", "AMD graphics cards (newer)"),
    "sycl": ("Intel SYCL", "Intel graphics cards / integrated graphics"),
    "openvino-2026.4.1": ("Intel OpenVINO", "Intel CPU / graphics cards"),
}


def support(ctx, hw):
    plat = (hw or {}).get("platform", "")
    if plat and not plat.startswith("win"):
        return {"level": "no", "reason": "This plugin currently only offers Windows downloads", "alternatives": []}
    return {"level": "ok", "reason": "Works with NVIDIA, AMD, or Intel graphics cards or a CPU-only setup", "alternatives": []}


def capabilities(ctx):
    return {"service": False, "engine_download": True, "launchable": True, "apis": ["chat_completions"], "vision": None,
            "note": "Uses GGUF models; expert distribution on the monitoring page is Basalt-specific and not "
                    "available here.", "estimate": True,
            # how the launcher lays the settings out: cards (groups) and one control per field
            "groups": [{"id": "basic", "label": "Basics", "icon": "tune"}, {"id": "memory", "label": "VRAM & RAM", "icon": "memory"},
                       {"id": "advanced", "label": "Advanced", "icon": "construction", "collapsed": True}],
            "fields": [
                {"key": "model", "label": "Model file (.gguf)", "type": "model", "required": True},
                {"key": "context", "label": "Context length", "type": "ctx", "group": "basic", "default": 8192, "zero": "the model's maximum",
                 "help": "Context of all parallel requests together (-c), split between them. The longer it is, "
                         "the more VRAM the KV cache takes."},
                {"key": "parallel", "label": "Parallel requests", "type": "number", "group": "basic", "default": 1, "min": 1, "max": 64,
                 "help": "How many requests run at once (--parallel). The context is split between them."},
                {"key": "gpu_layers", "label": "Layers on the GPU", "type": "number", "group": "memory", "min": 0, "max": 10000,
                 "presets": [{"value": None, "label": "Automatic"}, {"value": 999, "label": "All"}, {"value": 0, "label": "CPU only"}],
                 "help": 'How many layers go on the GPU (-ngl); the rest run from RAM on the CPU. With "Automatic" '
                         'llama.cpp decides at start from the free VRAM.'},
                {"key": "alias", "label": "Model name (as clients see it)", "type": "text", "group": "advanced", "help": "Empty = the model file name (-a)."},
                {"key": "extra", "label": "Extra command-line arguments", "type": "text", "group": "advanced", "wide": True, "mono": True,
                 "help": "Added to the command line as written, e.g. --flash-attn on. Listen address, port, key "
                         "and model are set by lqvoren and cannot be given here."}]}


FIT_MARGIN_MIB = 1024       # llama.cpp's own default margin when it fits layers to the card (--fit-target)


def estimate(ctx, profile, env):
    """Rough memory figures from the model file's size and GGUF metadata. Compute buffers are not counted."""
    cfg = (profile.get("engines") or {}).get("llamacpp") or {}
    model = env.get("model") or {}
    if not model:
        return {"figures": [], "notes": ["Choose a .gguf model to see a VRAM and RAM estimate here."]}
    meta, size = model.get("meta") or {}, (model.get("size") or 0) / 2 ** 20
    arch = meta.get("general.architecture")
    get = lambda key: meta.get(f"{arch}.{key}")
    whole = lambda v: v if isinstance(v, int) and v > 0 else None
    layers = whole(get("block_count"))
    heads = whole(get("attention.head_count"))
    heads_kv = whole(get("attention.head_count_kv")) or heads
    embed = whole(get("embedding_length"))
    head_size = embed // heads if embed and heads else None
    key_len = whole(get("attention.key_length")) or head_size
    val_len = whole(get("attention.value_length")) or head_size
    max_ctx = whole(get("context_length"))
    try:
        context = int(cfg.get("context") if cfg.get("context") not in (None, "") else 8192)
        wanted = None if cfg.get("gpu_layers") in (None, "") else int(cfg["gpu_layers"])
    except (TypeError, ValueError):
        return {"figures": [], "notes": ["A setting is not a whole number."]}
    context = context or max_ctx or 0
    kv = None
    if layers and heads_kv and key_len and val_len and context > 0:
        kv = layers * context * heads_kv * (key_len + val_len) * 2 / 2 ** 20      # f16 keys and values
    notes = ["Estimated from the file size and GGUF metadata, without compute buffers (usually hundreds of MiB to "
             "several GiB); trust the engine log."]
    if kv is None:
        notes.append("This model's metadata is incomplete, so the KV cache cannot be computed.")
    if max_ctx and context > max_ctx:
        notes.append(f"Context exceeds the model's built-in maximum of {max_ctx}.")

    gpu = env.get("gpu") or {}
    total, free = gpu.get("total_mib"), gpu.get("free_mib")
    on_gpu = None
    if layers:
        per_layer = (size + (kv or 0)) / layers
        if wanted is not None:
            on_gpu = min(max(wanted, 0), layers)
        elif free is not None and per_layer > 0:
            on_gpu = max(0, min(layers, int((free - FIT_MARGIN_MIB) // per_layer)))
    share = on_gpu / layers if on_gpu is not None and layers else None

    figures = [{"label": f"KV cache (fp16 · context {context})" if context else "KV cache", "mib": kv}]
    if share is not None:
        figures.append({"label": "layers on the GPU" + (" (automatic, estimated)" if wanted is None else ""), "text": f"{on_gpu} / {layers}",
                        "warn": on_gpu < layers})
    out = {"figures": figures, "notes": notes}
    if share is None:
        notes.append("Free VRAM or the layer count could not be read, so the share on the GPU cannot be estimated.")
        return out
    weights_gpu, kv_gpu = size * share, (kv or 0) * share
    ram = size - weights_gpu + (kv or 0) - kv_gpu
    out["ram"] = f"About {_amount(ram)} in RAM (layers not put on the GPU); model file {_amount(size)}" if ram >= 1 else f"All in VRAM, barely any RAM used; model file {_amount(size)}"
    if total and free is not None:
        used = max(0, total - free)
        need = weights_gpu + kv_gpu
        out["vram"] = {"total": total, "segments": [
            {"tone": "other", "label": "Other programs", "mib": used}, {"tone": "weights", "label": "Model weights", "mib": weights_gpu},
            {"tone": "kv", "label": "KV cache", "mib": kv_gpu}, {"tone": "free", "label": "Left", "mib": max(0, free - need)}]}
        if need > free:
            out["warning"] = f'Needs {_amount(need)} VRAM, but only {_amount(free)} is free: startup may fail or be noticeably slower. Set the layer count to "Auto" or lower the context.'
    return out


def _amount(mib):
    return f"{mib / 1024:.1f} GiB" if mib >= 1024 else f"{mib:.0f} MiB"


# what the launcher decides itself: letting "extra" change these could open the engine to the network without a key
RESERVED = {"-m", "--model", "--host", "--port", "--api-key", "--api-key-file", "-a", "--alias"}


def _number(cfg, key, default, low, high, what):
    v = cfg.get(key)
    if v in (None, ""):
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be an integer") from None
    if not low <= n <= high:
        raise ValueError(f"{what} must be between {low} and {high}")
    return n


def preflight(ctx, profile, env):
    """Before a start: what about this computer stops llama.cpp (not the profile's own choices, which process_spec
    checks). lqvoren sends the user to the environment check with these."""
    cfg = (profile.get("engines") or {}).get("llamacpp") or {}
    installed = env.get("installed") or []
    if not installed:
        return {"problems": [{"id": "install", "label": "Engine", "detail": "llama.cpp is not installed yet",
                              "hint": "Download it under Settings → Inference engines."}]}
    ver = next((v for v in installed if v.get("folder") == cfg.get("version")), installed[0])
    if not any(Path(ver["path"]).rglob("llama-server.exe")):
        return {"problems": [{"id": "files", "label": "Engine", "detail": f"llama.cpp {ver.get('version')} has no llama-server.exe",
                              "hint": "Delete this version and download it again under Settings → Inference engines."}]}
    return {"problems": []}


def _variant(ver):
    """The build an installed version is (its component folder: cuda-12.4, vulkan, cpu ...). The install record lists
    what was unpacked, [{component, asset, ...}]; the folder holding llama-server.exe says it too."""
    for c in ver.get("components") or []:
        name = c.get("component") if isinstance(c, dict) else c
        if isinstance(name, str) and name and not name.startswith("runtime-"):
            return name
    for d in sorted(Path(ver["path"]).iterdir()) if Path(ver["path"]).is_dir() else []:
        if d.is_dir() and (d / "llama-server.exe").is_file():
            return d.name
    return ""


def env_check(ctx, profile, env):
    """The environment check for llama.cpp: every item, good ones too, for the profile's chosen version."""
    pre = preflight(ctx, profile, env)["problems"]
    if pre:
        return {"items": [dict(p, status="fail") for p in pre]}
    cfg = (profile.get("engines") or {}).get("llamacpp") or {}
    installed = env.get("installed") or []
    ver = next((v for v in installed if v.get("folder") == cfg.get("version")), installed[0])
    variant = _variant(ver)
    title = _label(variant)[0] if variant else "unknown build"
    items = [{"id": "version", "label": "llama.cpp", "status": "ok", "detail": f"{ver.get('version')} · {title}"}]
    hw = env.get("hw") or {}
    card = hw.get("gpu") or {}
    if variant.startswith("cuda-"):
        need = 580 if variant.startswith("cuda-13") else 528
        if card.get("vendor") != "nvidia":
            items.append({"id": "gpu", "label": "Graphics card for this build", "status": "fail",
                          "detail": "This build runs on NVIDIA cards only, and no NVIDIA card was found",
                          "hint": "Download the Vulkan or CPU build under Settings → Inference engines."})
        elif _driver_major(hw) < need:
            items.append({"id": "driver", "label": "NVIDIA driver for this build", "status": "fail",
                          "detail": f"Driver {card.get('driver')}; {title} needs {need} or newer",
                          "hint": "Update the NVIDIA driver, or download a build for an older CUDA."})
        else:
            items.append({"id": "driver", "label": "NVIDIA driver for this build", "status": "ok",
                          "detail": f"Driver {card.get('driver')} ({card.get('name')})"})
    model = str(cfg.get("model") or "").strip().strip('"')
    if not model:
        items.append({"id": "model", "label": "Model file", "status": "info", "detail": "No .gguf model chosen in the profile yet"})
    elif not Path(model).is_file():
        items.append({"id": "model", "label": "Model file", "status": "warn", "detail": f"Not found: {model}",
                      "hint": "Choose the model again on the Run page."})
    else:
        items.append({"id": "model", "label": "Model file", "status": "ok", "detail": model})
    return {"items": items}


def process_spec(ctx, profile, env):
    cfg = (profile.get("engines") or {}).get("llamacpp") or {}
    installed = env.get("installed") or []
    if not installed:
        raise ValueError("llama.cpp is not installed yet: download it under Settings → Inference engines")
    ver = next((v for v in installed if v.get("folder") == cfg.get("version")), installed[0])
    exe = next(iter(sorted(Path(ver["path"]).rglob("llama-server.exe"))), None)
    if exe is None:
        raise ValueError(f"llama.cpp {ver.get('version')} has no llama-server.exe; delete this version and download it again")
    model = str(cfg.get("model") or "").strip().strip('"')
    if not model:
        raise ValueError("No model file (.gguf) selected yet")
    if not model.lower().endswith(".gguf") or not Path(model).is_file():
        raise ValueError(f"GGUF model file not found: {model}")
    context = _number(cfg, "context", 8192, 0, 4_000_000, "Context length")
    parallel = _number(cfg, "parallel", 1, 1, 64, "Parallel requests")
    layers = _number(cfg, "gpu_layers", None, 0, 10_000, "GPU layers")
    alias = str(cfg.get("alias") or "").strip() or Path(model).stem
    argv = [str(exe), "-m", model, "--host", env["host"], "--port", str(env["port"]), "-c", str(context), "--parallel", str(parallel),
            "-a", alias]
    if layers is not None:
        argv += ["-ngl", str(layers)]
    extra = [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in shlex.split(str(cfg.get("extra") or ""), posix=False)]
    bad = [a for a in extra if a.split("=")[0] in RESERVED]
    if bad:
        raise ValueError(f"You can't put {bad[0]} in \"Other command-line arguments\": lqvoren decides that")
    return {"argv": argv + extra, "cwd": str(exe.parent), "health": "/health", "name": f"llama.cpp {ver.get('version')}",
            "model": alias, "context": context}


def model_formats(ctx):
    return {"formats": [".gguf"]}


def _label(variant):
    if variant.startswith("cuda-"):
        return (f"NVIDIA CUDA {variant[5:]}", "NVIDIA graphics cards; bundled runtime, no separate CUDA install "
                                              "needed")
    return LABELS.get(variant, (variant, ""))


def _driver_major(hw):
    try:
        return int(str(((hw or {}).get("gpu") or {}).get("driver", "0")).split(".")[0])
    except ValueError:
        return 0


def engine_releases(ctx, hw):
    r = ctx.http("GET", API, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    if r["status"] == 403:
        raise ValueError("GitHub is temporarily limiting queries (60 per hour); try again later")
    if r["status"] != 200:
        raise ValueError(f"GitHub returned HTTP {r['status']}")
    nvidia = ((hw or {}).get("gpu") or {}).get("vendor") == "nvidia"
    want_cuda = "cuda-13.5" if _driver_major(hw) >= 580 else "cuda-12.4"
    out = []
    for rel in json.loads(r["text"]):
        if rel.get("draft"):
            continue
        assets, cudart = [], {}
        for a in rel.get("assets") or []:
            m = CUDART.match(a["name"])
            if m:
                cudart["cuda-" + m["ver"]] = a
        for a in rel.get("assets") or []:
            m = BUILD.match(a["name"])
            if not m or m["variant"] in ("cpu-arm64", "opencl-adreno-arm64") or m["variant"].endswith("arm64"):
                continue
            variant = m["variant"]
            title, note = _label(variant)
            item = {"id": variant, "group": "build", "component": variant, "label": title, "note": note, "name": a["name"],
                    "url": a["browser_download_url"], "size": a["size"], "sha256": (a.get("digest") or "").removeprefix("sha256:") or None}
            rt = cudart.get(variant)
            if variant.startswith("cuda-") and rt:
                rid = "runtime-" + variant
                assets.append({"id": rid, "group": None, "hidden": True, "component": variant, "label": f"CUDA {variant[5:]} runtime", "name": rt["name"],
                               "url": rt["browser_download_url"], "size": rt["size"], "sha256": (rt.get("digest") or "").removeprefix("sha256:") or None})
                item["requires"] = [rid]
                item["note"] += " (bundled runtime)"
            assets.append(item)
        builds = [a for a in assets if a["group"] == "build"]
        pick = want_cuda if nvidia and any(b["id"] == want_cuda for b in builds) else ("vulkan" if any(b["id"] == "vulkan" for b in builds) else "cpu")
        for b in builds:
            b["recommended"] = b["id"] == pick
        if not builds:
            continue
        out.append({"tag": rel["tag_name"], "version": rel["tag_name"], "name": rel.get("name") or rel["tag_name"], "published": rel.get("published_at"),
                    "prerelease": False, "url": rel.get("html_url"), "notes": (rel.get("body") or "")[:3000], "assets": assets,
                    "groups": [{"id": "build", "label": "Version type", "default": pick, "required": True}]})
    return {"repo": "ggml-org/llama.cpp", "releases": out,
            "note": "llama.cpp releases almost hourly, so there is no stable vs prerelease split; installing the "
                    "latest is usually fine"}
