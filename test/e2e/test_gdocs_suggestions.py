"""End-to-end: suggested edits, comments and replies on a Google-Docs-like page, through the MCP tools.

``pages/gdocs_like.html`` copies the structures that stopped browden on a real
Google Doc (see the page's header comment):
  * Closure-style menus whose entries are ``div role=menuitem|menuitemradio`` with
    no tabindex and react only to mouse events;
  * a body drawn by script, taking keys and typed text in a ZERO-SIZE
    contenteditable inside a zero-size, script-written ``about:blank`` iframe;
  * suggestions rendered as ``<del class=sugg>`` / ``<ins class=sugg>`` with a
    card in the sidebar;
  * comments anchored to the selection;
  * a screen-reader mirror of the body text.

Every step is a real MCP tool call under a real allowlist that grants exactly what
the workflows need, on one document path. The refusal cases each assert the
refusal *and* that the page did not change. The page is served on
``127.0.0.1``, opted in for plain http by a read override; the run is local and
offline.
"""
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from browden.web_navigator.utils.network_utils import get_free_port

_PAGE = (Path(__file__).parent / "pages" / "gdocs_like.html").read_bytes()
_DOC_PATH = "/document/d/TESTDOC/edit"
_OTHER_DOC_PATH = "/document/d/OTHERDOC/edit"
# Same page, under press-key rules whose `keys` leave out Control+h.
_NO_HOTKEY_DOC_PATH = "/document/d/NOHOTKEY/edit"
# Same page, under write-text / press-key rules without `hidden_editor: true`.
_NO_EDITOR_DOC_PATH = "/document/d/NOEDITOR/edit"
# Same page, under a press-key rule with `keys: ['*']`.
_ANY_KEY_DOC_PATH = "/document/d/ANYKEY/edit"
_PATHS = (_DOC_PATH, _OTHER_DOC_PATH, _NO_HOTKEY_DOC_PATH, _NO_EDITOR_DOC_PATH, _ANY_KEY_DOC_PATH)

# Embedded frame documents. /widget is loaded from the OTHER origin (localhost);
# /help is same-origin, and its button moves it to the other origin's /widget.
_WIDGET = ("<button id='widget-btn' onclick=\"document.getElementById('widget-out').textContent"
           "='SENT'\">Send</button><div id='widget-out'></div>"
           "<div id='widget-box' contenteditable='true' aria-label='Message'>WIDGET</div>")
_HELP = ("<div id='help-text'>HELP</div>"
         "<button id='help-go' onclick=\"location.href=location.protocol+'//localhost:'"
         "+location.port+'/widget'\">Open chat</button>")

FIND = "published more than 80 journal papers and 200 conference papers, and hold 123 patents"
REPLACE = "and hold over 100 patents"
LAST_SENTENCE = " My scholarly work has received over 40,000 citations with an h-index of 93."
REPLY = "Chen's guide line 40: do not discuss your publication or citation records"
ANCHOR = "her evolution into a scientific leader."
INSERTED = " I am also a coauthor of two textbooks with her."
LETTERHEAD = "[Please insert professional letterhead and date of signature in MM/DD/YYYY format]"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"/widget": _WIDGET.encode(), "/help": _HELP.encode()}.get(
            self.path, _PAGE if self.path in _PATHS else None)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep the test output quiet
        pass


@pytest.fixture
def site():
    port = get_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        thread.join()


