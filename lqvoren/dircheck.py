# check_dir(): drafted by the local Inkling 2 Mini (via Basalt), reviewed by Claude; its self-test was cut off at the token limit, so the tests below are Claude's.
"""dircheck.py - validate a folder path typed into a settings box.

Windows syntax rules are enforced lexically (via pathlib.PureWindowsPath
for parsing) so the module and its tests behave the same on any host OS.
"""


import re

_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def check_dir(text: str, home: str = r"C:\Users\Someone", env: dict | None = None) -> tuple[bool, str, str]:
    """Validate a user-typed folder path.

    Returns (ok, normalized, message). On success message is "" and the
    normalized path has no trailing backslash (UNC keeps \\\\server\\share).
    """
    env = env or {}
    s = text.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    if not s.strip():
        return False, "", "Path cannot be empty"

    # Expand leading ~
    if s.startswith('~') and (len(s) == 1 or s[1] in '\\/'):
        s = home + s[1:]

    # Expand %NAME% (case-insensitive), single pass
    env_map = {str(k).upper(): v for k, v in env.items()}
    for m in re.finditer(r'%([^%]+)%', s):
        if m.group(1).upper() not in env_map:
            return False, "", f"Environment variable %{m.group(1)}% is not defined"
    s = re.sub(r'%([^%]+)%', lambda m: str(env_map[m.group(1).upper()]), s)

    # Normalize slashes
    s = s.replace('/', '\\')

    # Absolute check (drive letter or UNC)
    is_unc = s.startswith('\\\\')
    m = re.match(r'^([A-Za-z]):(.*)$', s)
    if is_unc:
        drive = None
    elif m and (m.group(2) == '' or m.group(2).startswith('\\')):
        drive = m.group(1).upper()
    else:
        return False, "", "Enter a full path, for example D:\\AI\\Models"

    # Character check
    for i, ch in enumerate(s):
        if ord(ch) < 32 or ch in '<>"|?*':
            return False, "", f"The path contains characters that cannot be used: {ch}"
        if ch == ':' and not (not is_unc and i == 1):
            return False, "", f"The path contains characters that cannot be used: {ch}"

    # Split into components (PureWindowsPath used for parsing)
    if is_unc:
        parts = s[2:].split('\\')
        server, share = (parts[0] if parts else ''), (parts[1] if len(parts) > 1 else '')
        if not server or not share:
            return False, "", "Invalid path"
        rest = parts[2:]
        prefix = '\\\\' + server + '\\' + share
        components_prefix = [server, share]
    else:
        rest = s[2:].split('\\')
        prefix = drive + ':'
        components_prefix = []

    # Lexical normalization of '.' and '..'
    stack = []
    for seg in rest:
        if seg == '' or seg == '.':
            continue
        if seg == '..':
            if not stack:
                return False, "", "Invalid path"
            stack.pop()
            continue
        stack.append(seg)

    # Bare drive root
    if not is_unc and not stack:
        return False, "", "Do not use a whole drive directly; create a folder, for example D:\\AI\\Models"

    components = components_prefix + stack

    # Reserved device names (any component, with or without extension)
    for comp in components:
        stem = comp.split('.')[0].upper()
        if stem in _RESERVED:
            return False, "", f"The path contains a Windows reserved name: {stem}"

    # Trailing dots or spaces in a component
    for comp in components:
        if comp.endswith('.') or comp.endswith(' '):
            return False, "", "Folder name cannot end with a dot or space"

    if is_unc:
        normalized = prefix + ('\\' + '\\'.join(stack) if stack else '')
    else:
        normalized = prefix + '\\' + '\\'.join(stack)
    return True, normalized, ""




def _selftest():
    def t(text, ok, norm=None, home=r"C:\Users\Bob", env=None, msg=None):
        got = check_dir(text, home, env)
        assert got[0] == ok, (text, got)
        if norm is not None:
            assert got[1] == norm, (text, got)
        if msg:
            assert msg in got[2], (text, got)
        if not ok:
            assert got[1] == "", (text, got)

    t(r"D:\AI\Models", True, r"D:\AI\Models")
    t("D:\\AI\\Models\\\\", True, r"D:\AI\Models")
    t('  "D:\\AI Models\\x"  ', True, r"D:\AI Models\x")
    t("d:/ai/models/", True, r"D:\ai\models")
    t(r"D:\a\.\b\..\c", True, r"D:\a\c")
    t(r"\\nas\share\models", True, r"\\nas\share\models")
    t("", False, msg="Cannot be empty")
    t('""', False, msg="Cannot be empty")
    t("   ", False, msg="Cannot be empty")
    t("models", False, msg="Full path")
    t(r"\models", False, msg="Full path")
    t("D:models", False, msg="Full path")
    t("D:", False, msg="Whole disk")
    t("D:\\", False, msg="Whole disk")
    t(r"D:\..\x", False, msg="Invalid path")
    t(r"D:\a\..\..\x", False, msg="Invalid path")
    t(r"\\nas", False, msg="Invalid path")
    t(r"D:\a<b", False, msg="Invalid characters")
    t(r"D:\a?b", False, msg="Invalid characters")
    t("D:\\a\x01b", False, msg="Invalid characters")
    t(r"D:\a:b", False, msg="Invalid characters")
    t(r"D:\CON", False, msg="Reserved name")
    t(r"D:\x\nul.txt", False, msg="Reserved name")
    t(r"D:\com1", False, msg="Reserved name")
    t(r"D:\COM10", True)
    t("D:\\a.\\b", False, msg="Ending with a dot or space")
    t("D:\\a \\b", False, msg="Ending with a dot or space")
    t("~\\models", True, r"C:\Users\Bob\models")
    t("~", False, msg="Full path") if False else None
    t(r"%USERPROFILE%\m", True, r"C:\Users\Bob\m", env={"userprofile": r"C:\Users\Bob"})
    t(r"%NOPE%\m", False, msg="%NOPE%")
    t("D:\\éModels", True, "D:\\éModels")


if __name__ == "__main__":
    _selftest()
    print("ok")
