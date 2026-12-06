"""Build the release files into dist/:

    lqvoren_beta_win.zip          the program with its engines, without the optional plugins (people add the ones they want);
                                 from version 1.0 on lqvoren-vX.Y.Z-win.zip
    lqvoren-plugin-<folder>.zip   one per optional plugin in plugins/, its folder at the top of the zip
    plugins.json                 what each plugin is, its zip, size and SHA-256 (what lqvoren reads to offer plugins)
    SHA256SUMS.txt               every file above

    python .github/scripts/build_release.py [--tag vX.Y.Z]

The tag must match lqvoren/__init__.py's __version__. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "dist"
PROGRAM = ["lqvoren", "web", "start.ps1", "start-lqvoren.bat", "requirements.txt", "README.md", "README.zh-CN.md",
           "LICENSE", "THIRD_PARTY_LICENSES", "CHANGELOG.md"]
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache"}
SKIP_FILES = re.compile(r"(^test_.*\.py$|\.pyc$|^sample-.*\.json$)")


def files_of(path: Path):
    if path.is_file():
        yield path
        return
    for p in sorted(path.rglob("*")):
        if p.is_file() and not any(part in SKIP_DIRS for part in p.relative_to(path).parts):
            yield p


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_zip(target: Path, entries: list[tuple[Path, str]]) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for src, name in entries:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))     # the same bytes for the same files
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, src.read_bytes())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", help="the release tag, e.g. v0.1.0 (default: from lqvoren/__init__.py)")
    a = ap.parse_args()
    version = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "lqvoren" / "__init__.py").read_text(encoding="utf-8")).group(1)
    tag = a.tag or f"v{version}"
    if tag != f"v{version}":
        print(f"The tag {tag} does not match lqvoren/__init__.py's version {version}", file=sys.stderr)
        return 1
    DIST.mkdir(exist_ok=True)
    for old in DIST.iterdir():
        old.unlink()

    top = "lqvoren_beta_win" if version.startswith("0.") else f"lqvoren-{tag}-win"     # 0.x: the public beta
    entries = []
    for name in PROGRAM:
        for f in files_of(ROOT / name):
            if SKIP_FILES.search(f.name):                     # the engines' tests and samples stay in the repository
                continue
            entries.append((f, f"{top}/{f.relative_to(ROOT).as_posix()}"))
    program = DIST / f"{top}.zip"
    write_zip(program, entries)

    index = []
    for folder in sorted(p for p in (ROOT / "plugins").iterdir() if p.is_dir() and (p / "manifest.json").is_file()):
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        entries = [(f, f"{folder.name}/{f.relative_to(folder).as_posix()}") for f in files_of(folder)
                   if not SKIP_FILES.search(f.name)]
        target = DIST / f"lqvoren-plugin-{folder.name}.zip"
        write_zip(target, entries)
        index.append({"id": manifest.get("id"), "folder": folder.name, "kind": manifest.get("kind"), "name": manifest.get("name"),
                      "version": manifest.get("version"), "description": manifest.get("description"),
                      "platforms": manifest.get("platforms"), "file": target.name, "size": target.stat().st_size,
                      "sha256": sha256(target)})
    (DIST / "plugins.json").write_text(json.dumps({"lqvoren": version, "plugins": index}, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")

    sums = [f"{sha256(f)}  {f.name}" for f in sorted(DIST.iterdir()) if f.name != "SHA256SUMS.txt"]
    (DIST / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
    for f in sorted(DIST.iterdir()):
        print(f"{f.stat().st_size:>12,}  {f.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
