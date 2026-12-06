# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
"""Secret masking utilities."""
import re


def mask(secret: str) -> str:
    if len(secret) >= 12:
        return secret[:6] + "…" + secret[-4:]
    return "***"


def _pattern(secrets):
    valid = [s for s in secrets if s]
    if not valid:
        return None
    valid = sorted(set(valid), key=len, reverse=True)
    return re.compile("|".join(re.escape(s) for s in valid))


def scrub_text(text: str, secrets: list) -> str:
    pat = _pattern(secrets)
    if pat is None:
        return text
    return pat.sub(lambda m: mask(m.group(0)), text)


def scrub(obj, secrets: list):
    if isinstance(obj, dict):
        return {scrub_text(str(k), secrets) if isinstance(k, str) else k: scrub(v, secrets) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub(x, secrets) for x in obj]
    if isinstance(obj, str):
        return scrub_text(obj, secrets)
    return obj


def _selftest():
    secret = "sk-basalt-abcdefghijklmnop"
    assert mask(secret) == "sk-bas…mnop"
    assert mask("short") == "***"
    assert mask("") == "***"
    src = {"apiKey": secret, "url": "http://x/?k=" + secret, "n": 3, "l": [secret, None]}
    out = scrub(src, [secret])
    assert out["apiKey"] == "sk-bas…mnop"
    assert out["url"] == "http://x/?k=sk-bas…mnop"
    assert out["l"] == ["sk-bas…mnop", None]
    assert out["n"] == 3
    assert src["apiKey"] == secret  # unchanged
    keyed = scrub({secret: "v"}, [secret])
    assert list(keyed.keys()) == ["sk-bas…mnop"]
    assert scrub({"a": [secret, 1]}, []) == {"a": [secret, 1]}
    assert scrub({"a": [secret, 1]}, [""]) == {"a": [secret, 1]}
    out2 = scrub("abcdefghijklmnop12", ["abcdefghijklmnop12", "abcdefghijklmnop"])
    assert out2 == mask("abcdefghijklmnop12")
    assert scrub_text("a" + secret + "b", [secret]) == "a" + mask(secret) + "b"


if __name__ == '__main__':
    _selftest()
    print('ok')
