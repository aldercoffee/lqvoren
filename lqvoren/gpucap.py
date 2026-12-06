# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude (ASCII digits only).
"""gpucap.py - decide whether a GPU can run the Basalt inference engine.

Basalt supports only NVIDIA Blackwell consumer/workstation GPUs with
compute capability exactly 12.0 (sm_120), on Windows x64.
"""

import re

_CAP_RE = re.compile(r"^\s*([0-9]+)(?:\.([0-9]+))?\s*$")   # ASCII digits only (\d also matches full-width ones)


def parse_cap(text):
    """Parse nvidia-smi's compute_cap field.

    Returns (major, minor) tuple, or None if unparseable.
    """
    if not isinstance(text, str):
        return None
    m = _CAP_RE.match(text)
    if not m:
        return None
    major = int(m.group(1))
    minor = int(m.group(2)) if m.group(2) is not None else 0
    return (major, minor)


def classify(cap_text, platform='win32'):
    """Classify a GPU capability string for Basalt support.

    Returns one of: 'ok', 'arm_only', 'blackwell_dc', 'older', 'newer',
    'unknown', 'unsupported_os'.
    """
    if platform == 'darwin':
        return 'unsupported_os'
    if platform not in ('win32', 'linux'):
        platform = 'win32'

    cap = parse_cap(cap_text)
    if cap is None:
        return 'unknown'

    major, minor = cap
    if (major, minor) == (12, 0):
        return 'ok'
    if (major, minor) == (12, 1):
        return 'arm_only'
    if major == 10:
        return 'blackwell_dc'
    if major < 10:
        return 'older'
    return 'newer'


def is_supported(code):
    """True only for 'ok'."""
    return code == 'ok'


def _selftest():
    # parse_cap examples
    assert parse_cap("12.0") == (12, 0)
    assert parse_cap(" 8.9 ") == (8, 9)
    assert parse_cap("10.0") == (10, 0)
    assert parse_cap("9") == (9, 0)
    assert parse_cap("12.10") == (12, 10)
    assert parse_cap(None) is None
    assert parse_cap("") is None
    assert parse_cap("[N/A]") is None
    assert parse_cap("N/A") is None
    assert parse_cap("abc") is None
    assert parse_cap("12.x") is None
    assert parse_cap("-1.0") is None
    assert parse_cap("1.2.3") is None

    # classify examples
    assert classify("12.0", 'win32') == 'ok'
    assert classify("12.0", 'linux') == 'ok'
    assert classify("12.0", 'darwin') == 'unsupported_os'
    assert classify("12.1") == 'arm_only'
    assert classify("10.0") == 'blackwell_dc'
    assert classify("8.9") == 'older'
    assert classify("7.5") == 'older'
    assert classify("9.0") == 'older'
    assert classify("13.0") == 'newer'
    assert classify("12.2") == 'newer'
    assert classify("[N/A]") == 'unknown'
    assert classify(None) == 'unknown'

    # is_supported
    assert is_supported('ok') is True
    assert is_supported('arm_only') is False
    assert is_supported('blackwell_dc') is False
    assert is_supported('older') is False
    assert is_supported('newer') is False
    assert is_supported('unknown') is False
    assert is_supported('unsupported_os') is False


if __name__ == '__main__':
    _selftest()
    print('ok')
