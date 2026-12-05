"""End-to-end: ``infra.page_load_strategy`` actually changes when `navigate` returns.

Three things the unit tests cannot answer, all about real chromedriver:

1. **Is the capability honoured at all?** browden does not let chromedriver launch
   Chrome — it launches Chrome itself and attaches over ``debuggerAddress`` (see
   ``_drv``). ``pageLoadStrategy`` is handled by chromedriver, so in attach mode
   it could plausibly be ignored, which would make the whole knob a no-op that
   unit tests asserting "browden asked for eager" would never catch. The first
   test reads the strategy back out of the live session's own capabilities.

2. **Does it change the timing?** ``slow_image`` is the shape issue #180 asks
   for: HTML that completes immediately, plus one deliberately slow subresource
   that holds the *load* event open and nothing else. Under ``normal`` the
   navigate must wait for it; under ``eager`` it must return well before it.

3. **Where does it NOT help?** ``slow_script`` is the same page with the slow
   resource as a plain ``<script src>`` instead of an ``<img>``. A parser-blocking
   script delays ``DOMContentLoaded`` as well as ``load``, so ``eager`` waits for
   it exactly as ``normal`` does — the knob buys nothing on a page whose tail is
   synchronous JavaScript. Pinned because it is the first thing an operator who
   sets ``eager`` and sees no improvement needs to know, and because it is part
   of why the real-world saving measured on issue #180 was so much smaller than
   the domInteractive/loadEventEnd gap suggested.

Both pages carry a ``<title>`` in the head so it is set by the time the document
is parsed: otherwise ``_wait_for_title``'s 3s cap would absorb the very
difference being measured, which is a large part of what made ``eager`` look
like a 0.13s win on a real site.

What these do NOT claim is that ``eager`` is worth adopting as the default — see
the measurement recorded on issue #180. The default is deliberately still
``normal``.
"""
import base64
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from browden.web_navigator.utils.network_utils import get_free_port
from gates import OPEN_READ_GATE

# How long the slow subresource takes. Long enough that the two strategies
# cannot be confused for one another on a loaded CI host, short enough not to
# dominate the suite.
SLOW_SECONDS = 4.0

# A 1x1 transparent PNG, so the <img> is a real decodable image.
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")

# Holds the load event open and nothing else: an <img> does not delay
# DOMContentLoaded, so `eager` can return while it is still in flight.
IMAGE_PAGE = (
    "<!doctype html><html><head><title>slow-subresource</title></head>"
    "<body><p id='p'>parsed</p>"
    "<img id='slow' src='/slow.png'>"
    "</body></html>"
)

# Holds BOTH events open: a plain (non-async, non-defer) script tag is
# parser-blocking, so DOMContentLoaded waits for it too and `eager` gains
# nothing.
SCRIPT_PAGE = (
    "<!doctype html><html><head><title>slow-subresource</title></head>"
    "<body><p id='p'>parsed</p>"
    "<script src='/slow.js'></script>"
    "</body></html>"
)


def _handler_for(page: str):
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow.png":
                time.sleep(SLOW_SECONDS)
                body, ctype = PIXEL, "image/png"
            elif self.path == "/slow.js":
                time.sleep(SLOW_SECONDS)
                body, ctype = b"window.__slow_arrived = true;", "application/javascript"
            else:
                body, ctype = page.encode(), "text/html"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            # Keep the subresource out of the HTTP cache: a second navigate in
            # the same browser would otherwise skip the sleep and the timing
            # would mean nothing.
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return _Handler


def _serve(page: str):
    port = get_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _handler_for(page))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def slow_image():
    """HTML is instant; one <img> takes SLOW_SECONDS and holds only `load` open."""
    yield from _serve(IMAGE_PAGE)


@pytest.fixture
def slow_script():
    """HTML is instant; one parser-blocking <script> takes SLOW_SECONDS."""
    yield from _serve(SCRIPT_PAGE)


def _session(new_backend, tmp_path, strategy, suffix=""):
    backend = new_backend(tmp_path / f"profile-{strategy}{suffix}",
                          page_load_strategy=lambda: strategy)
    return backend, BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


async def _timed_navigate(session, url):
    tab = await session.new_blank_tab(max_tabs=5)
    started = time.monotonic()
    result = await session.navigate(url, id=tab["id"], gate=OPEN_READ_GATE)
    return result, time.monotonic() - started


def _image_complete(backend) -> bool:
    return backend._drv().execute_script(
        "return document.getElementById('slow').complete === true;")


@pytest.mark.parametrize("strategy", ["normal", "eager", "none"])
def test_the_strategy_reaches_the_attached_chromedriver_session(new_backend, tmp_path, strategy):
    """Read back from the live session: chromedriver honours it in attach mode.

    If it did not, every assertion about this knob elsewhere would be describing
    a request nobody acted on.
    """
    backend, _ = _session(new_backend, tmp_path, strategy)
    drv = backend._drv()
    assert drv.capabilities["pageLoadStrategy"] == strategy


@pytest.mark.asyncio
async def test_normal_waits_for_the_slow_image(new_backend, tmp_path, slow_image):
    backend, session = _session(new_backend, tmp_path, "normal")
    _, elapsed = await _timed_navigate(session, slow_image)
    assert elapsed >= SLOW_SECONDS, (
        f"navigate returned in {elapsed:.2f}s under `normal`, before the "
        f"{SLOW_SECONDS}s image — the load event cannot have fired yet")
    # The image really had arrived by the time navigate came back.
    assert _image_complete(backend)


@pytest.mark.asyncio
async def test_eager_returns_before_the_slow_image(new_backend, tmp_path, slow_image):
    """The point of the knob: the document is readable, the tail is still in flight."""
    backend, session = _session(new_backend, tmp_path, "eager")
    result, elapsed = await _timed_navigate(session, slow_image)
    assert elapsed < SLOW_SECONDS - 1.0, (
        f"navigate took {elapsed:.2f}s under `eager`, which is not meaningfully "
        f"before the {SLOW_SECONDS}s image — the strategy is not taking effect")
    # The document is parsed and queryable, which is what `eager` promises...
    assert result["title"] == "slow-subresource"
    assert backend._drv().find_element("id", "p").text == "parsed"
    # ...and the subresource is demonstrably still outstanding, which is the
    # trade the operator is accepting.
    assert not _image_complete(backend)


@pytest.mark.asyncio
async def test_eager_does_not_help_when_the_tail_is_a_blocking_script(
        new_backend, tmp_path, slow_script):
    """A parser-blocking script delays DOMContentLoaded too, so `eager` waits as well.

    Not a defect — it is what the strategy means. Worth pinning so nobody reads
    `eager` as "navigate returns as soon as the HTML arrives": on a page whose
    tail is synchronous JavaScript it returns no sooner than `normal` would.
    """
    backend, session = _session(new_backend, tmp_path, "eager", suffix="-script")
    _, elapsed = await _timed_navigate(session, slow_script)
    assert elapsed >= SLOW_SECONDS, (
        f"navigate returned in {elapsed:.2f}s under `eager` with a parser-blocking "
        f"script — DOMContentLoaded cannot have fired before the script ran")
    assert backend._drv().execute_script("return window.__slow_arrived === true;")