# Exactly what the workflows need, on one document path — the shape of the rules
# for a real Google Doc (see configs/samples/allow_google_docs_suggestions.yaml).
_DOC = "'^/document/d/TESTDOC(/.*)?$'"
_ALLOWLIST = rf"""
read:
  enabled: true
  tranco: {{enabled: false}}
  website_overrides:
    127.0.0.1: ['^/document/d/.*', '^/help$']
    localhost: ['^/widget$']
click:
  127.0.0.1:
    - path: [{_DOC}]
      label: '(?i)(edit|insert|editing|suggesting|undo|find and replace|replace|reply|comment)'
    - path: ['^/help$']
      label: '(?i)open chat'
  # Everything in the other origin's widget is allow-listed too: if it were
  # ever entered, these rules would let it act. It must never be entered.
  localhost:
    - path: ['^/widget$']
      label: '.*'
write-text:
  127.0.0.1:
    - path: [{_DOC}]
      label: '(?i)(find|replace with|reply|comment)'
    # The hidden text-event target: typing at the editor's caret.
    - path: [{_DOC}]
      label: '(?i)document content'
      hidden_editor: true
    - path: ['^/document/d/NOEDITOR(/.*)?$']
      label: '(?i)document content'
  localhost:
    - path: ['^/widget$']
      label: '.*'
      hidden_editor: true
press-key:
  127.0.0.1:
    # The hidden text-event target: caret movement, selection, editing, shortcuts.
    - path: [{_DOC}]
      label: '(?i)document content'
      hidden_editor: true
      # iframe.chat-hidden is named too, so only the cross-origin rule keeps
      # the agent out of that hidden embed.
      hidden_frames: ['iframe.docs-texteventtarget-iframe', 'iframe.chat-hidden']
      keys: ['Control+Home', 'Control+End', 'ArrowRight', 'Control+Shift+ArrowLeft',
             'Shift+ArrowLeft', 'Backspace', 'Enter', 'Control+h', 'Control+Alt+m',
             'Control+Alt+z']
    # A suggestion card: Enter opens its reply box.
    - path: [{_DOC}]
      label: '(?is)(replace|delete):.*'
      keys: ['Enter']
    # The Find and replace inputs (no visible text of their own): Enter
    # replaces, Escape closes the dialog, Tab moves between them.
    - path: [{_DOC}]
      label: '.*'
      keys: ['Enter', 'Escape', 'Tab']
    # Another document whose text-event target may not open Find and replace.
    - path: ['^/document/d/NOHOTKEY(/.*)?$']
      label: '(?i)document content'
      hidden_editor: true
      hidden_frames: ['iframe.docs-texteventtarget-iframe']
      keys: ['Control+End', 'Backspace']
    # Another document whose rule may enter the frame but lacks the
    # hidden_editor opt-in.
    - path: ['^/document/d/NOEDITOR(/.*)?$']
      label: '(?i)document content'
      hidden_frames: ['iframe.docs-texteventtarget-iframe']
      keys: ['ArrowRight']
    # Any keyboard command at all.
    - path: ['^/document/d/ANYKEY(/.*)?$']
      label: '(?i)document content'
      hidden_editor: true
      hidden_frames: ['iframe.docs-texteventtarget-iframe']
      keys: ['*']
  localhost:
    - path: ['^/widget$']
      label: '.*'
      keys: ['*']
"""


def _yolo_dir(tmp_path):
    return (tmp_path / "yolo-profile").resolve()


@pytest.fixture
def server(tmp_path):
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness

    allowlist = tmp_path / "allowlist.yaml"
    # An allow_all scratch profile that may read both origins.
    allowlist.write_text(_ALLOWLIST + (
        "profiles:\n"
        f"  {_yolo_dir(tmp_path)}:\n"
        "    allow_all: true\n"
        "    read:\n"
        "      tranco: {enabled: false}\n"
        "      website_overrides:\n"
        "        127.0.0.1: ['.*']\n"
        "        localhost: ['.*']\n"))
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    harness = McpServerHarness(cache_dir, allowlist_path=allowlist)
    harness.start()
    yield harness
    harness.stop()


def _text(res) -> str:
    return "".join(c.text for c in (res.content or []) if getattr(c, "type", None) == "text")


async def _call(mcp, tool: str, args: dict) -> str:
    """A tool's result text: the JSON result, or the refusal message."""
    try:
        return _text(await mcp.call_tool(tool, args))
    except Exception as e:  # noqa: BLE001 — the SDK may raise on a ValidationError
        return str(e)


