"""End-to-end: the upload_file (upload-file) primitive against a real (headless) Chrome.

Goes through ``BrowserSessionManager.upload_file`` -> ``GatedPage`` ->
``backend.upload_file_target`` — the same path the ``upload_file`` MCP tool takes
— so it exercises the live chain: snapshot the one match -> visible/enabled ->
``send_keys(path)``. The page echoes the file the input actually received (its
name and its decoded bytes) on ``change``, so re-querying that echo proves the
browser really took the file and fired the page's handler, which is the whole
point: no native file dialog is involved.

What is left here is only what a real browser can establish. Three facts:
``send_keys`` loads the file and fires ``change``; it works on a **non-displayed**
input (W3C ``strictFileInteractability`` off) at full size; and a ``multiple``
input *appends* unless the backend clears it first. The pages are inline ``data:``
documents, so the run is offline.

Every upload *verdict* -- allowed locations, the size cap, the ``hidden_input``
and ``accept`` opt-ins, ambiguous selectors -- is a pure function of
``(rules, path, node)`` decided before the DOM is read, and lives in
``test/unit/mcp/validator/test_write_gates.py`` and
``test/unit/mcp/test_gated_page.py``. See ``review_rules/e2e-must-load-a-page``.

The hidden-input test pins the shape almost every real upload page uses, YouTube
Studio's among them: the native ``<input type=file multiple>`` is ``display:none``
+ ``aria-hidden`` and the page draws its own "Select files" button.
"""
import urllib.parse

import pytest
from gates import OPEN_READ_GATE, open_upload_gate

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from browden.mcp.validator import BrowdenAccessRuleSet, upload_file_gate

HTML = """<html><body>
  <div class="upload">
    <p>Attach an image or PDF:</p>
    <input id="bill_file_expense" type="file"/>
  </div>
  <input id="other" type="file"/>
  <div id="state">none</div>
  <script>
    const state = document.getElementById('state');
    document.querySelectorAll('input[type=file]').forEach(el => {
      el.addEventListener('change', () => {
        const f = el.files[0];
        const reader = new FileReader();
        reader.onload = () => { state.textContent = el.id + ':' + f.name + ':' + reader.result; };
        reader.readAsText(f);
      });
    });
  </script>
</body></html>"""

DATA_URL = "data:text/html," + urllib.parse.quote(HTML)

# YouTube Studio's upload dialog, reduced to the parts the gates judge: the real
# control (attributes as observed 2026-11-22) and the button a human would click.
HIDDEN_HTML = """<html><body>
  <p>Drag and drop video files to upload</p>
  <button id="select-files-button" onclick="document.querySelector('input').click()">Select files</button>
  <input type="file" name="Filedata" multiple aria-hidden="true" tabindex="-1"
         style="position: absolute; overflow: hidden; height: 0px; width: 0px; opacity: 0; left: 0px; top: 0px; display: none;"/>
  <div id="state">none</div>
  <script>
    const input = document.querySelector('input[type=file]');
    const state = document.getElementById('state');
    input.addEventListener('change', () => {
      const f = input.files[0];
      // length:name:size -- the byte-for-byte content is proven by the visible
      // input above; echoing size here lets a >1 MiB file show it was not
      // truncated in transit without reading a megabyte back through the DOM.
      state.textContent = input.files.length + ':' + f.name + ':' + f.size;
    });
  </script>
</body></html>"""

HIDDEN_DATA_URL = "data:text/html," + urllib.parse.quote(HIDDEN_HTML)

@pytest.fixture
def session(new_backend, tmp_path):
    backend = new_backend(tmp_path / "profile")
    return BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


MIB = 1024 * 1024


@pytest.fixture
def receipt(tmp_path):
    """A file under an allowed location."""
    location = tmp_path / "receipts"
    location.mkdir()
    path = location / "lunch.txt"
    path.write_text("LUNCH-RECEIPT")
    return path


