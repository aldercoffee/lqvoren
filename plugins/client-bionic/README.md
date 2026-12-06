<!-- English translation drafted by the local Qwen4-35B-A3B, checked by Claude. -->
# LM Studio Bionic Plugin

Add lqvoren's services to LM Studio Bionic's "external API models".

## Which file to change

`%USERPROFILE%\.lmstudio\apps\bionic\external-api-models.json` (this is the only one in the manifest's `writes`).
The format of this file is defined by Bionic itself: a top-level `CONSENT` (consent switch) and `models` (each key is a model entry).
For the actual file on this machine, see `sample-external-api-models.json` in the same directory (a sample for testing).

## What it does

- Adds or updates an entry named `lqvoren: <model name> (local)` in `models`: `baseUrl`, `model`, `maxContextLength`, `vision`;
  it writes `apiKey` as well when the service requires a key (open on the LAN). The remaining fields of a new entry (`apiStyle`, `maxOutputTokens`, `reasoningLevels`, and so on)
  use sensible defaults; these fields in existing entries are left as they are.
- If the model changes, the entry is renamed in place and not moved. An entry an earlier version wrote as
  `Basalt: <model name> (local)` is renamed the same way, so there is never a second one.
- **Only this one entry is changed.** Other entries, `CONSENT`, and the explanatory text in the file are left untouched.
- **It does not consent for you.** When `CONSENT` is not `true`, Bionic will not use external models; the plugin only shows a prompt in the interface, and you have to change it yourself.
- Before writing, it backs up to `data\backups\bionic\` (keeping the 10 most recent); it preserves the file's original line-ending style; after writing it reads the file back to verify, and restores from the backup if there is a mismatch.
- After the change, you need to reload or restart Bionic for it to take effect.

## How to undo

Before turning off the plugin in Settings, click "Revoke" on the card on the API page: this only removes the entry described above. You can also get back the original file from before the write from `data\backups\bionic\`.

## Testing

```powershell
python plugins\client-bionic\test_plugin.py
```

Runs `plan` / `apply` / `remove` in a temporary directory using the sample file, and checks that only the intended places were changed.
