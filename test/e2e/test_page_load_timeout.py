"""A real Chrome against a page whose load event never fires.

The unit tests fake the driver's ``TimeoutException``. This proves the thing that
cannot be faked: that a page holding one subresource open really does keep
``drv.get`` from returning, that the bound really does cut it short, and that the
document is genuinely readable afterwards — which is the claim the error message
makes to the agent.

The page is served by an in-process ``ThreadingHTTPServer`` on 127.0.0.1:
threading matters, because the hanging request must not block the page's own.

Pre-fix, ``navigate`` here returned after chromedriver's W3C default of 300 s, or
(more usually) after whatever gave up first.
"""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from browden.web_navigator.interface import PageLoadTimeoutError
from browden.web_navigator.utils.network_utils import get_free_port

# A <title> so the error has one to report, and an <img> as the hanging tail:
# an image is load-event-only, so the document parses and DOMContentLoaded fires
# while `load` waits on it. (A parser-blocking <script src> would stall parsing
# too, which is a different failure.)
# The deferred fetch fires AFTER the bound expires, so it proves the page's own
# scripts survive the abort — which is what the error message promises, and what
# makes "come back to it later" sound for a page that loads its own content.
PAGE = b"""<!doctype html>
<html><head><title>Quarterly report</title></head>
<body><p id="ready">the document is parsed</p>
<img src="/hang" alt="a pixel that never arrives">
<div id="later">not yet</div>
<script>
  setTimeout(function () {
    fetch('/ping').then(r => r.text())
      .then(t => { document.getElementById('later').textContent = 'fetched:' + t; });
  }, 7000);
</script>
</body></html>"""

# The same page without the hanging tail, to show the bound leaves a normal
# load alone.
PLAIN = b"""<!doctype html>
<html><head><title>Quarterly report</title></head>
<body><p id="ready">the document is parsed</p></body></html>"""

HANG_SECONDS = 60


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/hang":
            # Never answers inside the test's lifetime. The load event cannot
            # fire until this request completes, so the page stays "loading".
            time.sleep(HANG_SECONDS)
            return
        if self.path == "/ping":
            pong = b"pong"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(pong)))
            self.end_headers()
            self.wfile.write(pong)
            return
        body = PLAIN if self.path == "/plain" else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def hanging_site():
    port = get_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://localhost:{port}/page"
    finally:
        httpd.shutdown()
        httpd.server_close()


# Short, because the hanging test must wait it out.
BOUND = 5
# The control below only has to prove an ordinary page is unaffected, so give it
# a bound nothing can trip: a cold Chrome's first navigation on a loaded CI
# runner is the slowest measurement in this file, and a tight bound here would
# make the test flaky without testing anything more.
GENEROUS_BOUND = 30


def test_a_page_whose_load_event_never_fires_is_cut_short(tmp_path, new_backend, hanging_site):
    backend = new_backend(tmp_path / "profile", page_load_timeout=lambda: BOUND)
    backend.new_blank_tab()

    started = time.monotonic()
    with pytest.raises(PageLoadTimeoutError) as exc:
        backend.navigate(hanging_site)
    elapsed = time.monotonic() - started

    # The point of the fix: bounded, and nowhere near the 300s W3C default.
    assert elapsed < HANG_SECONDS, f"navigate was not bounded ({elapsed:.1f}s)"
    assert elapsed >= BOUND - 1, f"returned before the bound ({elapsed:.1f}s)"

    error = exc.value
    assert error.tab.url == hanging_site
    assert error.tab.title == "Quarterly report"
    assert "did not finish within" in str(error)
    assert "load event had not fired" in str(error)
    assert "page_load_timeout_seconds" in str(error)

    # readyState is "complete" by now, NOT "interactive": chromedriver answers an
    # expired bound by aborting the load, and the abort completes the document.
    # This is the measured fact the diagnosis is built around — if it were read as
    # the state of play, the error would describe a perfectly healthy page.
    assert error.ready_state == "complete"
    # ...and the hung request is still nameable, because its resource entry keeps
    # responseStart == 0 (the response headers never arrived).
    assert any("/hang" in p for p in error.pending), error.pending

    # The error says a read may still work, so that has to be true.
    snap = backend.page_snapshot()
    assert snap.url == hanging_site
    assert "the document is parsed" in snap.html

    # ...and it says a page that loads its own content will have more shortly.
    # The page's setTimeout fires at t+7s, well after the bound aborted the load,
    # so this is the abort not having killed the document's scripts. Deadline is
    # generous because the only failure mode worth catching is "never".
    deadline = time.monotonic() + 20
    while "fetched:pong" not in backend.page_snapshot().html:
        assert time.monotonic() < deadline, "the page's scripts did not survive the abort"
        time.sleep(0.5)

    # The aborted request, by contrast, is gone for good: it is never retried,
    # which is why the message says to navigate again rather than to wait.
    assert "/hang" in str(exc.value)


def test_a_page_that_loads_normally_is_untouched_by_the_bound(tmp_path, new_backend,
                                                              hanging_site):
    """The control: the bound must not turn an ordinary page into a failure."""
    backend = new_backend(tmp_path / "profile", page_load_timeout=lambda: GENEROUS_BOUND)
    backend.new_blank_tab()
    tab = backend.navigate(hanging_site.replace("/page", "/plain"))
    assert tab.url.endswith("/plain")
    assert tab.title == "Quarterly report"
