r"""E2e: page-scoped read overrides and write rules, end-to-end through the MCP server.

A real server process under a custom allowlist whose ``127.0.0.1`` rules are
*per page*, driven through the ``navigate`` / ``click`` MCP tools against a real
(headless) Chrome and a tiny local HTTP server. Proves the two halves of the
feature against live Chrome, not just the unit gates:

* **read** — a ``match_on: url`` override scopes a hash-router page: the fragment
  the server never sees survives the real load, and the landed page re-gates
  clean for a subsequent read.
* **write** — a ``click`` host whose label is scoped per page: on ``/dp/*`` "Add
  to cart" is clickable and "Place your order" is not, so the *same* page admits
  one button and refuses the other.

The pre-load verdicts this file used to re-assert (an off-scope path, a ``\d+``
near-miss, a click on a page with no click rule) are decided in ``validate_url``
/ gate 1 before Chrome is touched, and live in ``test/unit/mcp/validator/`` —
see ``review_rules/e2e-must-load-a-page``.

The pages are served from ``127.0.0.1`` (opted in for plain http by the explicit
override), so every load is local and offline.
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from browden.web_navigator.utils.network_utils import get_free_port

# Every path serves the same page: two labelled buttons the click tests act on.
# The server never sees the URL fragment, which is exactly why match_on: url is
# needed to distinguish hash-router pages — the distinction is client-side only.
_PAGE = (
    "<html><body>"
    "<button id='atc'>Add to cart</button>"
    "<button id='order'>Place your order</button>"
    "</body></html>"
).encode()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(_PAGE)

    def log_message(self, *args):  # keep the test output quiet
        pass


@pytest.fixture
def site():
    """A local HTTP server on 127.0.0.1 that 200s every path; yields its base URL."""
    port = get_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        thread.join()


@pytest.fixture
def page_scoped_server(tmp_path):
    """A fresh MCP server whose 127.0.0.1 read + click rules are page-scoped."""
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness

    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        "read:\n"
        "  enabled: true\n"
        "  tranco: {enabled: false}\n"
        "  website_overrides:\n"
        "    127.0.0.1:\n"
        "      - path: ['^/products/\\d+$']\n"          # match_on: path (default)
        "      - path: ['^/dp/.*', '^/gp/buy/.*']\n"    # the write-flow pages
        "      - path: ['^/#/reports/\\d+$']\n"         # a hash-router SPA page
        "        match_on: url\n"
        "click:\n"
        "  127.0.0.1:\n"
        "    - path: ['^/dp/.*']\n"
        "      label: '(?i)add to cart'\n"
        "    - path: ['^/gp/buy/.*']\n"
        "      label: '(?i)place your order'\n"
    )
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    harness = McpServerHarness(cache_dir, allowlist_path=allowlist)
    harness.start()
    yield harness
    harness.stop()


def _text(res) -> str:
    return "".join(c.text for c in (res.content or []) if getattr(c, "type", None) == "text")


async def _new_tab_id(mcp) -> str:
    res = await mcp.call_tool("new_blank_tab", {})
    return json.loads(res.content[0].text)["id"]


async def _call_text(mcp, tool: str, args: dict) -> str:
    """Call a tool and return its result text — an ``allowlist``/refusal message on
    a refused action, the JSON result on success. The SDK surfaces a server-side
    ValidationError as either an error result or a raised exception, so fold both
    into the returned text."""
    try:
        return _text(await mcp.call_tool(tool, args))
    except Exception as e:  # noqa: BLE001 — the SDK may raise on a ValidationError
        return str(e)


# -- read: page-scoped website_overrides -------------------------------------

@pytest.mark.asyncio
async def test_read_override_match_on_url_scopes_hash_router(page_scoped_server, mcp_client_session, site):
    async with mcp_client_session(page_scoped_server) as mcp:
        handle = await _new_tab_id(mcp)

        # Both share the path "/" — only match_on: url tells them apart. The
        # server never sees the fragment, so this distinction is client-side and
        # only a real load can confirm it survived.
        url = f"{site}/#/reports/3"
        landed = json.loads(await _call_text(mcp, "navigate", {"url": url, "id": handle}))
        # The page really loaded AND Chrome kept the fragment: a match_on: url
        # rule that only gated the request string would still pass a "not
        # refused" check, but the landed document.URL would have lost the hash.
        assert landed["url"] == url, landed

        # It also re-gates clean *after* the load: a read on the landed page is
        # admitted, which is the half a pre-load verdict cannot establish.
        read = json.loads(await _call_text(mcp, "query_selector", {"css_selector": "#atc", "id": handle}))
        assert read["element"]["text"] == "Add to cart", read

        # The sibling hash route no rule names is refused.
        assert "allowlist" in (await _call_text(mcp, "navigate", {"url": f"{site}/#/admin", "id": handle})).lower()


# -- write: page-scoped click labels -----------------------------------------

@pytest.mark.asyncio
async def test_click_label_is_scoped_to_its_page(page_scoped_server, mcp_client_session, site):
    async with mcp_client_session(page_scoped_server) as mcp:
        handle = await _new_tab_id(mcp)

        # On /dp/*, "Add to cart" is authorized; "Place your order" is not (its
        # rule only matches /gp/buy/*).
        await mcp.call_tool("navigate", {"url": f"{site}/dp/x", "id": handle})
        assert "clicked" in (await _call_text(mcp, "click", {"css_selector": "#atc", "id": handle}))
        assert "does not match any click label" in (
            await _call_text(mcp, "click", {"css_selector": "#order", "id": handle}))
