<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/wordmark/lqvoren-lockup-horizontal-dark.svg">
    <img src="assets/brand/wordmark/lqvoren-lockup-horizontal-light.svg" width="420" alt="lqvoren">
  </picture>
</h1>

<p align="center"><strong>AI shouldn't belong to the few. Everyone should be able to run their own AI server.</strong></p>

<p align="center"><a href="README.md">English</a> | <a href="README.zh-CN.md">简体中文</a></p>

> **This project is in early development.**

<p align="center"><img src="assets/readme/lqvoren-demo.gif" width="800" alt="lqvoren starting a model: the status card glows while it loads, then runs and answers a request; the Monitor page shows live speed and the expert map; the Models page shows what is trending on Hugging Face"></p>

lqvoren turns your Windows PC into a private AI server: pick a model, press Start, and apps on your computer or your network talk to it through standard AI APIs. Your data stays on the machine, and there is no subscription. Engines do the running, and you choose which one: llama.cpp for most graphics cards or the CPU alone, a server you already run, or, on an NVIDIA RTX 50 series card, [Basalt](https://github.com/jesdga95/basalt), which keeps the parts of a model that do not fit in VRAM in system RAM, so a 16 GB card can serve large mixture-of-experts models.

## What you need

You need 64-bit Windows 10 (1903 or later) or Windows 11, Python 3.10 or newer, and Git.

| Engine | Graphics card | Models | State |
| --- | --- | --- | --- |
| **Basalt** | NVIDIA GeForce RTX 50 series (Blackwell) only, driver R580 or newer, CUDA 13 runtime | `.basalt` packs | Fully supported |
| **llama.cpp** | NVIDIA (CUDA), AMD or Intel (Vulkan), or no graphics card at all | `.gguf` files | **Experimental: not yet tested with a real model** |
| **External service** | None on this PC | Whatever the other service offers | Forwards to an OpenAI-compatible server such as LM Studio or Ollama, here or elsewhere |

Memory and disk depend on the model: for large models on Basalt, plan on 32 GB of system RAM or more and 20 GB or more of disk per model.

## Get started

1. Download `lqvoren_beta_win.zip` from the [latest release](https://github.com/aldercoffee/lqvoren/releases/latest) and unzip it, or clone the repository:

   ```powershell
   git clone https://github.com/aldercoffee/lqvoren.git
   ```

   Then double-click `start-lqvoren.bat` in that folder. Downloaded engines, and by default models, go into the same folder.
2. Set up an engine in **Settings** → **Inference engines**: download Basalt or llama.cpp, or enter the address of a server you already run in a profile.
3. The first time, lqvoren asks where to keep your models. On the **Run** page, pick an engine and a model, then press **Start**.

To update, unzip the newest release over the old folder (your settings, engines and models stay), or run `git pull` if you cloned it.

Which models run depends on your engine version. See the [Basalt model guides](https://github.com/jesdga95/basalt).

## Your data

Everything of yours (settings, profiles, statistics, keys, paired devices, backups, plugins you added) is in the `data`
folder inside lqvoren, and nowhere else. Delete it and lqvoren starts as new; this cannot be undone. Engines are in
`engines`, and models stay in the folders you list under **Settings** (you can add several).

## What's inside

| Page | What it does |
| --- | --- |
| Run | Status, Start/Stop/Restart, engine switch, common settings, VRAM estimate (rough for llama.cpp). |
| Monitor | Basalt only: live generation speed, where the experts are, GPU health. |
| Requests | Basalt only: recent input, reasoning, output and tool calls, and an "answer now" button. |
| Statistics | Basalt only: token use, activity heatmap, speed trends, API-price comparison, electricity cost. |
| Models | Search Hugging Face for models your engines can read, with trending and new models below; resumable, checksummed downloads; plus your own model files. |
| Profiles | Saved sets of settings. |
| API | Address, model name, key, examples, LAN access. |
| Remote access | Devices, keys and pairing; reaching this computer from elsewhere with the Tailscale plugin. |
| Plugins | Turn plugins on and off, and delete them. |
| Logs | Program and engine logs. |
| Settings | Appearance, language (English or Chinese), folders, engines and their versions, environment check. |

- Works offline and sends no telemetry.
- Several graphics cards: choose which ones to use and how they work together — peer, split or a pool — as far as the engine version and the model allow. Not yet tested on a computer with more than one card.
- Unload the model when idle, so ComfyUI or games get the VRAM back.

<table>
  <tr>
    <td><img src="assets/readme/run.png" alt="Run page: a model running, with generation and prompt speed, VRAM and this machine's memory"></td>
    <td><img src="assets/readme/monitor.png" alt="Monitor page: decode and prefill speed, and where the model's experts are"></td>
  </tr>
  <tr>
    <td><img src="assets/readme/models.png" alt="Models page: trending and new models on Hugging Face, in the formats your engines read"></td>
    <td><img src="assets/readme/environment-check.png" alt="Environment check: what the chosen engine needs, checked on this computer"></td>
  </tr>
</table>

## Plugins

The engines (Basalt, llama.cpp, an external service) are part of lqvoren. Everything else is an optional plugin that you add only if you want it: download its zip from the [latest release](https://github.com/aldercoffee/lqvoren/releases/latest) (or from whoever publishes it), unzip it into lqvoren's `data\plugins` folder, then press **Rescan** on the **Plugins** page and turn it on.

Plugins are off until you turn them on, and lqvoren shows what a plugin is allowed to do first; an update that asks for more stays off until you agree. Only install plugins you trust; app plugins show the changes they want to make and keep a backup before writing.

| Plugin | What it does |
| --- | --- |
| Generic | Shows the address, model name and key with copy buttons, plus setup notes. Changes no files. |
| LM Studio Bionic | Adds this server to Bionic's external API models. |
| Tailscale | Remote access through your private network. |

## FAQ

**lqvoren says Basalt can't run on my graphics card.**
Basalt needs an NVIDIA Blackwell card (RTX 50 series, RTX PRO, and Blackwell data-center cards). Choose another engine for the profile on the Run page (llama.cpp runs on most graphics cards and on the CPU), or point lqvoren at a server you already run.

**The model doesn't fit in my VRAM.**
Expected for large models: Basalt keeps the rest in system RAM and runs it on the CPU, which is slower. Lower the context length or pick a smaller model.

**The port is already in use.**
Change the port in your profile, or turn on automatic port selection in Settings.

## Project

lqvoren is an independent project, not affiliated with the Basalt or llama.cpp projects. Each model has its own license, which you accept when you download it.
