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
    url = f"http://127.0.0.1:{a.port}/"
    if a.restarted:
        deadline = time.time() + 6.0
        while not netutil.port_free(a.port) and time.time() < deadline:
            time.sleep(0.25)
    if not netutil.port_free(a.port):
        # another launcher already serves here? then just show it
        try:
            with urllib.request.urlopen(url + "api/settings", timeout=2) as r:
                json.loads(r.read())
            print(f"lqvoren is already running: {url}")
            if not a.no_browser:
                webbrowser.open(url)
            return 0
        except Exception:                               # noqa: BLE001
            print(f"Port {a.port} is in use by another program. Use --port to pick another, e.g.: python -m lqvoren "
                  "--port 8771")
            return 1
    from .app import App
    from .server import serve
    app = App()
    httpd = serve(app, a.port)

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
