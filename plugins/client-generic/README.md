# Generic client (client-generic)

For any app that speaks the OpenAI or Anthropic API and that lqvoren has no plugin for. It changes no files: its card
on the API page shows copy buttons for the address, the model name and the key, and short notes on where each goes in
common apps.

## Usage

1. Plugins page → turn on "Generic (copy + instructions)".
2. API page → the card shows the base URL (the gateway's, which stays the same when you change engine or model), the
   model name and, when one is needed, the key.
3. Paste them into your app. A program on this computer needs no key; anything else needs a device token
   (Remote access page → Advanced, or "New key with options").

## What it does and doesn't do

- Declared permissions: none. It writes no files, runs no programs, uses no network and opens no ports.
- `status()` always answers "info": there is nothing to keep in sync.

## Testing

`python plugins\client-generic\test_plugin.py`
