# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
"""Path guard utilities for Windows-style paths."""
import re
import ntpath


def expand(path, home, env):
    env_map = {k.upper(): v for k, v in env.items()}

    def _sub(m):
        name = m.group(1)
        upper = name.upper()
        if upper == 'USERPROFILE':
            return home
        if upper in env_map:
            return env_map[upper]
        raise ValueError(f"undefined variable %{name}%")

    out = re.sub(r'%([^%]+)%', _sub, path)
    return out.replace('/', '\\')


def normalize(path):
    n = ntpath.normpath(path)
    if len(n) > 1 and n.endswith('\\'):
        n = n.rstrip('\\')
    return n.lower()


def is_allowed(path, writes, home, env):
    if not path or not writes:
        return False
    try:
        expanded = expand(path, home, env)
        norm_writes = [normalize(expand(w, home, env)) for w in writes]
    except ValueError:
        return False
    if '..' in expanded.split('\\'):
        return False
    target = normalize(expanded)
    return target in norm_writes


def _selftest():
    home = r"C:\Users\Bob"
    writes = [r"%USERPROFILE%\.someapp\apps\client\models.json"]
    exact = r"C:\Users\Bob\.someapp\apps\client\models.json"
    assert is_allowed(exact, writes, home, {}) is True
    assert is_allowed(r"C:/Users/Bob/.someapp/apps/client/models.json", writes, home, {}) is True
    assert is_allowed(r"c:\users\bob\.someapp\apps\client\models.json", writes, home, {}) is True
    assert is_allowed(r"%USERPROFILE%\.someapp\apps\client\models.json", writes, home, {}) is True
    assert is_allowed(r"C:\Users\Bob\.someapp\apps\client\other.json", writes, home, {}) is False
    assert is_allowed(r"C:\Users\Bob\.someapp\apps\client\sub\models.json", writes, home, {}) is False
    assert is_allowed(r"C:\Users\Bob\.someapp\apps\client", writes, home, {}) is False
    assert is_allowed(r"C:\Users\Bob\.someapp\apps\client\..\client\models.json", writes, home, {}) is False
    assert is_allowed("", writes, home, {}) is False
    assert is_allowed(exact, [], home, {}) is False
    assert is_allowed(r"%NOPE%\x", [r"%NOPE%\x"], home, {}) is False


if __name__ == '__main__':
    _selftest()
    print('ok')
