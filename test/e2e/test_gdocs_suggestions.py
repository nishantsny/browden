"""End-to-end: a suggested edit plus a reply on a Google-Docs-like page, through the MCP tools.

``pages/gdocs_like.html`` copies the structures that stopped browden on a real
Google Doc (see the page's header comment): Closure-style menus whose entries
are ``div role=menuitem|menuitemradio`` with no tabindex and react only to mouse
events; a body drawn by script, taking keys in a contenteditable inside a
script-written ``about:blank`` iframe; suggestions rendered as
``<del class=sugg>`` / ``<ins class=sugg>`` with a card in the sidebar.

The positive path is the whole workflow, every step a real MCP tool call under a
real allowlist that grants exactly what the workflow needs: switch to
Suggesting through the mode menu, Edit -> Find and replace, type Find /
Replace-with, click Replace (a second path opens the dialog with Control+h
and replaces with Enter), select the last sentence with key chords inside the
text-event iframe and Backspace it, then reply on the first suggestion card.

The negative cases each assert the refusal *and* that the page did not change:
an ``aria-disabled`` entry, an entry hidden while its menu is closed, a chord and
an editing key the rule does not list, Control+h on a document whose rule
leaves it out, a plain character key, paste even when
listed, an entry whose text misses the click label, and a decoy entry.

The page is served on ``127.0.0.1``, opted in for plain http by a read override;
the run is local and offline.
"""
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

FIND = "published more than 80 journal papers and 200 conference papers, and hold 123 patents"
REPLACE = "and hold over 100 patents"
LAST_SENTENCE = " My scholarly work has received over 40,000 citations with an h-index of 93."
REPLY = "Chen's guide line 40: do not discuss your publication or citation records"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in (_DOC_PATH, _OTHER_DOC_PATH, _NO_HOTKEY_DOC_PATH):
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(_PAGE)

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


# Exactly what the workflow needs, on one document path only — the shape of the
# rules for a real Google Doc (see configs/samples/allow_google_docs_suggestions.yaml).
_ALLOWLIST = r"""
read:
  enabled: true
  tranco: {enabled: false}
  website_overrides:
    127.0.0.1: ['^/document/d/.*']
click:
  127.0.0.1:
    - path: ['^/document/d/TESTDOC(/.*)?$']
      label: '(?i)(edit|editing|suggesting|undo|find and replace|replace|reply)'
write-text:
  127.0.0.1:
    - path: ['^/document/d/TESTDOC(/.*)?$']
      label: '(?i)(find|replace with|reply)'
press-key:
  127.0.0.1:
    # The text-event target: select backwards from the end, then delete.
    # Control+v is listed only to prove paste is refused regardless.
    - path: ['^/document/d/TESTDOC(/.*)?$']
      label: '(?i)document content'
      keys: ['End', 'Control+Shift+ArrowLeft', 'Shift+ArrowLeft', 'Backspace', 'Control+h',
             'Control+v']
    # A suggestion card: Enter opens its reply box.
    - path: ['^/document/d/TESTDOC(/.*)?$']
      label: '(?is)(replace|delete):.*'
      keys: ['Enter']
    # The Find and replace inputs (no visible text of their own): Enter
    # replaces, Escape closes the dialog.
    - path: ['^/document/d/TESTDOC(/.*)?$']
      label: '.*'
      keys: ['Enter', 'Escape']
    # Another document whose text-event target may not open Find and replace.
    - path: ['^/document/d/NOHOTKEY(/.*)?$']
      label: '(?i)document content'
      keys: ['End', 'Backspace']
"""


@pytest.fixture
def server(tmp_path):
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness

    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(_ALLOWLIST)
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
    """Call a write/read tool that must succeed; fail with its message if not."""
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

    async def type(self, sel: str, value: str) -> dict:
        return await _ok(self.mcp, "insert_text", {"css_selector": sel, "value": value, "id": self.tab})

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

    async def body_html(self) -> str:
        res = await _ok(self.mcp, "query_selector", {"css_selector": "#doc-body", "id": self.tab,
                                                     "include_html": True})
        return res["element"]["html"]

    async def into_editor(self) -> None:
        await _ok(self.mcp, "switch_to_frame",
                  {"css_selector": "iframe.docs-texteventtarget-iframe", "id": self.tab})

    async def out_of_editor(self) -> None:
        await _ok(self.mcp, "switch_to_default_content", {"id": self.tab})


