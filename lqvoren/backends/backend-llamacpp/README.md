<!-- English translation drafted by the local Qwen4-35B-A3B, checked by Claude. -->
# llama.cpp (backend-llamacpp)

A general-purpose local inference engine. It accepts GGUF models and runs on NVIDIA / AMD / Intel GPUs as well as on CPU alone.

## What works now

**Settings → Inference engines** lists the recent releases on GitHub (`ggml-org/llama.cpp`) and recommends one build for your GPU:
CUDA 13.5 for NVIDIA driver 580 or newer, CUDA 12.4 for older drivers, and Vulkan otherwise. Click "Download and install":
resumable downloads, verification against the SHA-256 given on the release page, and extraction to `engines\llamacpp\<version>\<build>\` (the CUDA build extracts its runtime libraries into the same folder).
Older versions are kept and can be removed from the same card.

## Starting

On the engine switcher bar on the Run page, pick llama.cpp, pick a `.gguf` model (one found by scanning the model directory, or type a full path), and click Start.
lqvoren runs `llama-server.exe` (listening only on an internal local port; clients still connect to the gateway's fixed port) and uses `/health` to tell loading from ready.
You can set the context length, concurrency, the number of layers to put on the GPU, the model name, and other command-line arguments (`--host`, `--port`, `--api-key`, and so on are decided by lqvoren and cannot be set).
The VRAM estimate on the right is computed from the model file size and the GGUF metadata (weights split evenly across layers, KV cache at f16 with full attention); it **does not include compute buffers** and is for reference only.
**Not done / not verified yet**: this has not been run against a real llama-server with a real model (the tests use a fake engine); the expert distribution, request bodies, and similar items on the Monitor page are Basalt-specific.

## Environment check

When a profile uses llama.cpp, **Settings → Environment check** shows llama.cpp's items: which version and build are installed, whether a CUDA build has an NVIDIA card and a new enough driver (CUDA 13: 580 or newer), and whether the chosen model file is there.
Before every start the same check runs; if llama.cpp is missing or broken, nothing is started and the Run page goes to the environment check.

## Permissions

It only reaches `api.github.com`, `github.com`, and `*.githubusercontent.com` (to look up versions and download); it does not write to any of your other files; it only runs `llama-server.exe` inside its own engine folder.
Downloaded archives are only extracted into `engines\llamacpp\`.

## Tests

`python tests\test_launch.py` (startup, permissions, and the VRAM estimate, using a fake engine)
