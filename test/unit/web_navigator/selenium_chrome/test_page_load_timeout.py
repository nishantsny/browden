"""The navigation bound, and what the error says when it expires.

Before this, browden set no page load timeout at all, so chromedriver's W3C
default of 300s applied — and the driver lock is held for the whole navigation,
so one page with a subresource that never arrived made every other request on
that profile fail with "browser session busy" for five minutes, then surfaced as
an unmapped Selenium ``TimeoutException``.

What these pin, in order of how much they matter:

* a navigation that runs out of time raises ``PageLoadTimeoutError`` carrying
  where the tab actually landed, so the layer above still has a landing to gate
  (``test_gated_page_load_timeout.py`` covers that it does);
* the message says *what* went wrong — the document parsed, the load event
  never fired, and which subresources are still outstanding;
* the bound is re-read on every driver hand-out, so a hot-reloaded config
  reaches a session already running, and costs a round trip only on change;
* the diagnosis is best-effort, because a browser that has just failed to finish
  a navigation may fail the probe too, and that must not replace a useful error
  with a useless one.

See docs/design/page-load-timeout.md.
"""
import pytest

from browden.dependencies.selenium import TimeoutException
from browden.mcp.validator.runtime_configuration import (
    DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS as CONFIG_DEFAULT,
)
from browden.web_navigator.interface import PageLoadTimeoutError
from browden.web_navigator.selenium_chrome.backend import (
    DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS,
    SeleniumChromeBackend,
)

PAGE = "https://slow.example/report"


class FakeDriver:
    """Enough driver to hand out, navigate, and answer the diagnosis script."""

    def __init__(self, *, hang=False, ready="complete",
                 pending=("https://cdn.example/pixel.gif",), script_raises=False,
                 load_end=0, dom_end=12.5):
        self.hang = hang
        # "complete" is the realistic default: chromedriver aborts the load when
        # the bound expires, and the abort COMPLETES the document. The timing
        # entries below are what actually say which events happened.
        self.ready = ready
        self.load_end = load_end   # 0 = the load event never fired
        self.dom_end = dom_end     # 0 = the document never finished parsing
        self.pending = list(pending)
        self.script_raises = script_raises
        self.timeouts = []          # every set_page_load_timeout, in order
        self.url = "about:blank"
        self.title = "Quarterly report"
        self.window_handles = ["h1"]
        self.current_window_handle = "h1"
        self.refreshed = 0

    # -- the bits _drv()'s health check and _tabinfo need
    @property
    def current_url(self):
        return self.url

    def set_page_load_timeout(self, seconds):
        self.timeouts.append(seconds)

    def execute_script(self, script, *args):
        if "performance.getEntriesByType" in script:
            if self.script_raises:
                raise RuntimeError("no browser to ask")
            return [self.ready, list(self.pending), self.load_end, self.dom_end]
        return None

    def get(self, url):
        self.url = url
        if self.hang:
            raise TimeoutException("timeout: Timed out receiving message from renderer")

    def refresh(self):
        self.refreshed += 1
        if self.hang:
            raise TimeoutException("timeout: Timed out receiving message from renderer")

    @property
    def switch_to(self):
        return self

    def window(self, handle):
        self.current_window_handle = handle

    def default_content(self):
        pass


def _backend(drv, timeout=None):
    backend = SeleniumChromeBackend(
        profile_dir="/tmp/bg-unit-profile",
        page_load_timeout=timeout)
    backend._driver = drv  # _drv()'s real health check passes on this
    backend.select_tab("h1")
    return backend


# -- the bound is actually in force -----------------------------------------

def test_a_backend_given_no_getter_still_bounds_the_navigation():
    """The whole defect was that nothing bounded it. A default is not optional."""
    drv = FakeDriver()
    _backend(drv).navigate(PAGE)
    assert drv.timeouts == [float(DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS)]


def test_the_configured_bound_is_what_reaches_the_driver():
    drv = FakeDriver()
    _backend(drv, timeout=lambda: 5).navigate(PAGE)
    assert drv.timeouts == [5.0]


def test_the_backend_default_matches_the_config_default():
    """Two spellings of one number: web_navigator must not depend on the config layer."""
    assert DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS == CONFIG_DEFAULT


def test_a_changed_config_reaches_a_session_already_running():
    """A hot reload must not need a relaunch: this is a runtime setting, not a flag."""
    drv = FakeDriver()
    wanted = [30]
    backend = _backend(drv, timeout=lambda: wanted[0])
    backend.navigate(PAGE)
    wanted[0] = 90
    backend.navigate(PAGE)
    assert drv.timeouts == [30.0, 90.0]


def test_an_unchanged_bound_is_not_re_sent_on_every_call():
    """It is asserted on every hand-out; it should still cost a round trip only on change."""
    drv = FakeDriver()
    backend = _backend(drv, timeout=lambda: 30)
    for _ in range(4):
        backend.navigate(PAGE)
    assert drv.timeouts == [30.0]


