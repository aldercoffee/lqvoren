"""lqvoren self-update via Git: check origin for new commits, fast-forward pull (+ submodule sync in a checkout that has
submodules), and pip install if needed."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, paths

CACHE_TTL = 600
_cache: dict | None = None
_cache_at: float = 0.0


class SelfUpdateError(Exception):
    pass


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def _run_git(repo: Path, *args: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=_git_env(),
    )


def _repo_dir() -> Path:
    return paths.LAUNCHER_DIR


def _req_hash(repo: Path) -> str | None:
    req = repo / "requirements.txt"
    if not req.is_file():
        return None
    return hashlib.sha256(req.read_bytes()).hexdigest()


def _upstream_ref(repo: Path, branch: str) -> str | None:
    r = _run_git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    if branch and branch != "HEAD":
        cand = f"origin/{branch}"
        chk = _run_git(repo, "rev-parse", "--verify", "--quiet", cand)
        if chk.returncode == 0:
            return cand
    return None


def clear_cache() -> None:
    global _cache, _cache_at
    _cache = None
    _cache_at = 0.0


def _submodule_branches(repo: Path) -> dict[str, str]:
    """{submodule path: branch} for the submodules that are on a branch (a developer's checkout; a fresh clone is not)."""
    out = {}
    r = _run_git(repo, "config", "-f", ".gitmodules", "--get-regexp", r"\.path$")
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        sub = line.split(" ", 1)[-1].strip()
        head = _run_git(repo / sub, "symbolic-ref", "-q", "--short", "HEAD") if (repo / sub / ".git").exists() else None
        if head and head.returncode == 0 and head.stdout.strip():
            out[sub] = head.stdout.strip()
    return out


def _restore_branches(repo: Path, branches: dict[str, str], job=None) -> None:
    """Updating the submodules leaves a detached HEAD. Move each branch forward to the new commit and go back onto it, but
    only when that is a fast-forward: otherwise the branch has work of its own and is left alone."""
    for sub, branch in branches.items():
        path = repo / sub
        if _run_git(path, "merge-base", "--is-ancestor", branch, "HEAD").returncode == 0:
            _run_git(path, "checkout", "-q", "-B", branch, "HEAD")
        elif job:
            job.log.add(f"Branch {branch} of {sub} has commits that don't exist elsewhere, leaving it as is; now on the "
                        "commit specified by the update.")


def status(refresh: bool = False) -> dict:
    """Return local Git status and (when fetched or cached) whether origin has newer commits."""
    global _cache, _cache_at
    repo = _repo_dir()
    base = {
        "supported": False,
        "reason": None,
        "version": __version__,
        "branch": None,
        "commit": None,
        "commit_subject": None,
        "commit_date": None,
        "remote_url": None,
        "dirty": False,
        "ahead": 0,
        "behind": 0,
        "has_update": False,
        "incoming": [],
        "checked_at": None,
        "error": None,
    }
    if not shutil.which("git"):
        base["reason"] = "Git command not found in the system; cannot check or update via Git."
        return base
    try:
        inside = _run_git(repo, "rev-parse", "--is-inside-work-tree")
    except (OSError, subprocess.SubprocessError) as e:
        base["reason"] = f"Failed to run git: {e}"
        return base
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        base["reason"] = "Not running from a Git repository; cannot auto-update via Git."
        return base

    base["supported"] = True
    br = _run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    branch = br.stdout.strip() if br.returncode == 0 else ""
    base["branch"] = branch or None

    log = _run_git(repo, "log", "-1", "--format=%h%x09%s%x09%cs")
    if log.returncode == 0 and log.stdout.strip():
        parts = log.stdout.strip().split("\t", 2)
        base["commit"] = parts[0]
        base["commit_subject"] = parts[1] if len(parts) > 1 else ""
        base["commit_date"] = parts[2] if len(parts) > 2 else ""

    rem = _run_git(repo, "remote", "get-url", "origin")
    if rem.returncode == 0:
        base["remote_url"] = rem.stdout.strip()

    # untracked files do not count (a fast-forward pull refuses by itself if it would overwrite one); edited or committed
    # work inside a submodule does, since updating it could run into it
    st = _run_git(repo, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=untracked")
    base["dirty"] = bool(st.stdout.strip()) if st.returncode == 0 else False

    now = time.time()
    if not refresh and _cache is not None and (now - _cache_at) < CACHE_TTL:
        out = dict(base)
        for k in ("ahead", "behind", "has_update", "incoming", "checked_at", "error"):
            out[k] = _cache[k]
        return out

    if refresh:
        try:
            ft = _run_git(repo, "fetch", "--prune", "origin", timeout=25)
            if ft.returncode != 0:
                msg = (ft.stderr or ft.stdout or "").strip().splitlines()
                base["error"] = f"Failed to fetch remote info: {msg[-1] if msg else 'Unknown error'}"
        except subprocess.TimeoutExpired:
            base["error"] = "Timed out connecting to remote repository; try again later."
        except OSError as e:
            base["error"] = f"Failed to connect to the remote repository: {e}"

    upstream = _upstream_ref(repo, branch)
    if upstream:
        cnt = _run_git(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
        if cnt.returncode == 0 and cnt.stdout.strip():
            cols = cnt.stdout.strip().split()
            if len(cols) == 2:
                base["ahead"] = int(cols[0])
                base["behind"] = int(cols[1])
                base["has_update"] = base["behind"] > 0
        if base["behind"] > 0:
            inc = _run_git(repo, "log", "--format=%h%x09%s%x09%cs", "-n", "20", f"HEAD..{upstream}")
            if inc.returncode == 0:
                items = []
                for line in inc.stdout.splitlines():
                    if not line.strip():
                        continue
                    p = line.split("\t", 2)
                    items.append({"hash": p[0], "subject": p[1] if len(p) > 1 else "", "date": p[2] if len(p) > 2 else ""})
                base["incoming"] = items
    elif refresh and not base["error"]:
        base["error"] = "Current branch has no upstream tracking branch (origin)."

    if refresh and not base["error"]:
        base["checked_at"] = int(now)
        _cache = dict(base)
        _cache_at = now
    elif _cache is not None and not refresh:
        base["checked_at"] = _cache.get("checked_at")

    return base


def apply(job=None) -> dict:
    """Fast-forward pull from origin, update submodules, and sync requirements.txt if changed."""
    repo = _repo_dir()
    info = status(refresh=False)
    if not info["supported"]:
        raise SelfUpdateError(info["reason"] or "Current environment does not support Git updates.")
    if not info["branch"] or info["branch"] == "HEAD":
        raise SelfUpdateError("Currently in detached HEAD state; cannot auto-update.")
    if info["dirty"]:
        raise SelfUpdateError("Local uncommitted changes; resolve them before updating to avoid overwriting changes.")
    if info["ahead"] > 0:
        raise SelfUpdateError(f"There are {info['ahead']} local commits that haven't been pushed; merge or push them manually "
                              "first.")

    before_commit = info["commit"]
    before_req = _req_hash(repo)
    branches = _submodule_branches(repo)

    if job:
        job.log.add(f"Current version: {before_commit or 'unknown'} (branch {info['branch']})")
        job.progress = 0.1
        job.log.add("Pulling updates from remote repository (git pull --ff-only)...")

    rc = job.run_process(["git", "-C", str(repo), "pull", "--ff-only"], cwd=str(repo), env=_git_env()) if job else _run_git(repo, "pull", "--ff-only", timeout=60).returncode
    if rc != 0:
        raise SelfUpdateError("git pull --ff-only failed; possible divergence or network issue.")

    if (repo / ".gitmodules").is_file():                  # a checkout whose plugins are a submodule (development)
        if job:
            job.progress = 0.55
            job.log.add("Syncing the plugin submodules...")
        argv = ["submodule", "update", "--init", "--recursive"]
        rc = job.run_process(["git", "-C", str(repo), *argv], cwd=str(repo), env=_git_env()) if job             else _run_git(repo, *argv, timeout=60).returncode
        if rc != 0:
            raise SelfUpdateError("Program updated, but its plugin submodules could not be synced; reopen lqvoren and "
                                  "update again.")
        _restore_branches(repo, branches, job)

    after_req = _req_hash(repo)
    if after_req and after_req != before_req:
        if job:
            job.progress = 0.75
            job.log.add("requirements.txt changed; updating Python dependencies...")
            rc = job.run_process(
                [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(repo / "requirements.txt")],
                cwd=str(repo),
            )
        else:
            rc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(repo / "requirements.txt")],
                cwd=str(repo),
            ).returncode
        if rc != 0:
            raise SelfUpdateError("Failed to install Python dependencies.")

    clear_cache()
    after = status(refresh=False)
    after_commit = after.get("commit")
    if job:
        job.progress = 1.0
        if after_commit == before_commit:
            job.log.add("Already up to date; no new commits to apply.")
        else:
            job.log.add(f"Updated to {after_commit}: {after.get('commit_subject') or ''}")

    return {
        "before": before_commit,
        "after": after_commit,
        "restart_required": bool(after_commit and after_commit != before_commit),
    }
