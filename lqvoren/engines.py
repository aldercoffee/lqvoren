"""Inference engines other than Basalt: download, unpack, list, remove.

A backend plugin says where its engine comes from (`engine_releases(ctx, hw)` -> releases with assets); this module does
the rest the same way for every engine: a resumable download checked against the release's SHA-256, a safe unpack into
`<LQVOREN_HOME>\\engines\\<plugin id>\\<version>\\<component>\\` through a temporary folder (a failed unpack never leaves a
half install), and a small `.installed.json` that records what is there. Old versions stay until the person removes them.
Basalt itself keeps its own folders and upgrade assistant (upgrade.py).
"""
from __future__ import annotations

import json
import re
import shutil
import tarfile
import time
import zipfile
from pathlib import Path, PurePosixPath

from . import downloader, paths

ENGINES_DIR = paths.HOME / "engines"
DOWNLOADS = paths.DATA_DIR / "downloads"
MARKER = ".installed.json"
STAGES = [("download", "Download and verify", 0.00, 0.80), ("extract", "Extract", 0.80, 0.98), ("finish", "Done", 0.98, 1.00)]
STAGE_INFO = [{"key": k, "label": label} for k, label, _, _ in STAGES]
_SAFE = re.compile(r"^[A-Za-z0-9._\-]+$")


class EngineError(Exception):
    pass


def _safe_name(s: str, what: str) -> str:
    if not isinstance(s, str) or not _SAFE.match(s) or s in (".", ".."):
        raise EngineError(f"{what} has an invalid format: {s!r}")
    return s


def engine_dir(pid: str) -> Path:
    return ENGINES_DIR / _safe_name(pid, "Engine ID")


def installed(pid: str) -> list[dict]:
    """What is installed for one engine, newest first: [{version, tag, path, size, components, installed_at}]."""
    out = []
    d = engine_dir(pid)
    if not d.is_dir():
        return out
    for v in d.iterdir():
        mf = v / MARKER
        if v.name.startswith(".") or not mf.is_file():
            continue
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        size = sum(f.stat().st_size for f in v.rglob("*") if f.is_file())
        out.append(dict(meta, path=str(v), size=size, folder=v.name))
    out.sort(key=lambda m: m.get("installed_at", 0), reverse=True)
    return out


def delete_tree(target: Path) -> None:
    """Delete a program folder as a whole or not at all: it is renamed first, which Windows refuses while anything in it is
    running or open, so a folder in use is never left half deleted."""
    doomed = target.with_name(f".deleting-{target.name}")
    try:
        if doomed.exists():
            shutil.rmtree(doomed)
        target.rename(doomed)
    except OSError as e:
        raise EngineError("Cannot delete: a file inside is in use (stop the engine first and close any program "
                          f"that has it open). {e}") from None
    shutil.rmtree(doomed, ignore_errors=True)


def remove(pid: str, folder: str) -> None:
    target = engine_dir(pid) / _safe_name(folder, "Version folder")
    if not (target / MARKER).is_file():
        raise EngineError("This version is not installed")
    delete_tree(target)


# ---------------------------------------------------------------- progress in steps (what the downloader and the unpacker expect)
class Step:
    def __init__(self, job, key: str, label_suffix: str = ""):
        self._job, self.key, self.suffix = job, key, label_suffix
        self.index = next(i for i, s in enumerate(STAGES) if s[0] == key)
        _, self.label, self.lo, self.hi = STAGES[self.index]
        self.span = (self.lo, self.hi)

    def within(self, lo: float, hi: float) -> "Step":
        """This step restricted to a part of its range (the n-th file of m)."""
        s = Step(self._job, self.key, self.suffix)
        s.span = (self.lo + (self.hi - self.lo) * lo, self.lo + (self.hi - self.lo) * hi)
        return s

    @property
    def cancelled(self) -> bool:
        return self._job.cancelled

    @property
    def info(self) -> dict:
        return self._job.info

    @info.setter
    def info(self, kw: dict) -> None:
        self._job.info = {**kw, "stage": self.key, "stage_label": self.label + self.suffix, "stage_index": self.index + 1,
                          "stage_count": len(STAGES), "stages": STAGE_INFO}

    @property
    def progress(self):
        return self._job.progress

    @progress.setter
    def progress(self, p) -> None:
        self._job.progress = self.span[0] if p is None else self.span[0] + (self.span[1] - self.span[0]) * max(0.0, min(1.0, p))

    def update(self, p, **info) -> None:
        self.info = info
        self.progress = p


