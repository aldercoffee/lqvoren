"""Where things live. Nothing here is hard-wired to one Basalt version: versions are found by scanning."""
from __future__ import annotations

import os
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parents[1]          # the program's own folder (the git checkout)


HOME = Path(os.environ.get("LQVOREN_HOME") or LAUNCHER_DIR)    # holds engines\ and models\; the program folder by default
WEB_DIR = LAUNCHER_DIR / "web"
BRAND_DIR = LAUNCHER_DIR / "assets" / "brand"
DATA_DIR = Path(os.environ.get("LQVOREN_DATA") or LAUNCHER_DIR / "data")   # (tests point it at a temp folder)
PROFILES_DIR = DATA_DIR / "profiles"
GENERATED_DIR = DATA_DIR / "generated"
SECRETS_DIR = DATA_DIR / "secrets"
CACHE_DIR = DATA_DIR / "cache"
RUNS_DIR = DATA_DIR / "runs"                                # probe and bench results
BASALT_DIR = HOME / "engines" / "basalt"                     # Basalt versions, one basalt-v* folder each (like other engines)
BACKENDS_DIR = LAUNCHER_DIR / "lqvoren" / "backends"          # the inference engines: part of the program, always on
PLUGINS_DIR = DATA_DIR / "plugins"                           # the optional plugins the user installed: the one plugin folder
PLUGIN_DATA_DIR = DATA_DIR / "plugin-data"                   # each plugin's own data and settings: data/plugin-data/<id>/
# A development checkout (this file is in the private repository, never in the public one): the plugin sources in the
# repository's plugins folder are loaded too, and lqvoren can update itself with Git.
DEVELOPMENT = (LAUNCHER_DIR / "DEVELOPMENT").is_file()
DEV_PLUGINS_DIR = LAUNCHER_DIR / "plugins"
# Until the user confirms a folder on first run (a model pack is about 20 GB, so a bigger disk may be better)
DEFAULT_MODELS_DIR = HOME / "models"
DEFAULT_BASALT_PORT = 8080                                  # Basalt's own default (docs/configuration/index.md)


def ensure_dirs() -> None:
    _move_old_plugin_folders()
    for d in (DATA_DIR, PROFILES_DIR, GENERATED_DIR, SECRETS_DIR, CACHE_DIR, RUNS_DIR, PLUGINS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _move_old_plugin_folders() -> None:
    """Before 2026-12-06 the plugins a user added were in data/addons and the plugins' own data in data/plugins: move
    the data to data/plugin-data first, then the added plugins to data/plugins. Once; a folder in use waits for the
    next start."""
    old = DATA_DIR / "addons"
    if not old.is_dir():
        return
    try:
        if PLUGINS_DIR.is_dir() and not PLUGIN_DATA_DIR.exists():
            PLUGINS_DIR.rename(PLUGIN_DATA_DIR)
        if not PLUGINS_DIR.exists():
            old.rename(PLUGINS_DIR)
    except OSError:
        pass


def posix(p: str | os.PathLike) -> str:
    """An absolute path with forward slashes, as the generated config writes it."""
    return str(Path(p).resolve()).replace("\\", "/")
