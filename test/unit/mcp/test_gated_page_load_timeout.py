"""A navigation that times out still gets its landing gated.

``GatedPage.navigate`` was ``tab = backend.navigate(url)`` followed by the
landing re-check. That re-check exists because ``drv.get`` follows 3xx, meta and
JS redirects anywhere, so where the tab *ends up* has to be judged, not just
where it was sent. An exception from the backend skipped it — and skipped the
soup-cache invalidation with it.

Bounding the page load timeout created exactly such an exception, so the two
failure paths (navigate and reload) have to gate the landing before reporting
anything. The ordering is deliberate: **a bounce outranks a timeout.**
Off-allowlist is the more serious answer, and reporting "it timed out" while
leaving the tab parked off-list is the bug these tests exist to prevent.

See docs/design/page-load-timeout.md and docs/design/gate-atomicity.md.
"""
from browden.common.tab import TabInfo
from browden.mcp.session_management.gated_page import GatedPage
from browden.mcp.validator import ReadGate, ValidationError
from browden.web_navigator.interface import PageLoadTimeoutError, PageSnapshot
from browden.web_navigator.soup_cache import SoupCache

ALLOWED = "https://shop.example/item"
ALSO_ALLOWED = "https://shop.example/other"
OFF_LIST = "https://secret.example/inbox"

def _read_gate(*allowed):
    """An explicit allow-set, as test_gated_page.py does: these tests are about
    the *order* of gating against a landing, not about allowlist syntax."""
    def check_page(url):
        if url not in allowed and url != "about:blank":
            raise ValidationError(f"URL not on the read allowlist: {url}")
    return ReadGate(check_page=check_page)


class TimingOutBackend:
    """A backend whose navigate/reload runs out of time, landing at ``lands_on``."""

    def __init__(self, lands_on, *, pending=("https://cdn.example/pixel.gif",),
                 ready="interactive", timeout_lands_on=None):
        self.lands_on = lands_on
        # Where the *timed-out* call ends up, when that differs from where the
        # tab is now: a refresh that 302s elsewhere. Kept apart because the tab's
        # current URL is what the gate checks *before* a reload, and a tab
        # already off-list is refused there instead — a different test.
        self.timeout_lands_on = timeout_lands_on
        self.pending = pending
        self.ready = ready
        self.navigations = []

    def _timeout(self, action, where):
        tab = TabInfo(handle="h1", url=self.timeout_lands_on or self.lands_on, title="Item",
                      selected=True, profile_dir="/p")
        return PageLoadTimeoutError(
            f"{action} {where!r} did not finish within 30s: the document finished "
            f"parsing and its title is 'Item', but the load event never fired.",
            tab=tab, ready_state=self.ready, pending=self.pending)

    def select_tab(self, handle):
        pass

    def in_frame(self):
        return False

    def document_url(self):
        return self.lands_on

    def current_url(self):
        return self.lands_on

    def navigate(self, url):
        self.navigations.append(url)
        if url == "about:blank":  # the bounce itself must be able to land
            self.lands_on = "about:blank"
            return TabInfo(handle="h1", url="about:blank", title="", selected=True,
                           profile_dir="/p")
        raise self._timeout("navigating to", url)

    def reload(self):
        raise self._timeout("reloading", self.lands_on)

    def page_snapshot(self):
        return PageSnapshot(url=self.lands_on, html="<html><body>hi</body></html>")


def _page(backend):
    return GatedPage(id="t1", handle="h1", backend=backend, cache=SoupCache())


def _gate():
    return _read_gate(ALLOWED, ALSO_ALLOWED)


# -- navigate ---------------------------------------------------------------

def test_a_timeout_on_an_allowed_landing_reports_the_timeout():
    backend = TimingOutBackend(ALLOWED)
    result = _page(backend).navigate(ALLOWED, _gate())
    assert result["load_timed_out"] is True
    assert result["url"] == ALLOWED
    assert result["title"] == "Item"
    assert result["id"] == "t1"
    assert result["pending"] == ["https://cdn.example/pixel.gif"]
    assert "load event never fired" in result["error"]
    # Nothing was bounced: the landing was fine.
    assert backend.navigations == [ALLOWED]


def test_a_timeout_that_landed_off_allowlist_is_bounced_not_merely_reported():
    """The regression this file exists for: an exception must not skip the landing gate."""
    backend = TimingOutBackend(OFF_LIST)
    result = _page(backend).navigate(ALLOWED, _gate())
    # The bounce wins over the timeout...
    assert "left the allowlist" in result["error"]
    assert result["url"] == OFF_LIST
    assert "load_timed_out" not in result
    # ...and the tab was actually moved off the off-list page.
    assert backend.navigations == [ALLOWED, "about:blank"]


def test_a_redirect_to_another_allowed_page_is_judged_where_it_landed():
    backend = TimingOutBackend(ALSO_ALLOWED)
    result = _page(backend).navigate(ALLOWED, _gate())
    assert result["load_timed_out"] is True
    assert result["url"] == ALSO_ALLOWED
    assert backend.navigations == [ALLOWED]


def test_the_stale_snapshot_is_dropped_even_when_the_load_did_not_finish():
    """The cache is keyed by handle; a half-loaded page must not answer as the old one."""
    backend = TimingOutBackend(ALLOWED)
    cache = SoupCache()
    cache.put("h1", ALLOWED, SoupCache.parse("<html><body>stale</body></html>"))
    page = GatedPage(id="t1", handle="h1", backend=backend, cache=cache)
    page.navigate(ALLOWED, _gate())
    assert cache.get("h1", ALLOWED) is None


def test_a_timeout_with_nothing_identifiable_pending_omits_the_key():
    backend = TimingOutBackend(ALLOWED, pending=())
    result = _page(backend).navigate(ALLOWED, _gate())
    assert result["load_timed_out"] is True
    assert "pending" not in result


# -- reload -----------------------------------------------------------------

def test_a_reload_timeout_on_an_allowed_page_reports_the_timeout():
    backend = TimingOutBackend(ALLOWED)
    result = _page(backend).reload(_gate())
    assert result["load_timed_out"] is True
    assert result["url"] == ALLOWED
    assert "reloaded" not in result


def test_a_reload_that_timed_out_off_allowlist_is_bounced():
    """A refresh that 302s off-list AND runs out of time: the bounce still happens."""
    backend = TimingOutBackend(ALLOWED, timeout_lands_on=OFF_LIST)
    result = _page(backend).reload(_gate())
    assert "left the allowlist" in result["error"]
    assert backend.navigations == ["about:blank"]
