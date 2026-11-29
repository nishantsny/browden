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

        # Reply on the card from the replace: Enter opens the reply box.
        _ok_key(await doc.key("#card-1", "Enter"))
        _ok_type(await doc.type("#reply-input-1", REPLY))
        _ok_click(await doc.click("#reply-btn-1"))
        assert await doc.texts("#card-1 .reply") == [REPLY]


@pytest.mark.asyncio
async def test_find_and_replace_by_keyboard_then_reply_on_the_card(
        server, mcp_client_session, site, tmp_path):
    # The same suggestion as the menu path: Control+h opens the dialog, Tab moves
    # to "Replace with", Enter replaces, Escape closes; then Enter on the card,
    # a reply, and the Reply button.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)

        await doc.editor_keys("Control+h")
        assert await doc.display("#findreplace") == "block"
        _ok_type(await doc.type("#fr-find", FIND))
        _ok_key(await doc.key("#fr-find", "Tab"))
        assert await doc.text("#fr-focus") == "Replace with"
        _ok_type(await doc.type("#fr-replace", REPLACE))
        _ok_key(await doc.key("#fr-replace", "Enter"))
        _ok_key(await doc.key("#fr-replace", "Escape"))
        assert await doc.display("#findreplace") == "none"
        await _assert_one_replace_suggestion(doc)

        _ok_key(await doc.key("#card-1", "Enter"))
        _ok_type(await doc.type("#reply-input-1", REPLY))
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


# -- inserting text: the hidden editor, new paragraphs, the screen-reader mirror -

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
async def test_a_new_first_line_above_the_first_paragraph(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)

        await doc.editor_keys("Control+End", "Control+Home")
        await doc.editor_type(LETTERHEAD)
        await doc.editor_keys("Enter")

        # The serializer returns the outer element and spells the break <br/>.
        inner = (await doc.body_html()).split(">", 1)[1].replace("<br/>", "<br>")
        assert inner.startswith(f'<ins class="sugg">{LETTERHEAD}<br></ins>Her mentors describe'), inner


# -- comments on a selection ------------------------------------------------------

COMMENT = "Chen's guide line 40: do not discuss your citation records"


