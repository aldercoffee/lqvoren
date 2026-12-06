# Changelog

All notable changes to lqvoren. Versions follow `vX.Y.Z`; while the first number is 0, anything may still change.

## [Unreleased]

- **Fixed:** starting lqvoren while another lqvoren installation (another folder) was on its port opened
  that other one's page. Now only the same installation is taken for itself; otherwise lqvoren starts on the next
  free port and says so.

## [0.1.0] — 2026-12-06

The first public beta.

- **A private AI server on Windows**: pick an engine and a model, press Start; apps on this computer or your network
  connect through one fixed address (OpenAI and Anthropic compatible APIs), whatever engine or model runs behind it.
- **Engines**: Basalt (NVIDIA RTX 50 series, large mixture-of-experts models on a 16 GB card), llama.cpp (GGUF models
  on most graphics cards or the CPU), or a server you already run.
- **Models**: search Hugging Face for models your engines can read, with trending and new models; resumable downloads
  checked by SHA-256; the license shown before downloading.
- **Gateway**: keys and per-device tokens, rate limits, request records and usage statistics for every engine.
- **Remote access** through your own Tailscale network only: no port is opened to the internet.
- **Monitor, Requests and Statistics** pages for Basalt: live speed, experts, hardware, token use and electricity cost.
- **Environment check** before every start, with one-click repair; one-click restart of lqvoren.
- **Plugins** for engines, app connections and remote access: off by default, permissions shown before they are on.
- English and Chinese interface; works offline; no telemetry.
