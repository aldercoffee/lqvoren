"""The parameter schema the UI renders and the config generator checks against.

`where` says which block of basalt_config.json takes the key (docs/configuration/index.md):
  server  -> the "server" block
  entry   -> a model entry (a server option a model takes)
  engine  -> an engine flag, written into each model entry
A value left unset is not written: Basalt's own default applies.
`archs`: the architectures the key applies to (None = all). `platform: "linux"`: refused on Windows.
`lossy`: changes the model's output. `level`: common (always visible) or advanced (in a collapsed group).
"""
from __future__ import annotations

FN = ["qwen4exp"]                       # Qwen3.8-Flash-Next
FN_27B = ["qwen4exp", "qwen35"]
LOSSY_ROUTING = ["qwen4exp", "ernie55"]

GROUPS = [
    {"id": "basic", "label": "Basics", "icon": "tune"},
    {"id": "thinking", "label": "Thinking & sampling", "icon": "psychology"},
    {"id": "memory", "label": "VRAM & shared GPU", "icon": "memory"},
    {"id": "network", "label": "Network & key", "icon": "lan"},
    {"id": "advanced", "label": "Advanced", "icon": "science"},
]

P = []


def p(key, label, group, where, type_, help_, **kw):
    d = {"key": key, "label": label, "group": group, "where": where, "type": type_, "help": help_,
         "archs": None, "level": "common", "lossy": False, "platform": None, "default": None}
    d.update(kw)
    P.append(d)


# ---- basic
p("alias", "Model alias", "basic", "entry", "text",
  "Model name reported by the API (use this in the client model field). Leave blank to use the name from the model "
  "file.", per_model=True)
p("port", "Port", "basic", "server", "int", "TCP port the inference engine listens on.", min=1024, max=65535, default=8080)
p("max-context", "Context length", "basic", "engine", "ctx",
  "Maximum context (tokens). All concurrent requests share it; the KV cache grows with it, and when VRAM is short, more "
  "experts fall back to RAM and are computed by the CPU (slower).",
  default=8192, per_model=True)
p("kv", "KV cache precision", "basic", "engine", "enum",
  "Storage format for the KV cache. Available values vary by model; fp8 / int8 save roughly half the VRAM.", options_from="kv", per_model=True)
p("parallel", "Concurrent requests", "basic", "entry", "int",
  "How many requests are handled at once; further ones wait their turn, and unset means 1. "
  "Each of them can use the whole context. Some models require a particular KV cache precision when this is above 1; "
  "you are told before starting if it does not match.",
  min=1, max=64, default=1, per_model=True)
p("vision", "Image input", "basic", "entry", "enum",
  "Image input mode. dynamic: encoded in the engine, borrowing the expert cache, not resident in VRAM. Requires "
  "the model file to include a vision projection.",
  options_from="vision", default="off", per_model=True)
p("kv-pool", "KV shared pool", "basic", "entry", "bool",
  "All concurrent requests draw KV from one pool on demand (on by default). When off, "
  "each request lane reserves the full context KV.", archs=["inkling2"],
  default=True, level="advanced", per_model=True)

# ---- thinking and sampling
p("reasoning-effort", "Default reasoning effort", "thinking", "entry", "enum",
  "Used when a request does not specify a reasoning effort. If unset, the model's template decides.", options_from="efforts")
p("reasoning-budget-tokens", "Default thinking budget", "thinking", "entry", "int",
  "Thinking token budget when a request does not specify one; when reached, thinking ends and the answer begins (0 "
  "= unlimited). Must be less than the request's max_tokens.", min=0, default=0)
p("thinking-loop-tokens", "Thinking repeat cutoff", "thinking", "entry", "int",
  "End thinking after the same token repeats this many times consecutively during thinking (0 = off).", min=0, default=256, level="advanced")
p("answer-room", "Answer reserve", "thinking", "entry", "auto_int",
  "Output tokens reserved for the final thinking and the answer: auto or a fixed number (0 = none).", default="auto", level="advanced")