@pytest.fixture
def big_clip(receipt):
    """A sparse file just over 1 MiB, beside the receipt. Costs no real disk."""
    path = receipt.parent / "clip.mp4"
    with open(path, "wb") as fh:
        fh.truncate(MIB + 1)
    return path


async def _state(session, tab_id):
    found = await session.query_selector("#state", id=tab_id, gate=OPEN_READ_GATE)
    return found["element"]["text"]


async def _page(session, url=DATA_URL):
    blank = await session.new_blank_tab(max_tabs=10)
    return await session.navigate(url, id=blank["id"], gate=OPEN_READ_GATE)


@pytest.mark.asyncio
async def test_the_file_input_receives_the_file(session, receipt):
    page = await _page(session)
    assert await _state(session, page["id"]) == "none"

    res = await session.upload_file("#bill_file_expense", id=page["id"],
                                    gate=open_upload_gate(receipt))
    assert res["uploaded"] is True
    assert res["id"] == page["id"]

    # The page's own change handler read the file out of the input: the browser
    # really took it, with its name and its bytes.
    assert await _state(session, page["id"]) == "bill_file_expense:lunch.txt:LUNCH-RECEIPT"


def _hidden_input_gate(location, file_path, *, hidden_input, max_bytes=None):
    """A live-server gate naming the input by name, with or without the hidden opt-in.

    The label regex matches the "Select files" text on purpose: it must not be
    what admits the hidden input.
    """
    rule = {"paths": [".*"], "label": "(?i)select files", "field_ids": ["Filedata"]}
    if hidden_input:
        rule["hidden_input"] = True
    if max_bytes is not None:
        rule["max_bytes"] = max_bytes
    rules = BrowdenAccessRuleSet({
        "upload-file": {"*": rule},
        "allowed_upload_locations": [str(location)],
    })
    return upload_file_gate(rules, str(file_path))


@pytest.mark.asyncio
async def test_an_opted_in_hidden_multiple_input_receives_the_file(session, big_clip):
    """ChromeDriver hands a *non-displayed* file input its file, at full size.

    This is the one test standing between browden and a Chrome upgrade that
    turns W3C ``strictFileInteractability`` back on -- which would break every
    YouTube / TikTok upload, since those pages all hide the native input. The
    >1 MiB sparse file also pins that the size is not truncated in transit.
    """
    page = await _page(session, HIDDEN_DATA_URL)
    # max_bytes lifts the built-in 1 MiB default so the sparse clip is admitted:
    # the rule's own cap reaching the real upload path, end to end.
    gate = _hidden_input_gate(big_clip.parent, big_clip, hidden_input=True, max_bytes=2 * MIB)

    res = await session.upload_file("input[type=file][name=Filedata]", id=page["id"], gate=gate)
    assert res["uploaded"] is True
    assert gate.control.hidden is True

    # The page's change handler saw exactly one file, with its name and its full
    # size, although the input was never displayed.
    assert await _state(session, page["id"]) == f"1:clip.mp4:{MIB + 1}"


@pytest.mark.asyncio
async def test_a_second_upload_to_a_multiple_input_replaces_the_first(session, receipt):
    """ChromeDriver appends to a `multiple` input; the backend empties it first,
    so the input never holds more than the one file this call admitted."""
    dinner = receipt.parent / "dinner.txt"
    dinner.write_text("DINNER-RECEIPT")
    page = await _page(session, HIDDEN_DATA_URL)
    selector = "input[type=file][name=Filedata]"

    await session.upload_file(selector, id=page["id"],
                              gate=_hidden_input_gate(receipt.parent, receipt, hidden_input=True))
    assert await _state(session, page["id"]) == f"1:lunch.txt:{len('LUNCH-RECEIPT')}"

    await session.upload_file(selector, id=page["id"],
                              gate=_hidden_input_gate(receipt.parent, dinner, hidden_input=True))
    assert await _state(session, page["id"]) == f"1:dinner.txt:{len('DINNER-RECEIPT')}"
