"""Does driver.quit() end an attached Chrome? Does SIGTERM alone flush a just-set cookie?

This is the probe behind the `driver.quit()` and SIGTERM rows of the
"Cookies across a retirement" table in
docs/design/resource-reclaim/design/233-session-reclaim.md, and behind the
decision not to adopt CDP `Browser.close`.

What it does, through `SeleniumChromeBackend` (headless):
  1. Serves a page that sets the persistent cookie `late=1` and navigates to it.
  2. Calls `driver.quit()` alone, waits 2 s and reports whether Chrome is
     still running.
  3. Ends Chrome with browden's own `_terminate` (SIGTERM, 10 s wait, then
     SIGKILL) and reports the return code and time.
  4. Reports the rows in `Default/Cookies`.

Expected on Chrome 159 (measured 2026-12-12): Chrome is still running after
`driver.quit()` (Selenium is only attached over `debuggerAddress`); SIGTERM
exits it with return code 0 in under 0.1 s; `late` is on disk.

It reaches into backend internals (`_driver`, `_chrome_proc`, `_terminate`);
if those names change, update the probe.

Usage (from the repo root):
  BROWDEN_HEADLESS=1 .venv/bin/python -I scripts/builder/probes/quit_probe.py [--keep]
"""

import argparse
import http.server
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

from browden.web_navigator.selenium_chrome.backend import SeleniumChromeBackend, _terminate  # noqa: E402


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Set-Cookie", "late=1; Max-Age=86400; Path=/")
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>x</title>")

    def log_message(self, *a):
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", action="store_true", help="keep the temporary profile")
    args = ap.parse_args()

    scratch = Path(tempfile.mkdtemp(prefix="browden-quit-probe-"))
    profile = scratch / "profile"
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        b = SeleniumChromeBackend(profile_dir=profile)
        b.new_blank_tab()
        b.navigate(f"http://127.0.0.1:{srv.server_port}/")
        proc = b._chrome_proc
        b._driver.quit()
        time.sleep(2)
        print("after driver.quit(): chrome still running =", proc.poll() is None)
        t0 = time.monotonic()
        _terminate(proc)
        print(f"SIGTERM path: returncode={proc.returncode} in {time.monotonic() - t0:.2f}s")
        copy = scratch / "cookies-copy.sqlite"
        shutil.copy(profile / "Default" / "Cookies", copy)
        con = sqlite3.connect(copy)
        print("Cookies DB:", con.execute("select name, is_persistent from cookies").fetchall())
        con.close()
    finally:
        srv.shutdown()
        if args.keep:
            print("kept:", scratch)
        else:
            shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
