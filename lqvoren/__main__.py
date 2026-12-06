"""python -m lqvoren [--port 8770] [--no-browser]"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import netutil, paths, settings

RESTART_CODE = 75          # start.ps1 starts lqvoren again on this exit code


def main() -> int:
    paths.ensure_dirs()
    s = settings.load()
    ap = argparse.ArgumentParser(prog="lqvoren", description="lqvoren")
    ap.add_argument("--port", type=int, default=s["launcher_port"], help="Port for the lqvoren web UI (default "
                                                                         "%(default)s)")
    ap.add_argument("--no-browser", action="store_true", help="Don't open the browser automatically")
    ap.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    port, ours = choose_port(a.port, a.restarted)
    if ours:                                            # this installation already serves there: just show it
        url = f"http://127.0.0.1:{ours}/"
        print(f"lqvoren is already running: {url}")
        if not a.no_browser:
            webbrowser.open(url)
        return 0
    if port is None:
        print(f"No free port from {a.port} on. Use --port to pick one, e.g.: python -m lqvoren --port 8871")
        return 1
    url = f"http://127.0.0.1:{port}/"
    from .app import App
    from .server import serve
    app = App()
    httpd = serve(app, port)

    # "Restart" in the interface: under start.ps1, leave with RESTART_CODE and it starts lqvoren again in the same window;
    # started any other way, lqvoren starts a new copy of itself once this one has let go of its port.
    restart_wanted = threading.Event()
    supervised = os.environ.get("LQVOREN_SUPERVISED") == "1"
    app._restart_fn = lambda: threading.Timer(0.3, restart_wanted.set).start()         # after the reply has gone out
    app.resume_after_restart()
    print(f"lqvoren: {url}   (Press Ctrl+C to exit; exiting stops the engines lqvoren started)")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        while not restart_wanted.wait(1):
            pass
        print("Restarting…")
    except KeyboardInterrupt:
        print("Exiting…")
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.shutdown()
    if restart_wanted.is_set() and not supervised:
        relaunch()
        return 0
    return RESTART_CODE if restart_wanted.is_set() else 0


def whoami(port: int) -> dict | None:
    """What answers on a busy port: {"app": "lqvoren", "home", "data"} from an lqvoren, {"app": "lqvoren"} from an older
    one that cannot say which it is, None from any other program."""
    base = f"http://127.0.0.1:{port}/api/"
    try:
        with urllib.request.urlopen(base + "whoami", timeout=2) as r:
            d = json.loads(r.read())
        return d if isinstance(d, dict) and d.get("app") == "lqvoren" else None
    except Exception:                                   # noqa: BLE001 - an older lqvoren has no /api/whoami
        try:
            with urllib.request.urlopen(base + "settings", timeout=2) as r:
                return {"app": "lqvoren"} if isinstance(json.loads(r.read()), dict) else None
        except Exception:                               # noqa: BLE001
            return None


def _same_data(d: dict | None) -> bool:
    """The same data folder is the same installation (two programs must never share one)."""
    if not d or not d.get("data"):
        return False
    norm = lambda p: os.path.normcase(os.path.realpath(p))      # noqa: E731
    return norm(d["data"]) == norm(str(paths.DATA_DIR))


def choose_port(start: int, restarted: bool = False, tries: int = 20) -> tuple[int | None, int | None]:
    """(port to serve on, None), or (None, port) when this installation already serves there. A port held by another
    lqvoren (another installation: another data folder) or by another program is passed over, so that two copies side
    by side (a development checkout and the public version, say) each open their own page. After a restart the
    previous process may still hold its port for a moment: it is waited for, not passed over."""
    deadline = time.time() + (6.0 if restarted else 0)
    port = start
    for _ in range(tries):
        if netutil.port_free(port):
            return port, None
        who = whoami(port)
        if _same_data(who):
            while restarted and time.time() < deadline and not netutil.port_free(port):
                time.sleep(0.25)
            return (port, None) if netutil.port_free(port) else (None, port)
        if who and restarted and not who.get("data") and time.time() < deadline:
            time.sleep(0.25)                            # an older copy of ourselves going away: look again
            continue
        what = (f"another lqvoren ({who['home']})" if who and who.get("home") else
                "another lqvoren" if who else "another program")
        print(f"Port {port} is in use by {what}; trying {port + 1}")
        port += 1
    return None, None


def relaunch() -> None:
    """Start lqvoren again as a new process with the same arguments (no new browser tab; it waits for the port this one
    just closed). It must outlive this process: out of any job object this one is in, when Windows allows that."""
    args = [x for x in sys.argv[1:] if x not in ("--no-browser", "--restarted")]
    argv = [sys.executable, "-m", "lqvoren", *args, "--no-browser", "--restarted"]
    cwd = str(Path(__file__).resolve().parents[1])
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000) if os.name == "nt" else 0
    for flags in (breakaway, 0):
        try:
            subprocess.Popen(argv, cwd=cwd, creationflags=flags, close_fds=True)
            return
        except OSError:
            continue


if __name__ == "__main__":
    sys.exit(main())