async def _ok(mcp, tool: str, args: dict) -> dict:
    """Call a tool that must succeed; fail with its message if not."""
    out = await _call(mcp, tool, args)
    try:
        return json.loads(out)
    except ValueError:
        raise AssertionError(f"{tool}({args}) failed: {out}") from None


class Doc:
    """One tab on the test document, driven only through MCP tools."""

    def __init__(self, mcp, tab: str):
        self.mcp, self.tab = mcp, tab

    async def click(self, sel: str) -> str:
        return await _call(self.mcp, "click", {"css_selector": sel, "id": self.tab})

    async def type(self, sel: str, value: str) -> str:
        return await _call(self.mcp, "insert_text", {"css_selector": sel, "value": value, "id": self.tab})

    async def key(self, sel: str, key: str) -> str:
        return await _call(self.mcp, "press_key", {"css_selector": sel, "key": key, "id": self.tab})

    async def texts(self, sel: str) -> "list[str]":
        res = await _ok(self.mcp, "query_selector_all",
                        {"css_selector": sel, "id": self.tab, "limit": 50})
        return [e["text"] for e in res["elements"]]

    async def text(self, sel: str) -> str:
        res = await _ok(self.mcp, "query_selector", {"css_selector": sel, "id": self.tab})
        assert res["found"], sel
        return res["element"]["text"]

    async def html(self, sel: str) -> str:
        res = await _ok(self.mcp, "query_selector", {"css_selector": sel, "id": self.tab,
                                                     "include_html": True})
        return res["element"]["html"]

    async def body_html(self) -> str:
        return await self.html("#doc-body")

    async def display(self, sel: str) -> str:
        res = await _ok(self.mcp, "query_selector", {"css_selector": sel, "id": self.tab})
        style = res["element"]["attributes"].get("style", "")
        return style.replace(" ", "").removeprefix("display:").rstrip(";")

    async def into_editor(self) -> None:
        await _ok(self.mcp, "switch_to_frame",
                  {"css_selector": "iframe.docs-texteventtarget-iframe", "id": self.tab})

    async def out_of_editor(self) -> None:
        await _ok(self.mcp, "switch_to_default_content", {"id": self.tab})

    async def editor_keys(self, *keys: str) -> None:
        """Press ``keys`` in order on the text-event target; each must be sent."""
        await self.into_editor()
        for k in keys:
            _ok_key(await self.key("#tet", k))
        await self.out_of_editor()

    async def editor_type(self, value: str) -> None:
        await self.into_editor()
        out = await self.type("#tet", value)
        assert json.loads(out)["inserted"] is True, out
        await self.out_of_editor()


async def _open(mcp, tmp_path, url: str, *, profile_dir=None) -> Doc:
    profile_dir = profile_dir or (tmp_path / "profile").resolve()
    res = await mcp.call_tool("new_blank_tab", {"profile_dir": str(profile_dir)})
    tab = json.loads(res.content[0].text)["id"]
    await _ok(mcp, "navigate", {"url": url, "id": tab})
    return Doc(mcp, tab)


def _ok_click(out: str) -> None:
    assert json.loads(out)["clicked"] is True, out


def _ok_key(out: str) -> None:
    assert json.loads(out)["pressed"] is True, out


def _ok_type(out: str) -> None:
    assert json.loads(out)["inserted"] is True, out


async def _switch_to_suggesting(doc: Doc) -> None:
    _ok_click(await doc.click("#docs-toolbar-mode-switcher"))
    _ok_click(await doc.click("#mode-suggesting"))
    assert await doc.text("#docs-toolbar-mode-switcher") == "Suggesting"


async def _find_and_replace(doc: Doc, find: str, repl: str) -> None:
    _ok_click(await doc.click("#docs-edit-menu"))
    _ok_click(await doc.click("#menu-find-replace"))
    _ok_type(await doc.type("#fr-find", find))
    _ok_type(await doc.type("#fr-replace", repl))
    _ok_click(await doc.click("#fr-replace-btn"))