def test_a_driver_that_refuses_the_bound_does_not_break_the_browser():
    """Worse than a loose timeout is no usable session at all."""
    drv = FakeDriver()

    def refuse(seconds):
        raise RuntimeError("chromedriver said no")

    drv.set_page_load_timeout = refuse
    tab = _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert tab.url == PAGE


def test_a_nonsense_configured_value_falls_back_to_the_default():
    drv = FakeDriver()
    _backend(drv, timeout=lambda: "soon").navigate(PAGE)
    assert drv.timeouts == [float(DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS)]


def test_the_bound_is_re_asserted_on_a_replacement_driver():
    """_teardown drops it: the bound described that driver's session, not our wish."""
    drv = FakeDriver()
    backend = _backend(drv, timeout=lambda: 30)
    backend.navigate(PAGE)
    backend._teardown()
    replacement = FakeDriver()
    backend._driver = replacement
    backend.select_tab("h1")
    backend.navigate(PAGE)
    assert replacement.timeouts == [30.0]


# -- what the expiry reports ------------------------------------------------

def test_a_navigation_that_runs_out_of_time_raises_with_the_landing():
    """The tab is not gone, and the caller above still has a landing to gate."""
    drv = FakeDriver(hang=True)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert exc.value.tab.url == PAGE
    assert exc.value.tab.title == "Quarterly report"


def test_the_message_says_the_load_event_had_not_fired():
    """Judged by loadEventEnd, not readyState — see the next test for why."""
    drv = FakeDriver(hang=True)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    message = str(exc.value)
    assert "did not finish within 30s" in message
    assert "load event had not fired" in message
    assert "Quarterly report" in message            # the title, as asked for
    assert "https://cdn.example/pixel.gif" in message  # what was hanging
    assert "page_load_timeout_seconds" in message   # and the way out


def test_the_message_does_not_invite_the_caller_to_just_wait():
    """Enforcing the bound aborts the load, so the named requests never resume.

    Measured: a subresource the server would have answered 4s later was still
    absent 12s after the abort. A message that said only "still waiting on" would
    suggest a retry that cannot work; it has to say the request was cancelled and
    that navigating again is the way to retry it.
    """
    drv = FakeDriver(hang=True)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    message = str(exc.value)
    assert "Cancelled when the bound expired" in message
    assert "still waiting on" not in message.lower()
    assert "Navigate again to retry" in message


def test_a_complete_readystate_does_not_make_it_claim_the_page_loaded():
    """The trap this diagnosis exists to avoid.

    Chromedriver answers an expired bound by ABORTING the load, and the abort
    completes the document: readyState reads "complete" and the hung <img>
    reports complete=true. Reading those would report a healthy page. Only
    loadEventEnd staying 0 still says the load event never happened.
    """
    drv = FakeDriver(hang=True, ready="complete", load_end=0, dom_end=12.5)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert "load event had not fired" in str(exc.value)
    assert "both completed" not in str(exc.value)


def test_what_is_still_outstanding_is_carried_for_the_envelope():
    drv = FakeDriver(hang=True, pending=("https://cdn.example/a.js",
                                         "https://cdn.example/b.png"))
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert exc.value.pending == ("https://cdn.example/a.js", "https://cdn.example/b.png")
    assert exc.value.ready_state == "complete"


def test_a_document_that_never_parsed_is_described_differently():
    """Tells "parsed, waiting on a pixel" from "never got going"."""
    drv = FakeDriver(hang=True, ready="loading", pending=(), load_end=0, dom_end=0)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    message = str(exc.value)
    assert "never finished parsing" in message
    assert "load event had not fired" not in message
    # Nothing nameable outstanding: say so rather than naming a cause we do not have.
    assert "not a subresource browden can name" in message
    # And do not promise a readable page when the document never parsed.
    assert "a read may still work" not in message


def test_the_diagnosis_degrades_instead_of_replacing_the_error():
    """A browser that just failed a navigation may fail the probe too."""
    drv = FakeDriver(hang=True, script_raises=True)
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert exc.value.pending == ()
    assert exc.value.ready_state == ""
    assert "did not finish within 30s" in str(exc.value)
    assert "page_load_timeout_seconds" in str(exc.value)


def test_a_reload_that_runs_out_of_time_reports_the_page_it_was_on():
    drv = FakeDriver(hang=True)
    drv.url = PAGE
    with pytest.raises(PageLoadTimeoutError) as exc:
        _backend(drv, timeout=lambda: 30).reload()
    assert PAGE in str(exc.value)
    assert "reloading" in str(exc.value)
    assert drv.refreshed == 1


def test_a_navigation_that_finishes_raises_nothing():
    drv = FakeDriver()
    tab = _backend(drv, timeout=lambda: 30).navigate(PAGE)
    assert tab.url == PAGE
