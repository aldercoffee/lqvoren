# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
def _norm(name):
    return name.strip().lower().replace('_', '-').replace('.', '-')

_OPS = ('==', '>=', '<=', '~=', '!=', '<', '>')

def _cut_spec(tok):
    tok = tok.split('[', 1)[0]
    for op in _OPS:
        i = tok.find(op)
        if i != -1:
            tok = tok[:i]
            break
    return tok

def requirement_names(text):
    names = []
    seen = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or line.startswith('-'):
            continue
        line = line.split(';', 1)[0].split('#', 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if not parts:
            continue
        name = _norm(_cut_spec(parts[0]))
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names

class PipProgress:
    def __init__(self, names):
        self.names = [_norm(n) for n in names]
        self.collected = set()
        self.current = ''
        self.progress = 0.0

    def feed(self, line):
        if 'ERROR' in line:
            return self.progress
        s = line.strip()
        if s.startswith('Collecting '):
            rest = s[len('Collecting '):].split('(', 1)[0].split()
            name = ''
            if rest:
                name = _norm(_cut_spec(rest[0]))
            if name:
                self.current = name
                if name in self.names:
                    self.collected.add(name)
            target = 0.8 * len(self.collected) / max(1, len(self.names))
            self.progress = max(self.progress, target)
            return self.progress
        if s.startswith('Installing collected packages'):
            self.progress = max(self.progress, 0.9)
            return self.progress
        if s.startswith('Successfully installed'):
            self.progress = 1.0
            return self.progress
        return self.progress

def _selftest():
    text = "numpy==2.5.3; python_version >= \"3.12\"\nnumpy==2.4.6; python_version == \"3.11\"\nJinja2==3.1.6\nPyYAML>=6  # yaml\n"
    assert requirement_names(text) == ["numpy", "jinja2", "pyyaml"]
    p = PipProgress(["numpy", "jinja2", "pyyaml"])
    assert abs(p.feed("Collecting numpy==2.4.6") - 0.8 / 3) < 1e-9
    assert abs(p.feed("Collecting Jinja2==3.1.6 (from x)") - 0.8 * 2 / 3) < 1e-9
    assert abs(p.feed("Collecting jinja2") - 0.8 * 2 / 3) < 1e-9
    assert abs(p.feed("Collecting unknownpkg") - 0.8 * 2 / 3) < 1e-9
    assert p.feed("Installing collected packages: numpy, jinja2") == 0.9
    assert p.feed("Successfully installed numpy-2.4.6") == 1.0
    assert p.feed("Collecting numpy") == 1.0
    p2 = PipProgress([])
    assert p2.feed("Collecting numpy") == 0.0

if __name__ == '__main__':
    _selftest()
    print('ok')
