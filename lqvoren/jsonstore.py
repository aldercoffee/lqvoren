"""Small JSON file helpers: atomic writes, tolerant reads, and reads that are safe to write back.

A read-modify-write must never turn "could not read the file just now" into "the file was empty": on Windows a virus
scanner or the search indexer holds a file for a moment now and then, and writing back only the changed keys would
silently wipe everything else. So:
  - a missing file is the default value;
  - a file that cannot be opened is tried again a few times; `strict` reads then raise instead of returning the default;
  - a file that is not valid JSON is set aside as <name>.broken-<time> (`strict` reads), so overwriting it loses nothing.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
from pathlib import Path

_lock = threading.RLock()
RETRIES = 6


class UnreadableFile(OSError):
    """The file exists but could not be read; writing it now would lose what it holds."""


def _read_text(path: Path) -> str | None:
    """The file's text; None when it does not exist. Raises UnreadableFile after a few tries."""
    last: OSError | None = None
    for attempt in range(RETRIES):
        try:
            with _lock, open(path, encoding="utf-8-sig") as f:     # Windows cannot replace a file somebody has open
                return f.read()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:                # held by another program for a moment, or not text
            last = e if isinstance(e, OSError) else OSError(str(e))
            if isinstance(e, UnicodeDecodeError):
                break
            time.sleep(0.03 * (attempt + 1))
    raise UnreadableFile(f"Can't read {path}: {last}")


def set_aside(path: Path) -> Path | None:
    """Keep a copy of a damaged file next to it before it is replaced; returns the copy's path."""
    dest = path.with_name(f"{path.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        with _lock:
            os.replace(path, dest)
        return dest
    except OSError:
        return None


def read_json(path: Path, default=None, strict: bool = False):
    """The file's JSON. Missing: `default`. Unreadable: `default`, or UnreadableFile when `strict`. Not valid JSON:
    `default`; when `strict` (the caller is about to write the file) the damaged file is first set aside."""
    try:
        text = _read_text(path)
    except UnreadableFile:
        if strict:
            raise
        return default
    if text is None:
        return default
    try:
        return json.loads(text)
    except ValueError:
        if strict:
            kept = set_aside(path)
            if kept is None:
                raise UnreadableFile(f"{path} is damaged and could not be set aside") from None
            print(f"[lqvoren] {path.name} was not valid JSON; kept it as {kept.name} and started from defaults", flush=True)
        return default


def write_json(path: Path, data, indent: int = 2) -> None:
    """Write through a temporary file in the same folder, then replace, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    with _lock:
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            for attempt in range(RETRIES):                  # the target may be held open for a moment as well
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == RETRIES - 1:
                        raise
                    time.sleep(0.03 * (attempt + 1))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


class CachedJson:
    """One JSON file kept in memory and read again only when it changed on disk (size or modification time), for
    files read on every request. `get()` hands out a copy; `update(fn)` is a locked read-modify-write."""

    def __init__(self, path_fn, default_fn):
        self._path_fn = path_fn                          # a function, so a test that points the module elsewhere works
        self._default = default_fn
        self._key = None
        self._data = None
        self.lock = threading.RLock()

    def _stat_key(self, path: Path):
        try:
            st = path.stat()
            return str(path), st.st_mtime_ns, st.st_size
        except FileNotFoundError:
            return str(path), None, None
        except OSError:
            return None                                  # cannot even look: read again next time

    def _load(self, strict: bool):
        path = Path(self._path_fn())
        key = self._stat_key(path)
        if key is not None and key == self._key and self._data is not None:
            return self._data
        try:
            data = read_json(path, None, strict=True)    # a damaged file is set aside here, whoever reads first
        except UnreadableFile:
            if strict:
                raise
            return self._default()                      # not remembered: a writer must read the real file
        if data is None:
            data = self._default()
            key = self._stat_key(path)                  # (the file may have just been set aside)
        self._data, self._key = data, key
        return data

    def get(self):
        with self.lock:
            return copy.deepcopy(self._load(strict=False))

    def peek(self):
        """The cached value itself, without a copy: for readers that never change it."""
        with self.lock:
            return self._load(strict=False)

    def update(self, fn):
        """fn(data) changes `data` in place (or returns a replacement); it is then written. Raises UnreadableFile rather
        than overwrite a file that could not be read."""
        with self.lock:
            data = copy.deepcopy(self._load(strict=True))
            out = fn(data)
            if out is not None:
                data = out
            path = Path(self._path_fn())
            write_json(path, data)
            self._data, self._key = data, self._stat_key(path)
            return copy.deepcopy(data)
