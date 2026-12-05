"""End-to-end: the insert_text (write-text) primitive against a real (headless) Chrome.

Goes through ``BrowserSessionManager.insert_text`` -> ``GatedPage`` -> ``backend.insert_text_target`` — the same
path the ``insert_text`` MCP tool takes — so it exercises the live chain:
snapshot the one match -> visible/enabled -> ``clear()`` + ``send_keys``. Each field
echoes its live value on ``input`` into an ``<output>``; re-querying that echo
(the cache is invalidated by the write) proves the value actually landed and input
events fired. The page is an inline ``data:`` document, so the run is offline.
"""
import urllib.parse

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from gates import OPEN_GATE, OPEN_READ_GATE

HTML = """<html><body>
  <input id="tip" type="number" value="5" placeholder="Grocery Tip">
  <textarea id="note">old text</textarea>
  <output id="tipecho"></output>
  <output id="noteecho"></output>
  <script>
    tip.addEventListener('input', () => { tipecho.textContent = tip.value; });
    note.addEventListener('input', () => { noteecho.textContent = note.value; });
  </script>
</body></html>"""

DATA_URL = "data:text/html," + urllib.parse.quote(HTML)


@pytest.fixture
def session(new_backend, tmp_path):
    backend = new_backend(tmp_path / "profile")
    return BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("selector, value, echo_id", [
    ("#tip", "0", "#tipecho"),                     # <input type=number>, had "5"
    ("#note", "leave at door", "#noteecho"),       # <textarea>, had "old text"
], ids=["number-input", "textarea"])
async def test_fill_clears_and_replaces_the_field(session, selector, value, echo_id):
    """``clear()`` then ``send_keys``, so the new value replaces rather than appends.

    Drop the ``clear()`` and the number case is the one that notices: typing "0"
    into a field holding "5" would echo "50". The two element types differ only
    in which field is written, so they are one parametrize.
    """
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)

    res = await session.insert_text(selector, value, id=page["id"], gate=OPEN_GATE)
    assert res["inserted"] is True
    assert res["value"] == value
    assert res["id"] == page["id"]

    # The echo reflects the field's live value, so this also proves the write
    # fired `input` events and invalidated the DOM cache.
    found = await session.query_selector(echo_id, id=page["id"], gate=OPEN_READ_GATE)
    assert found["found"] is True
    assert found["element"]["text"] == value
