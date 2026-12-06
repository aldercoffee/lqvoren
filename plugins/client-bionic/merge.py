# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
"""Merge the entry this plugin keeps into a parsed JSON config dict."""
import copy

PREFIX, SUFFIX = "lqvoren: ", " (local)"
# names this plugin gave its entry before; such an entry is renamed in place, never duplicated:
OLD_PREFIXES = ("Basalt: ",)     # when the entry was named after one engine
OLD_SUFFIXES = (" (本地)",)       # when the interface's source language was Chinese


def entry_name(model: str) -> str:
    return f"{PREFIX}{model}{SUFFIX}"


def is_ours(key) -> bool:
    """Whether a models key is the entry this plugin keeps, under its name now or an earlier one."""
    return isinstance(key, str) and key.startswith((PREFIX, *OLD_PREFIXES)) and key.endswith((SUFFIX, *OLD_SUFFIXES))


def merge_entry(doc: dict, name: str, fields: dict, defaults: dict):
    """Return (new_doc, old_name, changes) for the entry this plugin keeps.

    Never mutates `doc`. That entry is the first models key for which is_ours() holds. If found, only
    `fields` keys are updated in place (missing keys appended at the end);
    the entry is renamed in place if its key differs from `name`. Otherwise a
    new entry is appended at the end of models as dict(defaults, **fields).
    `changes` is a list of (key, old_value, new_value) for keys whose value
    actually changed (old_value None for new entries).
    """
    new_doc = copy.deepcopy(doc)
    if "models" not in new_doc:
        new_doc["models"] = {}
    models = new_doc["models"]
    if not isinstance(models, dict):
        raise ValueError("doc['models'] must be a dict")

    ours = next((k for k in models if is_ours(k)), None)

    if ours is not None:
        entry = models[ours]
        changes = []
        for k, v in fields.items():
            old = entry.get(k)
            if old != v:
                changes.append((k, old, v))
            entry[k] = v  # existing keys keep position; new keys append at end
        old_name = None
        if ours != name:
            old_name = ours
            new_models = {}
            for k, v in models.items():
                new_models[name if k == ours else k] = v
            new_doc["models"] = new_models
        return new_doc, old_name, changes

    entry = dict(defaults)
    entry.update(fields)
    changes = [(k, None, v) for k, v in fields.items() if v is not None]
    models[name] = entry
    return new_doc, None, changes


def _selftest():
    def base_doc():
        return {
            "CONSENT": True,
            "some text": "",
            "models": {
                "Example: A": {"enabled": True, "model": "A"},
                "lqvoren: Inkling 2 Mini (local)": {
                    "enabled": True,
                    "comments": "keep me",
                    "apiStyle": "chatCompletions",
                    "baseUrl": "http://127.0.0.1:8765/v1",
                    "apiKey": None,
                    "model": "Inkling 2 Mini",
                    "maxContextLength": 16384,
                    "maxOutputTokens": 4096,
                    "vision": False,
                    "reasoningLevels": ["low", "medium", "high"],
                },
                "Example: B": {"enabled": False, "model": "B"},
            },
        }

    defaults = {"enabled": True, "apiStyle": "chatCompletions", "vision": False}

    # (1) update baseUrl and maxContextLength
    doc = base_doc()
    snapshot = copy.deepcopy(doc)
    out, old_name, changes = merge_entry(
        doc, "lqvoren: Inkling 2 Mini (local)",
        {"baseUrl": "http://127.0.0.1:9000/v1", "maxContextLength": 8192},
        defaults,
    )
    assert old_name is None
    assert doc == snapshot
    assert list(out["models"]) == ["Example: A", "lqvoren: Inkling 2 Mini (local)", "Example: B"]
    entry = out["models"]["lqvoren: Inkling 2 Mini (local)"]
    assert entry["baseUrl"] == "http://127.0.0.1:9000/v1"
    assert entry["maxContextLength"] == 8192
    assert entry["comments"] == "keep me"
    assert entry["reasoningLevels"] == ["low", "medium", "high"]
    assert [c[0] for c in changes] == ["baseUrl", "maxContextLength"]
    assert changes[0][1] == "http://127.0.0.1:8765/v1"
    assert changes[1][1] == 16384

    # (2) rename in place
    doc = base_doc()
    snapshot = copy.deepcopy(doc)
    out, old_name, changes = merge_entry(doc, "lqvoren: Gemma 4 (local)", {}, defaults)
    assert old_name == "lqvoren: Inkling 2 Mini (local)"
    assert list(out["models"]) == ["Example: A", "lqvoren: Gemma 4 (local)", "Example: B"]
    assert changes == []
    assert doc == snapshot

    # (2b) the name it had when it was named after one engine -> renamed in place
    doc = base_doc()
    doc["models"] = {("Basalt: Inkling 2 Mini (local)" if k.startswith(PREFIX) else k): v for k, v in doc["models"].items()}
    out, old_name, changes = merge_entry(doc, entry_name("Inkling 2 Mini"), {}, defaults)
    assert old_name == "Basalt: Inkling 2 Mini (local)"
    assert list(out["models"]) == ["Example: A", "lqvoren: Inkling 2 Mini (local)", "Example: B"]
    assert not is_ours("Basalt: something else") and not is_ours("Other: X (local)")

    # (3) no entry of ours -> new last entry with defaults merged
    doc = {"CONSENT": True, "models": {"Example: A": {"enabled": True}}}
    snapshot = copy.deepcopy(doc)
    out, old_name, changes = merge_entry(
        doc, "lqvoren: New (local)",
        {"baseUrl": "http://x/v1", "model": "New"},
        defaults,
    )
    assert old_name is None
    assert list(out["models"]) == ["Example: A", "lqvoren: New (local)"]
    entry = out["models"]["lqvoren: New (local)"]
    assert entry["enabled"] is True
    assert entry["apiStyle"] == "chatCompletions"
    assert entry["baseUrl"] == "http://x/v1"
    assert entry["model"] == "New"
    assert [c[0] for c in changes] == ["baseUrl", "model"]
    assert all(c[1] is None for c in changes)
    assert doc == snapshot

    # (4) input doc unchanged after each call (checked above via snapshots)
    # (5) CONSENT value and position preserved
    assert out["CONSENT"] is True
    assert list(out).index("CONSENT") == 0

    # missing "models" -> created at end of document
    doc = {"CONSENT": True}
    out, old_name, changes = merge_entry(doc, "lqvoren: X (local)", {"model": "X"}, defaults)
    assert list(out) == ["CONSENT", "models"]
    assert list(out["models"]) == ["lqvoren: X (local)"]

    # (6) models not a dict -> ValueError
    try:
        merge_entry({"models": []}, "x", {}, {})
        assert False, "expected ValueError"
    except ValueError:
        pass


if __name__ == '__main__':
    _selftest()
    print('ok')
