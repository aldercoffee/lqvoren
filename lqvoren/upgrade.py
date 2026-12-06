"""Basalt upgrade assistant: GitHub Releases -> Windows zip -> new folder -> .venv and dependencies -> what changed.

Old versions are never touched; a profile keeps the version it names, so going back is choosing it again.
"""
from __future__ import annotations

import json
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from . import configgen, downloader, envcheck, paths, pipprogress, profiles, settings, tls, versions
from .mdsections import find as md_find, format_versions
from .versionutil import is_newer, parse as parse_version, version_string

# The install in steps: key, label, and the share of the overall progress bar each step covers
STAGES = [("download", "Download and verify", 0.00, 0.55), ("extract", "Extract", 0.55, 0.65), ("venv", "Creating Python environment", 0.65, 0.70),
          ("deps", "Install dependencies", 0.70, 0.95), ("check", "Check your profile", 0.95, 1.00)]
STAGE_INFO = [{"key": k, "label": label} for k, label, _, _ in STAGES]
REPO = "jesdga95/basalt"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=15"
DOWNLOADS = paths.DATA_DIR / "downloads"
_cache: tuple[float, list] = (0.0, [])


class UpgradeError(Exception):
    pass


def releases(refresh: bool = False) -> dict:
    global _cache
    if refresh or time.time() - _cache[0] > 600 or not _cache[1]:
        req = urllib.request.Request(API, headers={"User-Agent": "lqvoren/0.1", "Accept": "application/vnd.github+json"})
        try:
            with tls.urlopen(req, timeout=20) as r:
                raw = json.loads(tls.read_capped(r, 16 << 20))
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise UpgradeError("GitHub is temporarily limiting queries (60 per hour); try again later") from None
            raise UpgradeError(f"GitHub returned HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise UpgradeError(f"Can't connect to GitHub: {e}") from None
        _cache = (time.time(), raw)
    installed = versions.scan()
    newest = installed[0]["id"] if installed else None
    out = []
    for r in _cache[1]:
        if r.get("draft"):
            continue
        tag = r.get("tag_name") or ""
        if parse_version(tag) is None:
            continue
        asset = next((a for a in r.get("assets") or [] if a["name"].endswith("-windows-x64.zip")), None)
        folder = asset["name"][:-4] if asset else None
        body = r.get("body") or ""
        notes = md_find(body, "Upgrading", "Known issues", "Highlights")
        out.append({
            "tag": tag, "version": version_string(tag), "name": r.get("name") or tag,
            "published": r.get("published_at"), "prerelease": bool(r.get("prerelease")), "url": r.get("html_url"),
            "body": body, "upgrading": notes.get("Upgrading"), "known_issues": notes.get("Known issues"),
            "highlights": notes.get("Highlights"),
            "asset": {"name": asset["name"], "size": asset["size"], "sha256": (asset.get("digest") or "").removeprefix("sha256:") or None,
                      "url": asset["browser_download_url"]} if asset else None,
            "folder": folder, "installed": bool(folder and versions.folder_of(folder).is_dir()),
            "newer": bool(newest and is_newer(tag, newest)) if newest else True,
        })
    return {"repo": REPO, "releases": out, "newest_installed": newest,
            "update": next((r for r in out if r["newer"] and not r["prerelease"] and r["asset"]), None)}


def _safe_members(zf: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], str | None]:
    """The members, refusing absolute paths and '..'; and the single top folder they share, if any."""
    members = zf.infolist()
    tops = set()
    for m in members:
        p = PurePosixPath(m.filename.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
            raise UpgradeError(f"The archive contains an unsafe path: {m.filename}")
        if p.parts:
            tops.add(p.parts[0])
    top = next(iter(tops)) if len(tops) == 1 and all(m.filename.replace("\\", "/").startswith(next(iter(tops)) + "/") or
                                                      m.filename.rstrip("/") == next(iter(tops)) for m in members) else None
    return members, top


def extract(zip_path: Path, target: Path, job=None) -> None:
    """Unpack into `target` (which must not exist) through a temporary sibling folder, so a failed unpack never leaves a
    half version that the launcher would list."""
    if target.exists():
        raise UpgradeError(f"{target.name} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name("." + target.name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    with zipfile.ZipFile(zip_path) as zf:
        members, top = _safe_members(zf)
        total = sum(m.file_size for m in members) or 1
        done = 0
        for m in members:
            if job and job.cancelled:
                raise InterruptedError("Cancelled")
            rel = PurePosixPath(m.filename.replace("\\", "/"))
            if top:
                rel = PurePosixPath(*rel.parts[1:]) if len(rel.parts) > 1 else None
            if rel is None or str(rel) in ("", "."):
                continue
            out = tmp / Path(*rel.parts)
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
    if not (tmp / "bin" / "basalt.exe").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise UpgradeError("Archive has no bin/basalt.exe; not a Basalt Windows build")
    tmp.rename(target)


class Step:
    """One step of the install, as the job object the downloader and the unpacker expect (`cancelled`, `info`,
    `progress`): what they report is placed inside this step's part of the overall bar, with the step's name and number."""

    def __init__(self, job, key: str):
        self._job, self.key = job, key
        self.index = next(i for i, s in enumerate(STAGES) if s[0] == key)
        _, self.label, self.lo, self.hi = STAGES[self.index]

    @property
    def cancelled(self) -> bool:
        return self._job.cancelled

    @property
    def info(self) -> dict:
        return self._job.info

    @info.setter
    def info(self, kw: dict) -> None:
        self._job.info = {**kw, "stage": self.key, "stage_label": self.label, "stage_index": self.index + 1,
                          "stage_count": len(STAGES), "stages": STAGE_INFO}

    @property
    def progress(self):
        return self._job.progress

    @progress.setter
    def progress(self, p) -> None:      # a fraction of this step, or None while unknown
        self._job.progress = self.lo if p is None else self.lo + (self.hi - self.lo) * max(0.0, min(1.0, p))

    def update(self, p, **info) -> None:
        self.info = info
        self.progress = p


def install(job, tag: str) -> dict:
    data = releases()
    rel = next((r for r in data["releases"] if r["tag"] == tag), None)
    if not rel:
        raise UpgradeError(f"Version {tag} not found")
    if not rel["asset"]:
        raise UpgradeError(f"{tag} has no Windows archive")
    if rel["installed"]:
        raise UpgradeError(f"{rel['folder']} is already installed")
    asset = rel["asset"]
    before = data["newest_installed"]
    job.meta = {"tag": tag, "folder": rel["folder"]}
    log = lambda t: job.log.add(t, src="launcher")         # noqa: E731

    # 1. download (resumable, checked against the release's SHA-256)
    step = Step(job, "download")
    step.update(0, phase="starting", message="Connecting to GitHub...")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    zpath = DOWNLOADS / asset["name"]
    if zpath.exists() and asset["sha256"]:
        log(f"{zpath.name} already present, checking SHA-256 …")
        from .modelfile import sha256_file
        if sha256_file(str(zpath), progress=lambda d, t: step.update(0, phase="checking", done=d, total=t),
                       cancelled=lambda: job.cancelled) != asset["sha256"]:
            log("Mismatch; re-download")
            zpath.unlink()
    if not zpath.exists():
        log(f"Downloading {asset['name']} ({asset['size'] / 2 ** 20:.1f} MiB)")
        downloader.download(asset["url"], zpath, size=asset["size"], sha256=asset["sha256"], job=step,
                            meta={"kind": "basalt", "tag": tag})
        log("Download complete, SHA-256 matches" if asset["sha256"] else "Download complete (release page did not provide SHA-256, "
                                                      "not verified)")

    # 2. unpack into a new folder
    step = Step(job, "extract")
    step.update(0, phase="extracting", message="Unpacking …")
    target = paths.BASALT_DIR / rel["folder"]
    log(f"Extracting to {target}")
    extract(zpath, target, step)
    downloader.delete_installed(zpath, log)      # a failed or cancelled unpack keeps it, for the next try

    # 3. .venv and dependencies
    venv_ok, venv_msg = _make_venv(job, target)

    # 4. what changed
    step = Step(job, "check")
    step.update(0, phase="checking_profiles", message="Checking whether your profile can use the new version...")

    def on_check(i, n, name):
        msg = f'Checking profile "{name}" ({i + 1}/{n})' if i < n else "Check complete"
        step.update(i / max(1, n), phase="checking_profiles", done=i, total=n, message=msg)

    report = report_for(rel, before, target, progress=on_check)
    report["venv_ok"] = venv_ok
    report["venv_message"] = venv_msg
    report["folder"] = rel["folder"]
    report["version_id"] = rel["folder"]
    job.info = {"stage": "done", "stage_label": "Done", "stage_index": len(STAGES), "stage_count": len(STAGES),
                "stages": STAGE_INFO, "phase": "done"}
    job.progress = 1.0
    return report


def _make_venv(job, root: Path) -> tuple[bool, str]:
    need = envcheck.required_python(root)
    py = envcheck.system_python(need)
    if not py:
        return False, (f"Python {need[0]}.{need[1]} or newer was not found, so .venv was not created; "
                       "\"Repair\" in the environment check (Settings) installs it")
    step = Step(job, "venv")
    step.update(0, phase="venv", message="Creating .venv (Python virtual environment)...")
    venv = root / ".venv"
    if job.run_process([*py, "-m", "venv", str(venv)], cwd=str(root)) != 0:
        return False, "Failed to create .venv; check and fix it in Settings"
    vpy = versions.venv_python(root)
    step = Step(job, "deps")
    step.update(0, phase="deps", message="Updating pip ...")
    job.run_process([str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"], cwd=str(root))
    try:
        names = pipprogress.requirement_names((root / "requirements.txt").read_text(encoding="utf-8"))
    except OSError:
        names = []
    pp = pipprogress.PipProgress(names)

    def on_pip(line: str) -> None:
        p = pp.feed(line)
        what = f"Installing dependencies: {pp.current}" if pp.current else "Installing dependencies ..."
        step.update(p, phase="deps", message=what + (f" ({len(names)} packages)" if names else ""))

    rc = job.run_process(envcheck.pip_install(vpy, root / "requirements.txt"), cwd=str(root), on_line=on_pip)
    if rc != 0:
        return False, f'Dependency install failed (exit code {rc}); you can run the health check and fix it under "Settings"'
    (venv / ".basalt_deps_ok").touch()
    return True, "Created .venv and installed dependencies"


def report_for(rel: dict, before_id: str | None, target: Path, progress=None) -> dict:
    """The upgrade notes of every release since the version used so far, the model file format, and whether each
    profile's generated config is accepted by the new version's own parser."""
    data = releases()
    span = [r for r in data["releases"] if before_id and is_newer(r["tag"], before_id) and not is_newer(r["tag"], rel["tag"])] or [rel]
    notes = [{"tag": r["tag"], "upgrading": r["upgrading"], "known_issues": r["known_issues"]} for r in span]
    fmt_new = _format_version(target)
    old_root = versions.folder_of(before_id) if before_id else None
    fmt_old = _format_version(old_root) if old_root else None
    v = versions.get(target.name)
    checks = []
    all_profiles = [p for p in profiles.list_all() if (p.get("backend") or "basalt") == "basalt"]
    for i, p in enumerate(all_profiles):
        if progress:
            progress(i, len(all_profiles), p["name"])
        checks.append(_check_profile(p, v))
    if progress:
        progress(len(all_profiles), len(all_profiles), "")
    return {"tag": rel["tag"], "from": before_id, "notes": notes, "format_old": fmt_old, "format_new": fmt_new,
            "format_changed": bool(fmt_old and fmt_new and fmt_old != fmt_new), "profiles": checks}


def _format_version(root: Path | None) -> int | None:
    if not root:
        return None
    try:
        vs = format_versions((root / "docs" / "basalt-file-changelog.md").read_text(encoding="utf-8"))
    except OSError:
        return None
    return vs[0] if vs else None


def _check_profile(prof: dict, v: dict | None) -> dict:
    from .app import model_infos_for
    res = configgen.build(prof, model_infos_for(prof, v), v, key_file=paths.SECRETS_DIR / "api_key.txt" if prof.get("lan") else None)
    out = {"id": prof["id"], "name": prof["name"], "ok": res["ok"], "errors": [e["message"] for e in res["errors"]]}
    if res["ok"] and v:
        f = paths.GENERATED_DIR / f"check-{prof['id']}.json"
        configgen.write(res, f)
        chk = versions.validate_with_basalt(v, f)
        f.unlink(missing_ok=True)
        if not chk["ok"]:
            out["ok"] = False
            out["errors"].append("New version rejected: " + chk["error"])
        elif chk.get("skipped"):
            out["note"] = chk["skipped"]
    return out


def use_version(version_id: str | None) -> None:
    """The Basalt version every profile starts with; None follows the newest installed one."""
    v = versions.get(version_id) if version_id else None
    if version_id and not v:
        raise UpgradeError("This version is not installed")
    settings.save({"basalt_version": v["id"] if v else None})