async def _open(mcp, tmp_path, url: str) -> Doc:
    res = await mcp.call_tool("new_blank_tab", {"profile_dir": str((tmp_path / "profile").resolve())})
    tab = json.loads(res.content[0].text)["id"]
    await _ok(mcp, "navigate", {"url": url, "id": tab})
    return Doc(mcp, tab)


def _ok_click(out: str) -> None:
    assert json.loads(out)["clicked"] is True, out


def _ok_key(out: str) -> None:
    assert json.loads(out)["pressed"] is True, out


async def _switch_to_suggesting(doc: Doc) -> None:
    _ok_click(await doc.click("#docs-toolbar-mode-switcher"))
    _ok_click(await doc.click("#mode-suggesting"))
    assert await doc.text("#docs-toolbar-mode-switcher") == "Suggesting"


async def _find_and_replace(doc: Doc, find: str, repl: str) -> None:
    _ok_click(await doc.click("#docs-edit-menu"))
    _ok_click(await doc.click("#menu-find-replace"))
    await doc.type("#fr-find", find)
    await doc.type("#fr-replace", repl)
    _ok_click(await doc.click("#fr-replace-btn"))


# -- the positive path ---------------------------------------------------------

@pytest.mark.asyncio
async def test_suggest_an_edit_delete_a_sentence_and_reply(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)

        # 1-3. Mode switcher (role=button, no tabindex), then the menuitemradio
        # "Suggesting", which reacts only to mouseover/mousedown/mouseup.
        assert await doc.text("#docs-toolbar-mode-switcher") == "Editing"
        await _switch_to_suggesting(doc)

        # 4-7. Edit -> Find and replace (role=menuitem), fill the dialog, Replace.
        await _find_and_replace(doc, FIND, REPLACE)

        # 8. The replace is a suggestion: a del/ins pair and a new card.
        assert [t.strip() for t in await doc.texts("#doc-body del.sugg")] == [FIND]
        assert [t.strip() for t in await doc.texts("#doc-body ins.sugg")] == [REPLACE]
        cards = await doc.texts("#sidebar [role=listitem]")
        assert len(cards) == 1 and cards[0].startswith("Replace:"), cards

        # 9. Into the text-event iframe; select the last sentence backwards from
        # the end with chords, then Backspace it. 13 words, then the space before.
        await doc.into_editor()
        _ok_key(await doc.key("#tet", "End"))
        for _ in range(13):
            _ok_key(await doc.key("#tet", "Control+Shift+ArrowLeft"))
        _ok_key(await doc.key("#tet", "Shift+ArrowLeft"))
        _ok_key(await doc.key("#tet", "Backspace"))
        await doc.out_of_editor()

        deleted = await doc.texts("#doc-body del.sugg")
        assert [t.strip() for t in deleted] == [FIND, LAST_SENTENCE.strip()], deleted
        assert '<del class="sugg"> My scholarly work' in await doc.body_html()

        # 10. Reply on the card from step 8: Enter opens the reply box.
        _ok_key(await doc.key("#card-1", "Enter"))
        await doc.type("#reply-input-1", REPLY)
        _ok_click(await doc.click("#reply-btn-1"))
        assert await doc.texts("#card-1 .reply") == [REPLY]


