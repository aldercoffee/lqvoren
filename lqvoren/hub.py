"""Hugging Face: searching models the engines can read, what is trending and new, a repository's model files, and the
optional token. Which files count is decided by the caller (the formats of the engines that are on): a format ".gguf"
is also the tag Hugging Face gives repositories holding it ("gguf"), which is what search filters on."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import paths, tls

HF = "https://huggingface.co"
TOKEN_FILE = paths.SECRETS_DIR / "hf_token.txt"

SORTS = {"downloads": "downloads", "trending": "trendingScore", "likes": "likes", "new": "createdAt"}
NEW_DAYS = 45                 # "new" among the popular ones: made in the last weeks
_cache: dict[str, tuple[float, list]] = {}
_search_cache: dict[str, tuple[float, list]] = {}
_info_cache: dict[str, tuple[float, dict | None]] = {}


class HubError(Exception):
    pass


def read_token() -> str | None:
    try:
        t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        return t or None
    except OSError:
        return None


def save_token(token: str | None) -> None:
    if not token:
        TOKEN_FILE.unlink(missing_ok=True)
        return
    token = token.strip()
    if not token.startswith("hf_") or len(token) < 20 or any(c.isspace() for c in token):
        raise HubError("This does not look like a Hugging Face token (should start with hf_)")
    paths.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_FILE.with_suffix(".tmp")
    tmp.write_text(token + "\n", encoding="utf-8")
    os.replace(tmp, TOKEN_FILE)


def auth_headers() -> dict:
    t = read_token()
    return {"Authorization": f"Bearer {t}"} if t else {}


def valid_repo(repo: str) -> bool:
    parts = repo.split("/")
    return len(parts) == 2 and all(p and all(c.isalnum() or c in "-_." for c in p) for p in parts)


def _get(url: str, timeout: float = 20, cap: int = 32 << 20):
    req = urllib.request.Request(url, headers={"User-Agent": "lqvoren/0.1", **auth_headers()})
    with tls.urlopen(req, timeout=timeout) as r:
        return json.loads(tls.read_capped(r, cap))


def tag_of(ext: str) -> str:
    """The Hugging Face tag of a model file format: ".gguf" -> "gguf"."""
    return ext.lower().lstrip(".")


def _summary(d: dict, tags: set[str]) -> dict:
    t = d.get("tags") or []
    lic = next((x.split(":", 1)[1] for x in t if x.startswith("license:")), None)
    base = next((x.split(":", 1)[1] for x in t if x.startswith("base_model:") and x.count(":") == 1), None)
    return {"repo": d.get("id") or d.get("modelId"), "downloads": d.get("downloads") or 0, "likes": d.get("likes") or 0,
            "trending": d.get("trendingScore") or 0, "created": d.get("createdAt"), "task": d.get("pipeline_tag"),
            "formats": sorted(tags & set(t)), "license": lic, "base_model": base}


def _models(params: dict, tags: set[str], max_age: float = 600) -> list[dict]:
    url = f"{HF}/api/models?" + urllib.parse.urlencode(params)
    c = _search_cache.get(url)
    if c and time.time() - c[0] < max_age:
        return c[1]
    try:
        items = _get(url, timeout=15, cap=8 << 20)
    except urllib.error.HTTPError as e:
        raise HubError(f"Hugging Face returned HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise HubError(f"Can't connect to Hugging Face: {e}") from None
    out = [_summary(d, tags) for d in items if isinstance(d, dict) and not d.get("private") and (d.get("id") or d.get("modelId"))]
    if len(_search_cache) > 200:
        _search_cache.clear()
    _search_cache[url] = (time.time(), out)
    return out


def search(query: str, exts: list[str], sort: str = "downloads", limit: int = 30) -> list[dict]:
    """Models whose repositories hold a format in `exts`, matching `query` (empty: all), best first by `sort`."""
    query = " ".join(str(query or "").split())[:100]
    key = SORTS.get(sort, "downloads")
    tags = {tag_of(e) for e in exts}
    found: dict[str, dict] = {}
    for tag in sorted(tags):
        params = {"filter": tag, "sort": key, "direction": -1, "limit": max(1, min(int(limit), 100))}
        if query:
            params["search"] = query
        for m in _models(params, tags):
            found.setdefault(m["repo"], m)
    field = {"downloads": "downloads", "trendingScore": "trending", "likes": "likes", "createdAt": "created"}[key]
    return sorted(found.values(), key=lambda m: m[field] or 0, reverse=True)[:limit]


def recommended(exts: list[str], count: int = 12) -> dict:
    """What is trending now, and what is new among the popular ones (sorting by date alone finds mostly empty or test
    repositories)."""
    pool = search("", exts, sort="trending", limit=100)
    trending = pool[:count]
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - NEW_DAYS * 86400))
    shown = {m["repo"] for m in trending}
    new = sorted((m for m in pool if (m["created"] or "") >= cutoff and m["repo"] not in shown),
                 key=lambda m: m["created"] or "", reverse=True)[:count]
    return {"trending": trending, "new": new}


def list_files(repo: str, exts: list[str], refresh: bool = False) -> list[dict]:
    """The model files of a repository in one of the formats `exts`, with size and SHA-256 (the LFS oid is the file's
    SHA-256)."""
    if not valid_repo(repo):
        raise HubError("Repository name should be owner/name")
    want = tuple(e.lower() for e in exts)
    c = _cache.get(repo)
    if c and not refresh and time.time() - c[0] < 600:
        return [f for f in c[1] if f["name"].lower().endswith(want)]
    try:
        items = _get(f"{HF}/api/models/{repo}/tree/main?recursive=true")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HubError("This repository requires sign-in or license acceptance: after accepting on the web "
                           "page, enter the Hugging Face token") from None
        if e.code == 404:
            raise HubError(f"Repository {repo} not found") from None
        raise HubError(f"Hugging Face returned HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise HubError(f"Can't connect to Hugging Face: {e}") from None
    files = []
    for it in items:
        if it.get("type") != "file" or not it.get("lfs"):        # model files are LFS files: the oid is their SHA-256
            continue
        lfs = it["lfs"]
        files.append({"path": it["path"], "name": it["path"].rsplit("/", 1)[-1], "size": lfs.get("size") or it.get("size"),
                      "sha256": lfs.get("oid")})
    if len(_cache) > 100:
        _cache.clear()
    _cache[repo] = (time.time(), files)
    return [f for f in files if f["name"].lower().endswith(want)]


def file_url(repo: str, path: str) -> str:
    return f"{HF}/{repo}/resolve/main/{urllib.parse.quote(path)}"


# Licenses people meet most: what they allow, in one line. Anything else is shown by name with a link to read it in full.
LICENSES = {
    "apache-2.0": ("Apache-2.0", "Commercial use, modification, and redistribution allowed; keep copyright and "
                                 "license notices, mark modified files; includes a patent grant."),
    "mit": ("MIT", "Commercial use, modification, and redistribution allowed; only copyright and license notices "
                   "must be kept."),
    "cc-by-4.0": ("CC BY 4.0", "Commercial use, modification, and redistribution allowed; attribution required and "
                               "modified files must be noted."),
    "cc-by-nc-4.0": ("CC BY-NC 4.0", "Non-commercial use only; attribution required."),
    "gpl-3.0": ("GPL-3.0", "Use and modification allowed; when distributing (including modified versions), source "
                           "code must also be released under GPL-3.0."),
}


def repo_info(repo: str) -> dict | None:
    """The repository's card facts (license, whether it is gated, downloads), or None when they cannot be read. The
    license is described, never interpreted beyond the table above; a license with its own text is shown by name."""
    if not valid_repo(repo):
        return None
    c = _info_cache.get(repo)
    if c and time.time() - c[0] < 3600:
        return c[1]
    req = urllib.request.Request(f"{HF}/api/models/{repo}", headers={"User-Agent": "lqvoren/0.1", **auth_headers()})
    info = None
    try:
        with tls.urlopen(req, timeout=10) as r:
            d = json.loads(tls.read_capped(r, 8 << 20))
        card = d.get("cardData") or {}
        lic = card.get("license") or next((t.split(":", 1)[1] for t in d.get("tags", []) if t.startswith("license:")), None)
        name, link = card.get("license_name"), card.get("license_link")
        if link and not link.startswith("http"):
            link = f"{HF}/{repo}/blob/main/{urllib.parse.quote(link)}"
        known = LICENSES.get(lic or "")
        if known:
            label, summary, custom = known[0], known[1], False
        elif lic:
            label = name or lic
            summary = "Custom license; terms are in the full license text: read it before use, especially restrictions on commercial use, user scale, region, and purpose."
            custom = True
        else:
            label, summary, custom = None, "The repository does not declare a license; check the repository page before use.", True
        info = {"license": lic, "label": label, "summary": summary, "custom": custom, "gated": d.get("gated") or False,
                "downloads": d.get("downloads"), "url": link or f"{HF}/{repo}"}
    except (urllib.error.URLError, OSError, ValueError):
        info = None
    _info_cache[repo] = (time.time(), info)
    return info
