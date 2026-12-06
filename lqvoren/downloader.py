"""Resumable HTTP downloads with SHA-256 checking.

A download writes `<name>.part` beside the target and keeps `<name>.part.json` (where it comes from and what it should
hash to), so it survives a cancel, a lost connection or a restart of the launcher: the next start sends a Range request
from where the part ends. The file gets its real name only after its SHA-256 matched.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import tls

CHUNK = 8 << 20
MARGIN = 1 << 30                 # keep 1 GiB free beyond the file
RETRIES = 6
USER_AGENT = "lqvoren/0.1"


class DownloadError(Exception):
    pass


def part_paths(dest: Path) -> tuple[Path, Path]:
    return dest.with_name(dest.name + ".part"), dest.with_name(dest.name + ".part.json")


def disk_check(folder: Path, need: int) -> tuple[bool, int]:
    """(enough room, free bytes) for `need` more bytes plus the margin."""
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    return free >= need + MARGIN, free


def delete_installed(package: Path, log) -> None:
    """A package that has been installed from only takes up space. Failing to delete it does not fail the install."""
    try:
        package.unlink()
        log(f"Deleted the downloaded package {package.name}")
    except OSError as e:
        log(f"Couldn't delete the downloaded package {package.name}: {e.strerror or e}")


def pending(folders: list[Path]) -> list[dict]:
    """Unfinished downloads (a .part with its .part.json) in these folders."""
    out = []
    for d in folders:
        if not d.is_dir():
            continue
        for meta_file in d.glob("*.part.json"):
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            part = meta_file.with_suffix("")             # x.basalt.part
            done = part.stat().st_size if part.exists() else 0
            out.append(dict(meta, part=str(part), done=done, dest=str(part.with_suffix(""))))
    return out


def discard(dest: Path) -> None:
    part, meta = part_paths(dest)
    for f in (part, meta):
        try:
            f.unlink()
        except FileNotFoundError:
            pass


def download(url: str, dest: Path, *, size: int | None = None, sha256: str | None = None, headers: dict | None = None,
             meta: dict | None = None, job=None) -> dict:
    """Fetch `url` into `dest`. `job` (jobs.Job) receives progress and can cancel; a cancel keeps the part.
    Returns {"path", "size", "sha256", "resumed_from"}."""
    dest = Path(dest)
    if dest.exists():
        raise DownloadError(f"{dest.name} already exists; delete or rename it before downloading")
    part, meta_file = part_paths(dest)
    sha256 = (sha256 or "").lower().removeprefix("sha256:") or None
    meta_file.parent.mkdir(parents=True, exist_ok=True)
    old = {}
    if meta_file.exists():
        try:
            old = json.loads(meta_file.read_text(encoding="utf-8"))
        except ValueError:
            old = {}
        # a part left by another file version must not be continued
        if (old.get("sha256") and sha256 and old["sha256"] != sha256) or (old.get("size") and size and old["size"] != size):
            discard(dest)
            old = {}
    meta_file.write_text(json.dumps(dict(meta or {}, url=url, size=size, sha256=sha256, file=dest.name),
                                    ensure_ascii=False, indent=1), encoding="utf-8")
    done = part.stat().st_size if part.exists() else 0
    if size is not None and done > size:
        part.unlink()
        done = 0
    resumed_from = done
    if size:
        ok, free = disk_check(dest.parent, size - done)
        if not ok:
            raise DownloadError(f"Not enough disk space: {(size - done) / 2 ** 30:.1f} GiB more needed (plus 1 GiB to spare), {dest.parent} has only "
                                f"{free / 2 ** 30:.1f} GiB free")

    hs = _Hash()
    if done:                                          # the hash covers the whole file: read what is already there
        hs.catch_up(part, job)

    attempt = 0
    while size is None or done < size:
        try:
            done = _fetch(url, part, done, size, hs, headers or {}, job)
            if size is None or done >= size:
                break
        except InterruptedError:
            raise
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404):
                raise DownloadError(_http_reason(e)) from None
            attempt += 1
            if attempt > RETRIES:
                raise DownloadError(f"Network error; still failed after {RETRIES} retries (the part already downloaded is "
                                    f"kept, so you can resume): {e}") from None
            wait = min(60, 2 ** attempt)
            _info(job, phase="retry", retry_in=wait, error=str(e), done=done, total=size)
            for _ in range(wait * 10):
                if job and job.cancelled:
                    raise InterruptedError("Paused")
                time.sleep(0.1)
            done = part.stat().st_size if part.exists() else 0
            if hs.n != done:                          # the part and the running hash disagree: hash the file again
                hs = _Hash()
                hs.catch_up(part, job)

    digest = hs.h.hexdigest()
    if sha256 and digest != sha256:
        bad = dest.with_name(dest.name + ".bad")
        os.replace(part, bad)
        meta_file.unlink(missing_ok=True)
        raise DownloadError(f"SHA-256 mismatch: expected {sha256}, got {digest}. The file was renamed to {bad.name} (delete it and "
                            "download again)")
    os.replace(part, dest)
    meta_file.unlink(missing_ok=True)
    _info(job, phase="done", done=done, total=done)
    return {"path": str(dest), "size": done, "sha256": digest, "verified": bool(sha256), "resumed_from": resumed_from}


class _Hash:
    """The running SHA-256 and how many bytes it has seen."""

    def __init__(self):
        self.h = hashlib.sha256()
        self.n = 0

    def update(self, b: bytes):
        self.h.update(b)
        self.n += len(b)

    def catch_up(self, part: Path, job):
        total = part.stat().st_size if part.exists() else 0
        if not total:
            return
        with open(part, "rb") as f:
            while True:
                if job and job.cancelled:
                    raise InterruptedError("Paused")
                b = f.read(CHUNK)
                if not b:
                    break
                self.update(b)
                _info(job, phase="checking", done=self.n, total=total)


def _fetch(url, part: Path, done: int, size: int | None, hs: _Hash, headers: dict, job) -> int:
    hdrs = {"User-Agent": USER_AGENT, **headers}
    if done:
        hdrs["Range"] = f"bytes={done}-"
    req = urllib.request.Request(url, headers=hdrs)
    try:
        resp = tls.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and size is not None and done >= size:
            return done
        raise
    with resp:
        if done and resp.status != 206:              # the server ignored the range: start the part over
            part.unlink(missing_ok=True)
            raise urllib.error.URLError("Server does not support resume; downloading from the beginning")
        total = size
        if total is None:
            cl = resp.headers.get("Content-Length")
            total = done + int(cl) if cl and cl.isdigit() else None
        t0, d0 = time.monotonic(), done
        last = 0.0
        with open(part, "ab") as f:
            while True:
                if job and job.cancelled:
                    raise InterruptedError("Paused")
                b = resp.read(1 << 20)
                if not b:
                    break
                f.write(b)
                hs.update(b)
                done += len(b)
                now = time.monotonic()
                if now - last > 0.5:
                    last = now
                    rate = (done - d0) / max(1e-3, now - t0)
                    _info(job, phase="downloading", done=done, total=total, speed=rate,
                          eta=((total - done) / rate) if total and rate > 0 else None)
    return done


def _http_reason(e: urllib.error.HTTPError) -> str:
    if e.code in (401, 403):
        return f"Permission denied (HTTP {e.code}): this repository may require a login or a license agreement; enter your Hugging Face token on the download page"
    return f"File not found (HTTP {e.code})"


def _info(job, **kw):
    if job is None:
        return
    job.info = kw
    total, done = kw.get("total"), kw.get("done")
    if total and done is not None and kw.get("phase") in ("downloading", "done"):
        job.progress = done / total