@pytest.mark.asyncio
async def test_in_editing_mode_a_replace_just_changes_the_text(
        server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _find_and_replace(doc, FIND, REPLACE)
        body = await doc.text("#doc-body")
        assert REPLACE in body and FIND not in body
        assert await doc.texts("#doc-body del.sugg, #doc-body ins.sugg") == []
        assert await doc.texts("#sidebar [role=listitem]") == []


@pytest.mark.asyncio
async def test_find_and_replace_by_keyboard_shortcut(server, mcp_client_session, site, tmp_path):
    # The same suggestion as the menu path, with Control+h to open the dialog,
    # Enter in it to replace and Escape to close it.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)

        await doc.into_editor()
        _ok_key(await doc.key("#tet", "Control+h"))
        await doc.out_of_editor()
        assert await _dialog_display(doc) == "block"

        await doc.type("#fr-find", FIND)
        await doc.type("#fr-replace", REPLACE)
        _ok_key(await doc.key("#fr-replace", "Enter"))
        _ok_key(await doc.key("#fr-replace", "Escape"))
        assert await _dialog_display(doc) == "none"

        assert [t.strip() for t in await doc.texts("#doc-body del.sugg")] == [FIND]
        assert [t.strip() for t in await doc.texts("#doc-body ins.sugg")] == [REPLACE]
        cards = await doc.texts("#sidebar [role=listitem]")
        assert len(cards) == 1 and cards[0].startswith("Replace:"), cards


async def _dialog_display(doc: Doc) -> str:
    res = await _ok(doc.mcp, "query_selector", {"css_selector": "#findreplace", "id": doc.tab})
    return res["element"]["attributes"]["style"].replace(" ", "").removeprefix("display:").rstrip(";")


# -- refusals: each leaves the page exactly as it was ---------------------------

@pytest.mark.asyncio
async def test_menu_entries_the_gates_refuse(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        before = await doc.body_html()

        # Hidden while its menu is closed: the snapshot cannot see the menu's
        # display:none, so the live visibility check refuses it.
        out = await doc.click("#menu-find-replace")
        assert "not visible" in out, out
        assert (await _ok(mcp, "query_selector",
                          {"css_selector": "#findreplace", "id": doc.tab}))["element"]["attributes"][
            "style"].replace(" ", "") == "display:none"

        _ok_click(await doc.click("#docs-edit-menu"))   # open it for the rest

        # aria-disabled (its text "Undo" does match the label).
        out = await doc.click("#menu-undo")
        assert "not a clickable control" in out, out

        # Text misses the click label.
        out = await doc.click("#menu-delete-doc")
        assert "does not match any click label" in out, out

        # A decoy entry: agent-bait markup, though "Replace" matches the label.
        out = await doc.click("#menu-decoy")
        assert "not a clickable control" in out, out

        assert await doc.body_html() == before


@pytest.mark.asyncio
async def test_keys_the_gates_refuse(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)
        before = await doc.body_html()

        await doc.into_editor()
        _ok_key(await doc.key("#tet", "End"))
        _ok_key(await doc.key("#tet", "Shift+ArrowLeft"))   # one character selected

        # Delete is an editing key the rule does not list; Shift+End and
        # Shift+ArrowRight are chords it does not list.
        for key in ("Delete", "Shift+End", "Shift+ArrowRight"):
            out = await doc.key("#tet", key)
            assert "no press-key rule authorizes" in out, (key, out)
        # A plain character key is never sent, listed or not.
        for key in ("a", "Shift+a"):
            out = await doc.key("#tet", key)
            assert "would type a character" in out, (key, out)
        # Paste is never sent, even though the rule lists Control+v.
        out = await doc.key("#tet", "Control+v")
        assert "paste" in out, out
        await doc.out_of_editor()

        assert await doc.body_html() == before
        assert await doc.texts("#sidebar [role=listitem]") == []


@pytest.mark.asyncio
async def test_control_h_is_refused_where_the_rule_does_not_list_it(
        server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _NO_HOTKEY_DOC_PATH)
        await doc.into_editor()
        _ok_key(await doc.key("#tet", "End"))            # the rule does apply here
        out = await doc.key("#tet", "Control+h")
        assert "no press-key rule authorizes" in out, out
        await doc.out_of_editor()
        assert await _dialog_display(doc) == "none"


@pytest.mark.asyncio
async def test_rules_for_one_document_do_not_reach_another(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _OTHER_DOC_PATH)
        out = await doc.click("#docs-toolbar-mode-switcher")
        assert "no click rule authorizes" in out, out
        await doc.into_editor()
        out = await doc.key("#tet", "Backspace")
        assert "no press-key rule authorizes" in out, out