# ---------------------------------------------------------------- unpacking
def _check_member(name: str) -> PurePosixPath:
    p = PurePosixPath(name.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
        raise EngineError(f"The archive contains an unsafe path: {name}")
    return p


def _strip_top(entries: list[tuple[str, bool]]) -> str | None:
    """The single folder everything sits in, if there is one. Entries are (name, is_dir): a lone file at the top is not a folder."""
    tops = set()
    for name, is_dir in entries:
        parts = PurePosixPath(name.replace("\\", "/")).parts
        if not parts:
            continue
        if len(parts) == 1 and not is_dir:
            return None
        tops.add(parts[0])
    return next(iter(tops)) if len(tops) == 1 else None


def unpack(archive: Path, target: Path, job=None) -> None:
    """Zip or tar.gz into `target` (created), refusing absolute paths, '..', links that leave the folder and special files.
    A single top folder inside the archive is dropped."""
    target.mkdir(parents=True, exist_ok=True)
    done = 0
    if archive.name.lower().endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            top = _strip_top([(m.filename, m.is_dir()) for m in members])
            total = sum(m.file_size for m in members) or 1
            for m in members:
                if job and job.cancelled:
                    raise InterruptedError("Cancelled")
                rel = _check_member(m.filename)
                if top:
                    rel = PurePosixPath(*rel.parts[1:]) if len(rel.parts) > 1 else None
                if rel is None or str(rel) in ("", "."):
                    continue
                out = target / Path(*rel.parts)
                if m.is_dir():
                    out.mkdir(parents=True, exist_ok=True)
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(m) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                done += m.file_size
                if job:
                    job.info = {"phase": "extracting", "done": done, "total": total}
                    job.progress = done / total
        return
    if not archive.name.lower().endswith((".tar.gz", ".tgz")):
        raise EngineError(f"Unrecognized archive format: {archive.name}")
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        top = _strip_top([(m.name, m.isdir()) for m in members])
        total = sum(m.size for m in members if m.isfile()) or 1
        for m in members:
            if job and job.cancelled:
                raise InterruptedError("Cancelled")
            rel = _check_member(m.name)
            if top:
                rel = PurePosixPath(*rel.parts[1:]) if len(rel.parts) > 1 else None
            if rel is None or str(rel) in ("", "."):
                continue
            out = target / Path(*rel.parts)
            if m.isdir():
                out.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                out.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                with src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                done += m.size
                if job:
                    job.info = {"phase": "extracting", "done": done, "total": total}
                    job.progress = done / total
            elif m.issym() or m.islnk():
                link = PurePosixPath(m.linkname.replace("\\", "/"))
                if link.is_absolute() or ".." in link.parts:
                    raise EngineError(f"The archive contains a link pointing outside: {m.name}")
                # Windows cannot make links without rights: link targets inside the archive are skipped (the files they
                # point to are unpacked anyway)
            else:
                raise EngineError(f"The archive contains an unrecognized file type: {m.name}")


# ---------------------------------------------------------------- the install job
def install(job, pid: str, release: dict, asset_ids: list[str]) -> dict:
    """Download and unpack the chosen assets of one release (as `engine_releases` described it)."""
    by_id = {a.get("id"): a for a in release.get("assets") or []}
    if not asset_ids:
        raise EngineError("No parts selected to install")
    if any(i not in by_id for i in asset_ids):
        raise EngineError("Selected a part not in this version")
    chosen: list[str] = []
    for i in asset_ids:                    # what the chosen parts need comes along (CUDA runtime of a CUDA build)
        for need in [*(by_id[i].get("requires") or []), i]:
            if need not in by_id:
                raise EngineError(f"Missing {need}")
            if need not in chosen:
                chosen.append(need)
    assets = [by_id[i] for i in chosen]
    version = _safe_name(str(release.get("version") or release.get("tag")), "Version")
    base = engine_dir(pid)
    target = base / version
    if (target / MARKER).is_file():
        raise EngineError(f"{pid} {version} is already installed")
    tmp = base / f".{version}.partial"
    if tmp.exists():
        shutil.rmtree(tmp)
    job.meta = {"engine": pid, "tag": release.get("tag"), "version": version}
    log = lambda t: job.log.add(t, src="launcher")         # noqa: E731
    need = sum(int(a.get("size") or 0) for a in assets)
    ok, free = downloader.disk_check(DOWNLOADS, need)
    if not ok:
        raise EngineError(f"Not enough disk space: about {need / 2 ** 30:.1f} GiB needed, {free / 2 ** 30:.1f} GiB free on the download drive (plus "
                          "space for extraction)")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)

    total = sum(int(a.get("size") or 1) for a in assets) or 1
    got = 0
    files: list[tuple[Path, dict]] = []
    for i, a in enumerate(assets):
        name = _safe_name(a["name"], "File name")
        lo, hi = got / total, (got + int(a.get("size") or 1)) / total
        step = Step(job, "download", f" ({i + 1}/{len(assets)})").within(lo, hi)
        step.update(0, phase="starting", message=f"Connecting to {a['name']} …")
        dest = DOWNLOADS / name
        if dest.exists() and a.get("sha256"):
            from .modelfile import sha256_file
            log(f"{name} already present, checking SHA-256 …")
            if sha256_file(str(dest), progress=lambda d, t: step.update(0, phase="checking", done=d, total=t),
                           cancelled=lambda: job.cancelled) != a["sha256"]:
                log("Mismatch; re-download")
                dest.unlink()
        if not dest.exists():
            log(f"Downloading {name} ({int(a.get('size') or 0) / 2 ** 20:.1f} MiB)")
            downloader.download(a["url"], dest, size=a.get("size"), sha256=a.get("sha256"), job=step,
                                meta={"kind": "engine", "engine": pid, "tag": release.get("tag")})
            log("Download complete, SHA-256 matches" if a.get("sha256") else "Download complete (release page did not provide "
                                                          "SHA-256, not verified)")
        files.append((dest, a))
        got += int(a.get("size") or 1)

    try:
        for i, (dest, a) in enumerate(files):
            step = Step(job, "extract", f" ({i + 1}/{len(files)})").within(i / len(files), (i + 1) / len(files))
            step.update(0, phase="extracting", message=f"Extracting {dest.name} …")
            comp = _safe_name(a.get("component") or Path(dest.name).stem, "Part name")
            log(f"Extracting {dest.name}")
            unpack(dest, tmp / comp, step)
        step = Step(job, "finish")
        step.update(0.5, phase="finishing", message="Finishing up ...")
        meta = {"engine": pid, "tag": release.get("tag"), "version": version, "installed_at": time.time(),
                "components": [{"component": a.get("component"), "asset": a["name"], "sha256": a.get("sha256"), "label": a.get("label")}
                               for _, a in files], "source": release.get("url")}
        (tmp / MARKER).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.rename(target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    for dest, _ in files:                       # only after everything is in place: a failed install keeps them
        downloader.delete_installed(dest, log)
    job.info = {"stage": "finish", "stage_label": "Done", "stage_index": len(STAGES), "stage_count": len(STAGES), "stages": STAGE_INFO,
                "phase": "done"}
    job.progress = 1.0
    log(f"Installed: {target}")
    return {"engine": pid, "version": version, "path": str(target)}