async def _select_by_find(doc: Doc, words: str) -> None:
    """Control+h, type ``words`` in Find (the match becomes the selection), Escape."""
    await doc.editor_keys("Control+h")
    assert await doc.display("#findreplace") == "block"
    _ok_type(await doc.type("#fr-find", words))
    assert await doc.text("#fr-status") == "1 of 1"
    _ok_key(await doc.key("#fr-find", "Escape"))
    assert await doc.display("#findreplace") == "none"


async def _assert_one_replace_suggestion(doc: Doc) -> None:
    assert [t.strip() for t in await doc.texts("#doc-body del.sugg")] == [FIND]
    assert [t.strip() for t in await doc.texts("#doc-body ins.sugg")] == [REPLACE]
    cards = await doc.texts("#sidebar .suggestion-card")
    assert len(cards) == 1 and cards[0].startswith("Replace:"), cards


# -- suggested edits ------------------------------------------------------------

@pytest.mark.asyncio
async def test_suggest_an_edit_delete_a_sentence_and_reply(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)

        # Mode switcher (role=button, no tabindex), then the menuitemradio
        # "Suggesting", which reacts only to mouseover/mousedown/mouseup.
        assert await doc.text("#docs-toolbar-mode-switcher") == "Editing"
        await _switch_to_suggesting(doc)

        # Edit -> Find and replace (role=menuitem), fill the dialog, Replace.
        await _find_and_replace(doc, FIND, REPLACE)
        await _assert_one_replace_suggestion(doc)

        # In the hidden text-event target: select the last sentence backwards from
        # the end (13 words, then the space before), then Backspace it.
        await doc.editor_keys("Control+End", *["Control+Shift+ArrowLeft"] * 13,
                              "Shift+ArrowLeft", "Backspace")
        deleted = await doc.texts("#doc-body del.sugg")
        assert [t.strip() for t in deleted] == [FIND, LAST_SENTENCE.strip()], deleted
        assert '<del class="sugg"> My scholarly work' in await doc.body_html()

        # The same dialog driven by keyboard instead of the menu: Control+h into
        # the hidden editor opens it, typing in Find moves the selection, Escape
        # closes it. (Folded in from the deleted keyboard find-and-replace test,
        # whose reply tail was byte-for-byte the one below.)
        await _select_by_find(doc, "four books")

        # Reply on the card from the replace: Enter opens the reply box.
        _ok_key(await doc.key("#card-1", "Enter"))
        _ok_type(await doc.type("#reply-input-1", REPLY))
        _ok_click(await doc.click("#reply-btn-1"))
        assert await doc.texts("#card-1 .reply") == [REPLY]


@pytest.mark.asyncio
async def test_insert_after_an_anchor_then_read_it_back_from_the_mirror(
        server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)

        # Find the anchor (it becomes the selection), Escape, ArrowRight to
        # collapse the caret to its end, then type into the hidden editor.
        await _select_by_find(doc, ANCHOR)
        await doc.editor_keys("ArrowRight")
        await doc.editor_type(INSERTED)

        html = await doc.body_html()
        assert f'{ANCHOR}<ins class="sugg">{INSERTED}</ins>' in html, html
        assert "<del" not in html                         # the anchor itself is untouched
        assert [t for t in await doc.texts("#doc-body ins.sugg")] == [INSERTED.strip()]

        # The body is "drawn", so read it through the screen-reader mirror.
        assert await doc.display("#a11y-mirror") == "none"
        await doc.editor_keys("Control+Alt+z")
        assert await doc.display("#a11y-mirror") == "block"
        mirror = await doc.text("#a11y-mirror")
        assert ANCHOR + INSERTED in mirror, mirror
        assert [t.strip() for t in await doc.texts("#a11y-mirror ins")] == [INSERTED.strip()]


