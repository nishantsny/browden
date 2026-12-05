"""End-to-end: ``invalidate_dom_cache`` against a real (headless) Chrome.

Goes through ``BrowserSessionManager`` — the same path the MCP tool takes — so the
whole chain runs: live Selenium ``page_snapshot`` -> soup cache -> ``dom.query``.

The scenario the tool exists for is reproduced literally: the page mutates its own
DOM *behind the cache's back*. That's staged by calling the **backend** directly
(``_page_clicks_add``) instead of ``session.click`` — the session-level write
tools invalidate the cache for you, the page's own JS obviously does not. The page
is an inline ``data:`` document, so the run is deterministic and offline.

Only the two facts no fake can produce are left here. A FakeBackend that flips
its source string reproduces staleness, but not that Chrome's ``page_snapshot``
returns the *live mutated* DOM rather than the served source — which is what the
first test needs — nor the difference between re-reading and re-fetching, which
is what the second contrasts. The rest of the contract (a write drops the
snapshot, a dead handle's error envelope, per-tab cache keying) is decided above
the driver and lives in ``test/unit/mcp/test_gated_page.py`` and
``test/unit/web_navigator/test_session.py``, the former parametrized over every
write tool, so it is strictly broader than the e2e copy was. See
``review_rules/e2e-must-load-a-page``.
"""
import urllib.parse

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from gates import OPEN_READ_GATE

HTML = """<html><body>
  <button id="add"
          onclick="var d = document.createElement('div');
                   d.id = 'late'; d.textContent = 'arrived';
                   document.body.appendChild(d);">Add</button>
  <input id="qty" value="5"
         onchange="document.getElementById('add').click(); this.replaceWith(this.cloneNode());">
  <div id="marker">start</div>
</body></html>"""

DATA_URL = "data:text/html," + urllib.parse.quote(HTML)


@pytest.fixture
def backend(new_backend, tmp_path):
    return new_backend(tmp_path / "profile")


@pytest.fixture
def session(backend):
    return BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


async def _page_with_primed_cache(session):
    """Open the fixture page and prime its soup cache with one query."""
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)
    primed = await session.query_selector("#marker", id=page["id"], gate=OPEN_READ_GATE)
    assert primed["found"] is True  # the cache now holds a parse of the page
    return page


def _page_clicks_add(backend):
    """Click ``#add`` on the focused tab straight through the backend, as the page's JS would."""
    backend.click_target(backend.target_snapshot("#add").ref)


@pytest.mark.asyncio
async def test_invalidate_makes_the_next_read_see_a_page_side_dom_change(session, backend):
    page = await _page_with_primed_cache(session)

    # The page mutates itself; browden's cached parse predates the change.
    _page_clicks_add(backend)

    stale = await session.query_selector("#late", id=page["id"], gate=OPEN_READ_GATE)
    assert stale["found"] is False  # served from the pre-mutation snapshot

    res = await session.invalidate_dom_cache(id=page["id"])
    assert res == {"id": page["id"], "invalidated": True}

    fresh = await session.query_selector("#late", id=page["id"], gate=OPEN_READ_GATE)
    assert fresh["found"] is True
    assert fresh["element"]["text"] == "arrived"
    assert fresh["reloaded"] is False  # re-fetched, not reloaded


@pytest.mark.asyncio
async def test_invalidate_keeps_live_dom_state_that_force_reload_discards(session, backend):
    # The distinction that makes this tool worth having: invalidate re-reads the
    # live DOM (JS-built state survives); force_reload re-fetches the page (it
    # doesn't). Same starting point, opposite outcomes.
    page = await _page_with_primed_cache(session)
    _page_clicks_add(backend)

    await session.invalidate_dom_cache(id=page["id"])
    assert (await session.query_selector("#late", id=page["id"], gate=OPEN_READ_GATE))["found"] is True

    reloaded = await session.force_reload_tab(id=page["id"], gate=OPEN_READ_GATE)
    assert reloaded["reloaded"] is True
    gone = await session.query_selector("#late", id=page["id"], gate=OPEN_READ_GATE)
    assert gone["found"] is False  # the reload threw the JS-built node away
