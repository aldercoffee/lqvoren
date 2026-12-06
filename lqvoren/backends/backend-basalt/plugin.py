"""Basalt as a backend plugin (transitional).

The kernel still holds the Basalt-specific code (configgen, params, archs, estimate, calibration, modelfile, versions,
upgrade, tuning, hub, basalt_link): moving it here is the next migration step and goes module by module. Until then this
plugin states what Basalt can do, in the same shape as every other backend, and says "managed by the kernel" for the
parts that have not moved. Nothing here may be copied into a new backend: a new engine implements the real interface
(docs/plugin-api.md) - see backend-external.
"""


def support(ctx, hw):
    plat = (hw or {}).get("platform", "")
    if plat and not plat.startswith("win"):
        return {"level": "no", "reason": "lqvoren runs Basalt on Windows only", "alternatives": ["External OpenAI-compatible service"]}
    return {"level": "best", "reason": "Best on RTX 50 series (Blackwell); Basalt will refuse to start on other GPUs", "alternatives": ["External OpenAI-compatible service"]}


def capabilities(ctx):
    return {"service": False, "apis": ["chat_completions", "responses", "messages"], "vision": True, "multi_model": True,
            "answer_now": True, "idle_unload": True, "managed_by_kernel": True}


def model_formats(ctx):
    return {"formats": [".basalt"]}