@pytest.mark.asyncio
async def test_comment_on_a_selection_by_keyboard(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _select_by_find(doc, "40,000 citations")
        await doc.editor_keys("Control+Alt+m")
        assert await doc.display("#comment-box") == "block"
        _ok_type(await doc.type("#comment-input", COMMENT))
        _ok_click(await doc.click("#comment-submit"))

        assert await doc.texts("#sidebar .comment-card .quote") == ["40,000 citations"]
        assert await doc.texts("#sidebar .comment-card .comment-body") == [COMMENT]
        assert await doc.display("#comment-box") == "none"


@pytest.mark.asyncio
async def test_comment_on_a_selection_from_the_insert_menu(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _select_by_find(doc, "four books")
        _ok_click(await doc.click("#docs-insert-menu"))
        _ok_click(await doc.click("#menu-insert-comment"))
        _ok_type(await doc.type("#comment-input", COMMENT))
        _ok_click(await doc.click("#comment-submit"))

        assert await doc.texts("#sidebar .comment-card .quote") == ["four books"]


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
        assert await doc.display("#findreplace") == "none"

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
async def test_keys_the_rule_does_not_list_are_refused(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _switch_to_suggesting(doc)
        before = await doc.body_html()

        await doc.into_editor()
        _ok_key(await doc.key("#tet", "Control+End"))
        _ok_key(await doc.key("#tet", "Shift+ArrowLeft"))   # one character selected
        # None of these is listed for the editor: an editing key, two chords, a
        # character key, Shift+letter, and paste.
        for key in ("Delete", "Shift+End", "Shift+ArrowRight", "a", "Shift+a", "Control+v"):
            out = await doc.key("#tet", key)
            assert "no press-key rule authorizes" in out, (key, out)
        # Typing goes through insert_text, which this rule does not cover for a
        # visible field labelled something else.
        await doc.out_of_editor()

        assert await doc.body_html() == before
        assert await doc.texts("#sidebar [role=listitem]") == []


@pytest.mark.asyncio
async def test_a_wildcard_rule_sends_a_character_key_and_paste(server, mcp_client_session, site, tmp_path):
    # keys: ['*'] — any keyboard command. The mock echoes every keydown and
    # cancels the paste itself, so no clipboard content enters the page.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _ANY_KEY_DOC_PATH)
        await doc.editor_keys("Control+Home", "Shift+x", "Control+v", "F5")
        assert await doc.texts("#keylog span") == [
            "[ctrl|Home]", "[shift|X]", "[ctrl|v]", "[|F5]"]
        assert (await doc.text("#doc-body")).startswith("XHer mentors")


@pytest.mark.asyncio
async def test_control_h_is_refused_where_the_rule_does_not_list_it(
        server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _NO_HOTKEY_DOC_PATH)
        await doc.into_editor()
        _ok_key(await doc.key("#tet", "Control+End"))       # the rule does apply here
        out = await doc.key("#tet", "Control+h")
        assert "no press-key rule authorizes" in out, out
        await doc.out_of_editor()
        assert await doc.display("#findreplace") == "none"


@pytest.mark.asyncio
async def test_the_hidden_editor_is_refused_without_the_opt_in(
        server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _NO_EDITOR_DOC_PATH)
        before = await doc.body_html()
        await doc.into_editor()
        # The labels and the key match, but the zero-size editor is not visible.
        out = await doc.type("#tet", INSERTED)
        assert "not visible" in out, out
        out = await doc.key("#tet", "ArrowRight")
        assert "not visible" in out, out
        await doc.out_of_editor()
        assert await doc.body_html() == before
        assert await doc.texts("#keylog span") == []


@pytest.mark.asyncio
async def test_rules_for_one_document_do_not_reach_another(server, mcp_client_session, site, tmp_path):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _OTHER_DOC_PATH)
        out = await doc.click("#docs-toolbar-mode-switcher")
        assert "no click rule authorizes" in out, out
        # No rule for this document names the zero-size text-event frame, so it
        # cannot even be entered.
        out = await _call(mcp, "switch_to_frame",
                          {"css_selector": "iframe.docs-texteventtarget-iframe", "id": doc.tab})
        assert "not visible" in out, out
        assert await doc.texts("#keylog span") == []


# -- cross-domain embedded frames: ignored, in every profile ---------------------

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
@pytest.mark.parametrize("frame", ["#chat-frame", "#chat-hidden"])
async def test_a_cross_domain_embed_is_ignored(server, mcp_client_session, site, tmp_path, frame):
    # #chat-frame is visible; #chat-hidden is zero-size and named in this
    # page's hidden_frames. The other origin is readable and fully allow-listed,
    # so only the cross-domain rule keeps the agent out.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        await _assert_cross_domain_ignored(doc, frame)


@pytest.mark.asyncio
@pytest.mark.parametrize("frame", ["#chat-frame", "#chat-hidden"])
async def test_allow_all_ignores_a_cross_domain_embed_too(
        server, mcp_client_session, site, tmp_path, frame):
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH, profile_dir=_yolo_dir(tmp_path))
        await _assert_cross_domain_ignored(doc, frame)


@pytest.mark.asyncio
async def test_allow_all_still_drives_the_same_origin_text_event_frame(
        server, mcp_client_session, site, tmp_path):
    # The Docs typing frame is a script-written about:blank frame: the page's
    # own origin, so allow_all enters it (and types) like any profile with the opt-in.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH, profile_dir=_yolo_dir(tmp_path))
        await doc.editor_keys("Control+Home")
        await doc.editor_type("Z")
        assert (await doc.text("#doc-body")).startswith("ZHer mentors")


@pytest.mark.asyncio
@pytest.mark.parametrize("yolo", [False, True])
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



@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["\ue009v", "x\ue007"])
async def test_insert_text_with_webdriver_special_code_points_is_refused(
        server, mcp_client_session, site, tmp_path, value):
    # U+E009 is Control (so "\ue009v" would paste), U+E007 is Enter: no rule
    # lists those keys, so the text is refused before anything is typed.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        _ok_click(await doc.click("#docs-edit-menu"))
        _ok_click(await doc.click("#menu-find-replace"))
        out = await doc.type("#fr-find", value)
        assert "special-key code point" in out, out
        res = await _ok(mcp, "query_selector", {"css_selector": "#fr-find", "id": doc.tab})
        assert res["element"]["attributes"].get("value", "") == ""
        assert await doc.text("#fr-status") == ""



@pytest.mark.asyncio
async def test_a_newline_into_the_find_input_is_refused(server, mcp_client_session, site, tmp_path):
    # The driver presses "\n" as Enter: in a single-line input that would run the
    # replace (or submit a form) with no press-key rule.
    async with mcp_client_session(server) as mcp:
        doc = await _open(mcp, tmp_path, site + _DOC_PATH)
        _ok_click(await doc.click("#docs-edit-menu"))
        _ok_click(await doc.click("#menu-find-replace"))
        out = await doc.type("#fr-find", "four books\n")
        assert "newline" in out, out
        assert await doc.text("#fr-status") == ""
