"""Measure whether browden's shutdown keeps persistent and session cookies across a relaunch.

This is the probe behind the "Cookies across a retirement" table in
docs/design/resource-reclaim/design/233-session-reclaim.md. Re-run it instead
of re-deriving those facts (for example after a Chrome upgrade, or after a
change to `_teardown` / `_terminate`).

What it does, through `SeleniumChromeBackend` itself (headless):
  1. Serves a local page that sets `persist=1; Max-Age=86400` and the session
     cookie `sess=1`, and navigates to it.
  2. Calls `shutdown()` immediately and reports the time taken, Chrome's
     return code, the rows in `Default/Cookies` and `profile.exit_type`.
  3. Optionally (`--restore`) writes `session.restore_on_startup = 1` into
     `Default/Preferences` (option G in the plan).
  4. Relaunches the same profile and reports which cookies the browser has.

Expected on Chrome 159 (measured 2026-12-12): clean exit (return code 0,
under 0.1 s, `exit_type = "SessionEnded"`), both cookies in the DB, and after
a plain relaunch `persist` survives while `sess` is gone. With `--restore`
both survive.

It reaches into backend internals (`_driver`, `_chrome_proc`,
`_unclaimed_window`); if those names change, update the probe.

Usage (from the repo root):
  BROWDEN_HEADLESS=1 .venv/bin/python -I scripts/builder/probes/cookie_probe.py [--restore] [--keep] [--profile DIR]

Without --profile a fresh temporary profile is used and removed afterwards
unless --keep is given.
"""

import argparse
import http.server
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
os.environ.setdefault("BROWDEN_HEADLESS", "1")

from browden.web_navigator.selenium_chrome.backend import SeleniumChromeBackend  # noqa: E402


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        if self.path.startswith("/set"):
            self.send_header("Set-Cookie", "persist=1; Max-Age=86400; Path=/")
            self.send_header("Set-Cookie", "sess=1; Path=/")
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><title>ok</title><body>ok</body></html>")

    def log_message(self, *a):
        pass


def cookie_rows(profile: Path, scratch: Path):
    """Read Default/Cookies from a copy, so Chrome's lock is never touched."""
    src = profile / "Default" / "Cookies"
    if not src.exists():
        return "no Cookies file"
    tmp = scratch / "cookies-copy.sqlite"
    shutil.copy(src, tmp)
    for ext in ("-journal", "-wal"):
        if Path(str(src) + ext).exists():
            shutil.copy(str(src) + ext, str(tmp) + ext)
    con = sqlite3.connect(tmp)
    rows = con.execute("select name, has_expires, is_persistent from cookies").fetchall()
    con.close()
    return rows


def exit_type(profile: Path):
    p = profile / "Default" / "Preferences"
    if not p.exists():
        return None
    prefs = json.loads(p.read_text())
    return prefs.get("profile", {}).get("exit_type"), prefs.get("session", {})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--restore", action="store_true", help="write session.restore_on_startup=1 before relaunch")
    ap.add_argument("--keep", action="store_true", help="keep the temporary profile and scratch dir")
    ap.add_argument("--profile", type=Path, help="profile dir to use (default: a fresh temp dir)")
    args = ap.parse_args()

    scratch = Path(tempfile.mkdtemp(prefix="browden-cookie-probe-"))
    profile = args.profile or scratch / "profile"

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        b = SeleniumChromeBackend(profile_dir=profile)
        b.new_blank_tab()
        b.navigate(base + "/set")
        print("cookies in browser before:", sorted(c["name"] for c in b._driver.get_cookies()))
        proc = b._chrome_proc
        t0 = time.monotonic()
        b.shutdown()
        print(f"shutdown took {time.monotonic() - t0:.2f}s, returncode={proc.returncode}")
        print("Cookies DB after shutdown:", cookie_rows(profile, scratch))
        print("exit_type/session prefs after shutdown:", exit_type(profile))

        if args.restore:
            p = profile / "Default" / "Preferences"
            prefs = json.loads(p.read_text())
            prefs.setdefault("session", {})["restore_on_startup"] = 1
            p.write_text(json.dumps(prefs))
            print("set session.restore_on_startup=1")

        b2 = SeleniumChromeBackend(profile_dir=profile)
        print("tabs after relaunch:", [(t.url, t.handle == b2._unclaimed_window) for t in b2.list_tabs()])
        print("browserVersion:", b2._driver.capabilities.get("browserVersion"))
        b2.new_blank_tab()
        b2.navigate(base + "/read")
        print("cookies in browser after relaunch:", sorted(c["name"] for c in b2._driver.get_cookies()))
        b2.shutdown()
    finally:
        srv.shutdown()
        if args.keep:
            print("kept:", scratch)
        else:
            shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
