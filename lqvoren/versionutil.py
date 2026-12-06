# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
"""versionutil.py - parse and compare release tags / folder names."""

import re

_RE = re.compile(
    r'^(?:[A-Za-z0-9][A-Za-z0-9_.-]*-)?'  # optional folder prefix, e.g. "basalt-"
    r'v?(\d+)\.(\d+)\.(\d+)'               # major.minor.patch
    r'(?:-rc\.?(\d+))?'                    # optional pre-release: -rc1 or -rc.2
    r'(?:-[A-Za-z0-9][A-Za-z0-9_.-]*)?'    # optional folder suffix, e.g. "-windows-x64"
    r'$'
)


def parse(text):
    """Return a sortable key (major, minor, patch, is_final, pre_number) or None.

    is_final is 1 for a final release and 0 for a pre-release, so a pre-release
    sorts before its final release. pre_number is the integer in rc1 / rc.2
    (0 for finals).
    """
    if not isinstance(text, str):
        return None
    m = _RE.match(text)
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4)
    if pre is None:
        return (major, minor, patch, 1, 0)
    return (major, minor, patch, 0, int(pre))


def version_string(text):
    """Return the normalized version string (e.g. "0.6.1", "0.7.0-rc1") or None."""
    key = parse(text)
    if key is None:
        return None
    major, minor, patch, is_final, pre_number = key
    s = f"{major}.{minor}.{patch}"
    if not is_final:
        s += f"-rc{pre_number}"
    return s


def is_newer(a, b):
    """Return True if version a is strictly newer than b; False if either is unparseable."""
    ka, kb = parse(a), parse(b)
    if ka is None or kb is None:
        return False
    return ka > kb


def _selftest():
    assert is_newer("v0.6.1", "v0.6.0")
    assert is_newer("v0.10.0", "v0.9.9")
    assert is_newer("v0.7.0", "v0.7.0-rc1")
    assert is_newer("v0.7.0-rc.2", "v0.7.0-rc1")
    assert not is_newer("basalt-v0.6.1-windows-x64", "v0.6.1")
    assert not is_newer("v0.6.1", "basalt-v0.6.1-windows-x64")
    assert parse("latest") is None
    assert parse("v1.2") is None
    assert parse("basalt-old") is None
    assert is_newer("x", "v0.1.0") is False
    assert is_newer("v0.1.0", "x") is False
    assert version_string("basalt-v0.6.1-windows-x64") == "0.6.1"
    assert version_string("v0.7.0-rc1") == "0.7.0-rc1"
    assert version_string("v0.7.0-rc.2") == "0.7.0-rc2"
    assert version_string("latest") is None
    mixed = ["v0.7.0-rc1", "basalt-v0.6.1-windows-x64", "v0.6.0", "v0.7.0",
             "v0.10.0", "v0.9.9", "v0.7.0-rc.2"]
    assert sorted(mixed, key=parse) == [
        "v0.6.0", "basalt-v0.6.1-windows-x64", "v0.7.0-rc1", "v0.7.0-rc.2",
        "v0.7.0", "v0.9.9", "v0.10.0",
    ]


if __name__ == '__main__':
    _selftest()
    print('ok')