p("temperature", "temperature", "thinking", "entry", "float",
  "Default temperature (used when the request does not set one). 0 = greedy. If unset, use the model file's default.", min=0, max=5, step=0.05)
p("top-p", "top-p", "thinking", "entry", "float", "Nucleus sampling threshold, 0 < value <= 1 (1 = off).", min=0.01, max=1, step=0.01)
p("top-k", "top-k", "thinking", "entry", "int", "Keep only the K highest-probability tokens (0 or -1 = off).", min=-1, max=1000)
p("min-p", "min-p", "thinking", "entry", "float", "Discard tokens whose probability is below this multiple of the "
                                                  "highest one, 0-1 (0 = off).",
  min=0, max=1, step=0.01)
p("presence-penalty", "presence penalty", "thinking", "entry", "float", "Fixed penalty for tokens that have "
                                                                        "appeared in the window.",
  min=-2, max=2, step=0.05, level="advanced")
p("frequency-penalty", "frequency penalty", "thinking", "entry", "float", "Penalty that grows with occurrence count.",
  min=-2, max=2, step=0.05, level="advanced")
p("repetition-penalty", "repetition penalty", "thinking", "entry", "float", "Multiplicative penalty for tokens that "
                                                                            "have appeared, > 0 (1 = off).",
  min=0.01, max=3, step=0.01, level="advanced")
p("penalty-last-n", "Penalty window", "thinking", "entry", "int", "Number of tokens the penalty looks back (at most 4096).",
  min=0, max=4096, level="advanced")
p("seed", "Random seed", "thinking", "entry", "int", "Fixed random seed to make sampling reproducible.", level="advanced")
p("spec", "Speculative window", "thinking", "engine", "int",
  "At most N tokens per verification window (0 or 1 = disable the draft model). Default varies by model; does not "
  "change output.", min=0, max=16,
  level="advanced")

# ---- memory and GPU sharing
# which cards: one control (web/js/gpu-ui.js) edits the three keys; "part" ones have no row of their own
p("gpu", "Graphics cards", "memory", "entry", "gpus",
  "Which graphics cards the engine uses; the first is the main card. Unset means the first card only. With two or "
  "more, choose how they work together. Peer: the main card does the work and the others hold part of the model or "
  "read long prompts. Split: the model's layers are divided between the cards. Pool: each card runs its own copy and "
  "requests are shared out between them, so every card needs room for the whole model. Which of these a model can do, "
  "and on how many cards, depends on the model.", control="gpus")
p("gpu-mode", "How the cards work together", "memory", "entry", "text",
  "Needed with two or more graphics cards: peer, split or pool.", control="part")
p("gpu-share", "Card shares", "memory", "entry", "list",
  "Relative share of each graphics card, in the order they are listed (3,1). Unset: the engine decides. Only with two "
  "or more cards, and not with pool.", control="part")
p("vram-reserve-mib", "VRAM left after loading", "memory", "engine", "int",
  'How much free VRAM (MiB) to leave on the main GPU after models load, for graphs, temporary buffers, kernels '
  'used for the first time, and other programs (browser, ComfyUI). The less you leave, the more experts fit in '
  'VRAM and decoding is slightly faster; leave too little and other programs may have nowhere to go, and Windows '
  'will page VRAM into RAM and slow down.\nlqvoren defaults to "Balanced" (512 MiB). Choosing "Safe" leaves this '
  'parameter unset and lets the engine decide per model, usually more than 512 MiB. Some models reserve extra VRAM '
  'on top of this setting for kernels loaded later. Windows requires at least 256 MiB.',
  min=256, max=16384, step=64, unit="MiB", default=512,
  presets=[{"value": 0, "label": "Safe", "hint": "Not set: the engine's own default (varies by model)"},
           {"value": 512, "label": "Balanced", "hint": "Default, 512 MiB"},
           {"value": 256, "label": "Compact", "hint": "256 MiB, the Windows minimum", "warn_vision": True}])
p("idle-unload", "Idle unload", "memory", "entry", "int",
  "Unload the model and free VRAM after this many seconds idle (for ComfyUI); it loads again on the next request.", min=1, unit="seconds", per_model=True)