@pytest.mark.asyncio
async def test_an_entry_in_a_closed_menu_is_refused_as_not_visible(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        before = await doc.body_html()

        # Hidden while its menu is closed: the snapshot cannot see the menu's
        # display:none, so only the LIVE visibility check refuses it. No parse of
        # the served HTML yields this verdict -- computed style does -- which is
        # why this one assertion stays in e2e while its former siblings
        # (aria-disabled, label miss, decoy) moved down: those are pure
        # `(rules, node)` decisions, pinned over the same real rules by
        # test/unit/mcp/validator/test_write_gates.py::
        # test_click_an_inert_or_decoy_menuitem_is_refused and
        # ::test_click_a_menuitem_whose_text_misses_the_label_is_refused.
        out = await doc.click("#menu-find-replace")
        assert "not visible" in out, out
        assert await doc.display("#findreplace") == "none"

        # And the refusal really was inert -- asserted here, where the gate did
        # NOT refuse before the DOM was read, so "nothing happened" can fail.
        assert await doc.body_html() == before


async def _assert_cross_domain_ignored(doc: Doc, frame: str) -> None:
    """``frame`` is refused as cross-domain, and nothing in it is reachable."""
    out = await _call(doc.mcp, "switch_to_frame", {"css_selector": frame, "id": doc.tab})
    assert "cross-domain frame ignored" in out, out
    # Still at the top document: its own content reads, the widget's doesn't.
    assert await doc.text("#docs-toolbar-mode-switcher") in ("Editing", "Suggesting")
    res = await _ok(doc.mcp, "query_selector", {"css_selector": "#widget-btn", "id": doc.tab})
    assert res["found"] is False
    # Nothing inside it can be clicked, typed into or key-pressed from here.
    assert "no element matches" in await doc.click("#widget-btn")
    assert "no element matches" in await doc.type("#widget-box", "x")
    assert "no element matches" in await doc.key("#widget-box", "Enter")


@pytest.mark.asyncio
# `#chat-frame` only: `#chat-hidden` differs just in being zero-size and named
# in `hidden_frames`, which changes nothing once the origin check has refused.
@pytest.mark.parametrize("frame", ["#chat-frame"])
async def test_a_cross_domain_embed_is_ignored(server, mcp_client_session, site, tmp_path, frame):
    # #chat-frame is visible; #chat-hidden is zero-size and named in this
    # page's hidden_frames. The other origin is readable and fully allow-listed,
    # so only the cross-domain rule keeps the agent out.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _assert_cross_domain_ignored(doc, frame)


@pytest.mark.asyncio
# The `check_landed` path is profile-independent, so the yolo parameter ran the
# same code to the same assertion -- at a second 10s poll, the slowest duplicate
# in the file.
@pytest.mark.parametrize("yolo", [False])
async def test_a_frame_that_moves_cross_domain_after_entry_is_refused(
        server, mcp_client_session, site, tmp_path, yolo):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH,
                          profile_dir=_yolo_dir(tmp_path) if yolo else None)
        await _ok(mcp, "switch_to_frame", {"css_selector": "#help-frame", "id": doc.tab})
        assert await doc.text("#help-text") == "HELP"
        _ok_click(await doc.click("#help-go"))          # the frame moves to the other origin

        # Poll a read inside the frame until the move lands: the first action
        # after it is refused, and the tab is back at its top.
        out = ""
        for _ in range(40):
            out = await _call(mcp, "query_selector", {"css_selector": "#help-text", "id": doc.tab})
            if "gone or has changed" in out:
                break
            await asyncio.sleep(0.25)
        assert "gone or has changed" in out, out
        out = await doc.click("#widget-btn")
        assert "clicked" not in out, out
        assert await doc.text("#docs-toolbar-mode-switcher") == "Editing"
        res = await _ok(mcp, "query_selector", {"css_selector": "#widget-out", "id": doc.tab})
        assert res["found"] is False
