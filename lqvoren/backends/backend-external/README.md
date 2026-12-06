<!-- English translation drafted by the local Qwen4-35B-A3B, checked by Claude. -->
# External OpenAI-Compatible Service (backend-external)

Starts no engine. lqvoren's gateway forwards requests to the address you enter, so computers with **no GPU, or with the model already running elsewhere** can still use lqvoren's
key management, per-client statistics, request logs, and remote access.

## Usage

1. Plugins page → turn on "External OpenAI-Compatible Service".
2. In the parameter profile, set "Engine" to "External service" and enter the address (for example, LM Studio: `http://127.0.0.1:1234/v1`, Ollama: `http://127.0.0.1:11434/v1`);
   if a key is required, enter the key; "Default model name" can be left empty.
3. Click "Run": the gateway opens on the profile's port and forwards requests; the address used by clients (Bionic, phone, ...) stays the same.

When a profile uses it, **Settings → Environment check** shows whether the address is filled in and whether the service answers (it asks the service for its model list).

## What it does and doesn't do

- Only forwards, **does not convert protocols**: if the service doesn't support `/v1/messages`, that endpoint won't be available.
- Declared permissions: can access any address you enter (`network: ["*"]`), doesn't write files, doesn't run programs, doesn't open ports (the gateway is opened by the kernel).
- The external service's key is stored in the profile file (`data\profiles\`), and like other profile settings stays on this machine only.

## Testing

`python lqvoren\backends\backend-external\test_plugin.py`
