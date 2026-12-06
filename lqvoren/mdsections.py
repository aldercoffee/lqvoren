# Drafted by the local Inkling 2 Mini (via Basalt), reviewed and tested by Claude.
"""Read Markdown changelogs: sections, lookup, and version extraction."""

import re

_HEADING_RE = re.compile(r'^\s{0,3}(#{1,6})(?:\s+(.*?))?\s*$')
_VERSION_RE = re.compile(r'^version\s+(\d+)$', re.IGNORECASE)


def sections(md):
    """Return [(level, title, body)] for every ATX heading in md.

    Body is the text after the heading up to the next heading of the same
    or a higher level (fewer or equal #), stripped. Lines starting with #
    inside ``` fenced code blocks are ignored.
    """
    lines = md.splitlines()
    headings = []
    in_fence = False
    for i, line in enumerate(lines):
        if line.strip().startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            title = m.group(2) or ''
            title = re.sub(r'\s+#+$', '', title).strip()
            headings.append((level, title, i))
    result = []
    for idx, (level, title, i) in enumerate(headings):
        end = len(lines)
        for j in range(idx + 1, len(headings)):
            if headings[j][0] <= level:
                end = headings[j][2]
                break
        body = '\n'.join(lines[i + 1:end]).strip()
        result.append((level, title, body))
    return result


def find(md, *names):
    """Return {title: body} for headings whose title matches a name.

    Matching is case-insensitive and exact after stripping; keyed by the
    title as written in the document; first match wins per title.
    """
    wanted = {n.strip().lower() for n in names}
    out = {}
    for _, title, body in sections(md):
        if title.lower() in wanted and title not in out:
            out[title] = body
    return out


def format_versions(md):
    """Return the N of every heading 'Version N' (any level), in order."""
    versions = []
    for _, title, _ in sections(md):
        m = _VERSION_RE.match(title)
        if m:
            versions.append(int(m.group(1)))
    return versions


def _selftest():
    md = """# 0.6.1
Release notes

## Highlights
Some highlights

```python
# not a heading
```

## Upgrading
Run the migration.
### Config
Set the config.

## Known issues
One known issue.
"""
    secs = sections(md)
    titles = [t for _, t, _ in secs]
    assert titles == ['0.6.1', 'Highlights', 'Upgrading', 'Config', 'Known issues']
    assert 'not a heading' not in titles
    upgrading = next(s for s in secs if s[1] == 'Upgrading')
    assert upgrading[0] == 2
    assert 'Run the migration.' in upgrading[2]
    assert '### Config' in upgrading[2]
    assert 'Set the config.' in upgrading[2]
    assert 'Known issues' not in upgrading[2]
    assert find(md, 'upgrading') == {'Upgrading': upgrading[2]}
    assert find(md, 'UPGRADING', 'highlights')['Highlights'].startswith('Some highlights')
    assert format_versions('## Version 2\ntext\n## Version 1') == [2, 1]
    assert format_versions(md) == []


if __name__ == '__main__':
    _selftest()
    print('ok')
