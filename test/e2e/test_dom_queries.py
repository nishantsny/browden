"""End-to-end: the DOM-query chain against a real (headless) Chrome.

One test, one tab. It goes through ``BrowserSessionManager`` — the same path the
MCP tools take — so it exercises the full chain on a document Chrome really
parsed: live Selenium ``page_snapshot`` -> soup cache -> ``dom.query`` ->
``dom.serialize`` node. The page is an inline ``data:`` document, so the run is
deterministic and offline.

This is the designated **chain smoke**: the one e2e proof that real Chrome's
snapshot HTML parses and queries. Every entry point's own envelope -- found /
missing, class-token matching, ``limit``/``offset``/``next_offset`` arithmetic,
the invalid-CSS error dict, the force_reload report -- is pure Python over a
parsed document and has a FakeBackend twin in
``test/unit/web_navigator/test_session.py`` and ``test/unit/dom/test_query.py``.
The browser's own invalid-selector *message* is pinned by
``test_page_snapshots.py::test_a_selector_the_browser_rejects_raises_invalid_selector``,
and the live-DOM-versus-refetch distinction by ``test_dom_cache_invalidation.py``.
See ``review_rules/e2e-must-load-a-page``.
"""
import urllib.parse

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from gates import OPEN_READ_GATE

HTML = """<html><body>
  <div id="logo" class="brand mark">BG</div>
  <ul id="items">
    <li class="item js-item">alpha</li>
    <li class="item js-item">beta</li>
    <li class="item js-item special">gamma</li>
  </ul>
  <p class="note">hello world</p>
</body></html>"""

DATA_URL = "data:text/html," + urllib.parse.quote(HTML)


@pytest.fixture
def session(new_backend, tmp_path):
    backend = new_backend(tmp_path / "profile")
    return BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


@pytest.mark.asyncio
async def test_the_live_chain_reads_the_document_chrome_parsed(session):
    """Every read entry point, against one real page in one tab."""
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)
    tab = page["id"]

    # by id: the serialized node carries id, classes and text
    res = await session.get_element_by_id("logo", id=tab, gate=OPEN_READ_GATE)
    assert res["found"] is True
    assert res["element"]["id"] == "logo"
    assert res["element"]["classes"] == ["brand", "mark"]
    assert res["element"]["text"] == "BG"

    # a miss is a found=False envelope, not an error
    missing = await session.get_element_by_id("nope", id=tab, gate=OPEN_READ_GATE)
    assert missing["found"] is False
    assert missing["element"] is None

    # by class name: multi-token matching over the three list items
    by_class = await session.get_elements_by_class_name("item js-item", id=tab, gate=OPEN_READ_GATE)
    assert (by_class["total_count"], by_class["returned"]) == (3, 3)
    assert {e["text"] for e in by_class["elements"]} == {"alpha", "beta", "gamma"}

    # by CSS selector: the tag comes off the parsed node
    one = await session.query_selector("p.note", id=tab, gate=OPEN_READ_GATE)
    assert one["found"] is True
    assert one["element"]["tag"] == "p"
    assert one["element"]["text"] == "hello world"

    # query_selector_all paginates over the same live parse
    first = await session.query_selector_all("li.item", id=tab, limit=2, offset=0, gate=OPEN_READ_GATE)
    assert (first["total_count"], first["returned"], first["next_offset"]) == (3, 2, 2)
    rest = await session.query_selector_all("li.item", id=tab, limit=2, offset=2, gate=OPEN_READ_GATE)
    assert (rest["returned"], rest["next_offset"]) == (1, None)