p("lazy", "Load on first request", "memory", "server", "bool", "Do not load the model at startup; load it when the first request "
                                                 "arrives.", default=False)
p("min-free-vram-mib", "Free VRAM needed to load", "memory", "entry", "int",
  "Load an unloaded model only when free VRAM is at least this much; otherwise return 503.", min=0, unit="MiB", level="advanced")
p("idle-sleep", "Idle sleep", "memory", "entry", "int", "Sleep after idle (free VRAM, keep RAM). Linux only; Windows "
                                                  "uses idle unload.",
  platform="linux", unit="seconds", level="advanced")
p("model-cache-mib", "Keep switched-out models in RAM", "memory", "server", "int",
  "With multi-model routing, keep switched-out models in RAM so switching back is faster. Not supported on Windows "
  "(Basalt refuses to start).",
  platform="linux", unit="MiB", level="advanced")
p("ram-reserve-mib", "RAM reserve", "memory", "engine", "int", "RAM reserved for other system programs (MiB), default "
                                                        "2048; 0 = reserve none and disable memory protection.",
  min=0, step=256, unit="MiB", level="advanced")
p("expert-cache", "Experts in VRAM", "memory", "engine", "auto_int",
  "Number of experts to keep in VRAM: auto uses all that fit; a number must fit exactly, otherwise startup is "
  "refused.", default="auto", level="advanced")
p("pool-workers", "CPU cores", "memory", "engine", "int",
  "How many CPU threads compute the experts held in RAM, usually one thread per core. Auto: P-cores minus 1, plus "
  "half the E-cores (without E-cores, all cores minus 1). It only matters when some experts do not fit in VRAM and "
  "spill into RAM; the value suggested by auto-tuning works too.", min=1, max=128, control="cpu")
p("drafter", "MTP / draft model", "memory", "engine", "enum",
  "Which draft model speculative decoding uses. The draft model guesses the next few tokens and the main model "
  "verifies them in one pass, so generation is faster with the same output. Default: the engine decides. MTP: the "
  "draft layers built into the model file. DFlash 2: a separate draft model. Off: no draft model is loaded, which "
  "saves VRAM but makes generation slower, especially structured output. Only the options the selected model "
  "supports are listed.", options_from="drafters", per_model=True)
p("prompt-cache", "Conversation checkpoints", "memory", "engine", "int", "Checkpoints kept per conversation (default 6; 0 = read the "
                                                       "prompt from scratch each time).",
  min=0, level="advanced")
p("checkpoint-pool-mib", "Checkpoint memory pool", "memory", "engine", "int", "Locked-page memory shared by checkpoints across all "
                                                              "request lanes (default 4096 MiB).",
  min=0, step=256, unit="MiB", level="advanced")
p("conversation-cache-mib", "Conversation cache (RAM)", "memory", "engine", "int", "RAM budget for staging idle conversations (0 = "
                                                                   "off).",
  min=0, step=256, unit="MiB", level="advanced")
p("conversation-cache-disk-mib", "Conversation cache (disk)", "memory", "engine", "int",
  "Budget for saving conversations to disk; long conversations can resume after restart (0 = off).", min=0, step=1024, unit="MiB", level="advanced")

# ---- network
p("open", "Open web page when ready", "network", "server", "bool", "After the model loads, the inference engine opens its web UI.", default=False)
p("allowed-host", "Allowed Host names", "network", "server", "list", 'Extra accepted Host headers (for example, LAN '
                                                             'hostnames); "*" disables the check.',
  level="advanced")
p("cors-origin", "CORS origins", "network", "server", "list", "Allow these web origins to call /v1/*.", level="advanced")
p("max-payload-mib", "Request size limit", "network", "server", "int", "Maximum request body (MiB, default 256).", min=1, unit="MiB",
  level="advanced")

# ---- advanced
p("fit-max-tokens", "Shrink max_tokens automatically", "advanced", "entry", "bool", "Automatically reduce max_tokens when it "
                                                                    "exceeds the remaining context instead of "
                                                                    "returning 400.",
  default=False)
