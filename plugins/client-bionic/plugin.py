"""LM Studio Bionic: keep the "lqvoren: <model> (local)" entry of its external-api-models.json in step with the server.

Only that one entry is touched (address, model name, context length, vision, and the API key when the server needs one).
Every other key, including CONSENT, stays exactly as it was; the program's ctx.write_json backs the file up first and keeps
its line endings. Details and how to undo: README.md.
"""
import json

from .merge import merge_entry, entry_name, is_ours

FILE = "%USERPROFILE%\\.lmstudio\\apps\\bionic\\external-api-models.json"
NEW_ENTRY_DEFAULTS = {"enabled": True, "comments": "Local inference service (synced by lqvoren).", "apiStyle": "chatCompletions",
                      "apiKey": None, "maxOutputTokens": 8192, "reasoningLevels": ["low", "medium", "high"]}


class BadFile(ValueError):
    pass


def _read(ctx):
    """The parsed config, or None when the file does not exist; BadFile when it cannot be used."""
    raw = ctx.read_file(FILE)
    if raw is None:
        return None
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except ValueError as e:
        raise BadFile(f"external-api-models.json is not valid JSON ({e}); fix it before syncing")
    if not isinstance(doc, dict) or not isinstance(doc.get("models", {}), dict):
        raise BadFile("external-api-models.json has an invalid format")
    return doc


def _fields(server):
    f = {"baseUrl": server["base_url"], "model": server["model"], "maxContextLength": server["context"], "vision": bool(server["vision"])}
    if server.get("needs_key") and server.get("key"):
        f["apiKey"] = server["key"]
    return f


def _merge(doc, server):
    name = entry_name(server["model"])
    new_doc, old_name, changes = merge_entry(doc, name, _fields(server), NEW_ENTRY_DEFAULTS)
    return name, new_doc, old_name, changes


def detect(ctx):
    path = ctx.expand(FILE)
    try:
        doc = _read(ctx)
    except BadFile as e:
        return {"installed": True, "path": path, "reason": str(e)}
    if doc is None:
        return {"installed": False, "path": path, "reason": "Bionic's external model config file was not found (is "
                                                            "LM Studio Bionic installed?)"}
    return {"installed": True, "path": path, "consent": doc.get("CONSENT") is True}


def status(ctx, server):
    try:
        doc = _read(ctx)
    except BadFile as e:
        return {"state": "conflict", "message": str(e)}
    if doc is None:
        return {"state": "not_installed", "message": "Bionic's external model config file was not found"}
    _, _, old_name, changes = _merge(doc, server)
    warnings = [] if doc.get("CONSENT") is True else ["CONSENT in the Bionic file is not true: Bionic will not use "
                                                      "external models. You must change this item yourself in the "
                                                      "file; the plugin will not do it for you."]
    if not changes and not old_name:
        return {"state": "synced", "message": "Already up to date", "warnings": warnings}
    return {"state": "needs_sync", "message": f"{len(changes)} changes to sync" + (", the entry will be renamed" if old_name else ""), "warnings": warnings}


def plan(ctx, server):
    doc = _read(ctx)
    if doc is None:
        raise BadFile("Bionic's external model config file was not found")
    name, new_doc, old_name, changes = _merge(doc, server)
    warnings = [] if doc.get("CONSENT") is True else ["CONSENT in the Bionic file is not true: Bionic will not use "
                                                      "external models. You must change this yourself; the plugin "
                                                      "will not do it for you."]
    return {"files": [FILE], "entry": name, "renamed_from": old_name, "warnings": warnings,
            "changes": [{"key": k, "old": o, "new": n} for k, o, n in changes],
            "state": {"doc": new_doc, "name": name}}


def apply(ctx, server, plan):
    if not plan["changes"] and not plan["renamed_from"]:
        return {"written": [], "message": "No changes, no files written"}
    res = ctx.write_json(FILE, plan["state"]["doc"])
    return {"written": [res["path"]], "backup": res["backup"],
            "message": f"\"{plan['state']['name']}\" changed {len(plan['changes'])} items; reload or restart Bionic afterwards"}


def remove(ctx):
    doc = _read(ctx)
    if doc is None:
        return {"message": "File does not exist, nothing to undo"}
    models = doc.get("models") or {}
    key = next((k for k in models if is_ours(k)), None)
    if key is None:
        return {"message": "The file has no entries added by this plugin"}
    doc["models"] = {k: v for k, v in models.items() if k != key}
    res = ctx.write_json(FILE, doc)
    return {"written": [res["path"]], "backup": res["backup"], "message": f'Deleted entry "{key}"; nothing else was '
                                                                          'touched'}