p("grammar", "Grammar constraints", "advanced", "entry", "bool", "Constrain tool calls and JSON output to their schema in the "
                                                  "engine (default on).", default=True)
p("debug", "Debug log", "advanced", "server", "bool", "One log line per request, and output the model's raw text.", default=False)
p("request-lines", "Request summaries", "advanced", "server", "bool", "Print a summary of each request to standard output.", default=False)
p("video-max-tokens", "Video token limit", "advanced", "entry", "int", "Maximum image tokens used by all frames in a "
                                                                 "video (64-65536).",
  min=64, max=65536, archs=FN_27B)
p("suffix-draft", "Prompt lookup draft", "advanced", "engine", "int", "Draft from earlier repeated fragments in the context (0 "
                                                          "= use only the draft model).", min=0,
  archs=FN_27B)
p("kv-resident", "KV cells kept resident in VRAM", "advanced", "engine", "int", "Keep only N KV cells in VRAM and the rest in pinned "
                                                           "RAM (0 = all in VRAM). Saves VRAM without changing the "
                                                           "output, but decoding may be slower. Some models have a "
                                                           "minimum and refuse to start below it.",
  min=0, archs=FN_27B)
p("rope-scaling", "RoPE extension", "advanced", "engine", "enum", "Extend beyond training length: none / linear / yarn. "
                                                           "Changes rotation at all positions.",
  options=["none", "linear", "yarn"], archs=FN_27B)
p("rope-scale", "RoPE extension multiplier", "advanced", "engine", "float", "Multiplier for linear / yarn.", min=1, step=0.5, archs=FN_27B)
p("draft-experts", "Number of draft experts", "advanced", "engine", "enum", "How many experts the draft model keeps at each stage (0 "
                                                          "= all).",
  options=["32", "64", "96", "128", "0"], archs=["deepseek41"])
p("no-prompt-skip", "Disable prompt skipping", "advanced", "engine", "bool", "Run every row through all layers: slower, "
                                                             "mathematically identical.", archs=["deepseek41"])
p("prefill", "Prompt chunking", "advanced", "engine", "text", "auto, auto:N (8192 / 16384 / 32768), or a token count.", archs=FN)
p("prefill-cpu-share", "Prompt CPU share", "advanced", "engine", "float", "Share of CPU computation in streaming prompt "
                                                                    "experts (default 0.6).",
  min=0, max=1, step=0.05, archs=FN)
p("resident-experts", "Experts resident in locked-page memory", "advanced", "engine", "bool", "Experts that do not fit in the GPU are placed in "
                                                                "locked-page memory.", archs=FN)
p("mmap-experts", "Experts use file mapping", "advanced", "engine", "bool", "Use file mapping instead of an in-memory copy; the "
                                                           "first few rounds are slower after restart.", archs=FN)
p("relaxed-drafting", "Loose draft", "advanced", "engine", "num_or_true",
  "Accept the draft whenever the model gives it probability ≥ P during sampling. Faster, but no longer the exact "
  "sampling distribution.", min=0, max=1, step=0.05, archs=FN, lossy=True)
p("route-tail-skip", "Skip trailing experts", "advanced", "engine", "num_or_true",
  "Skip experts ranked R and later that are not on any GPU. Faster, but lower accuracy than the original model.", min=1, max=9, step=1, archs=LOSSY_ROUTING, lossy=True)
p("route-prior", "Bias routing toward VRAM experts", "advanced", "engine", "num_or_true",
  "Add LAMBDA to the routing logits of experts already on the GPU. Faster, but lower accuracy than the original "
  "model.", min=0, max=16, step=0.5, archs=LOSSY_ROUTING,
  lossy=True)

BY_KEY = {d["key"]: d for d in P}
SERVER_KEYS = {d["key"] for d in P if d["where"] == "server"}
# keys the launcher manages itself, never typed as plain parameters
MANAGED = {"host", "model", "api-key", "api-key-file", "config"}


def schema() -> dict:
    return {"groups": GROUPS, "params": P}
