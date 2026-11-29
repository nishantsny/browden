"""End-to-end: the press-key primitive against a real (headless) Chrome.

Goes through ``BrowserSessionManager.press_key`` -> ``GatedPage`` ->
``backend.press_key_target`` — the same path the ``press_key`` MCP tool takes — so
it exercises the live chain: snapshot the one match -> visible/enabled -> JS ``focus()`` + ``send_keys``
of a control key or chord. The page is a keyboard-operable list of ``<li tabindex>`` rows
(the shape a coordinate ``click`` can't reach): each row's ``keydown`` handler
echoes what happened into ``#picked``, so re-querying that echo (the cache is
invalidated by the press) proves the key actually reached the focused element.
The page is an inline ``data:`` document, so the run is offline.
"""
import urllib.parse

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from gates import OPEN_FRAME_GATE, OPEN_GATE, OPEN_READ_GATE, open_hidden_editor_gate

HTML = """<html><body>
  <div id="picked"></div>
  <ul id="list">
    <li id="r1" class="row" tabindex="0">Egg</li>
    <li id="r2" class="row" tabindex="-1">Avocado</li>
    <li id="r3" class="row" tabindex="-1">Quinoa</li>
  </ul>
  <script>
    const picked = document.getElementById('picked');
    document.querySelectorAll('.row').forEach(row => {
      row.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
          picked.textContent = 'picked:' + row.textContent;
        } else if (e.key === 'ArrowDown' && row.nextElementSibling) {
          row.nextElementSibling.focus();
          picked.textContent = 'focus:' + row.nextElementSibling.textContent;
        }
      });
    });
  </script>
</body></html>"""

DATA_URL = "data:text/html," + urllib.parse.quote(HTML)


@pytest.fixture
def session(new_backend, tmp_path):
    backend = new_backend(tmp_path / "profile")
    return BrowserSessionManager(backend, namespace="e2e", start_reaper=False)


@pytest.mark.asyncio
async def test_enter_activates_focusable_row(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)

    # A <li tabindex="0"> is not a <button>/<a>, so click can't reach it — but
    # press-key focuses it and Enter fires its keydown handler.
    res = await session.press_key("#r1", "Enter", id=page["id"], gate=OPEN_GATE)
    assert res["pressed"] is True
    assert res["key"] == "Enter"
    assert res["id"] == page["id"]

    echo = await session.query_selector("#picked", id=page["id"], gate=OPEN_READ_GATE)
    assert echo["found"] is True
    assert echo["element"]["text"] == "picked:Egg"


@pytest.mark.asyncio
async def test_arrow_key_moves_selection(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)

    # ArrowDown on the first row moves focus to the next (roving tabindex) — proves
    # a navigation key is delivered to the focused element, not just Enter.
    await session.press_key("#r1", "ArrowDown", id=page["id"], gate=OPEN_GATE)
    echo = await session.query_selector("#picked", id=page["id"], gate=OPEN_READ_GATE)
    assert echo["element"]["text"] == "focus:Avocado"


@pytest.mark.asyncio
async def test_unsupported_key_refused(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)

    # A string that is not a key at all never reaches Chrome (the MCP gate
    # refuses it earlier too; the primitive is defence in depth).
    with pytest.raises(ValueError, match="unsupported key"):
        await session.press_key("#r1", "NotAKey", id=page["id"], gate=OPEN_GATE)


@pytest.mark.asyncio
async def test_ambiguous_selector_refused(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)

    # Three .row elements match — the backend refuses rather than press a key on an
    # arbitrary one (the DOM moved under a snapshot that had validated one match).
    with pytest.raises(ValueError, match="matched 3 live elements"):
        await session.press_key(".row", "Enter", id=page["id"], gate=OPEN_GATE)


CHORD_HTML = """<html><body>
  <div id="seen"></div>
  <div id="ed" contenteditable="true">text</div>
  <script>
    document.getElementById('ed').addEventListener('keydown', e => {
      if (['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return;
      const mods = ['ctrlKey', 'altKey', 'shiftKey', 'metaKey'].filter(m => e[m]).join(',');
      document.getElementById('seen').textContent += `[${mods}|${e.key}]`;
      e.preventDefault();
    });
  </script>
</body></html>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("key, seen", [
    ("Shift+ArrowRight", "[shiftKey|ArrowRight]"),
    ("Control+Shift+ArrowLeft", "[ctrlKey,shiftKey|ArrowLeft]"),
    ("Control+h", "[ctrlKey|h]"),
    ("Control+Alt+m", "[ctrlKey,altKey|m]"),
    ("Backspace", "[|Backspace]"),
    ("Delete", "[|Delete]"),
    ("Shift+a", "[shiftKey|A]"),
    ("Control+v", "[ctrlKey|v]"),
    ("F2", "[|F2]"),
])
async def test_chords_and_editing_keys_reach_a_contenteditable_with_their_modifiers(
        session, key, seen):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate("data:text/html," + urllib.parse.quote(CHORD_HTML),
                                  id=blank["id"], gate=OPEN_READ_GATE)
    await session.press_key("#ed", key, id=page["id"], gate=OPEN_GATE)
    # A second press proves the modifiers were released after the first.
    await session.press_key("#ed", "End", id=page["id"], gate=OPEN_GATE)
    echo = await session.query_selector("#seen", id=page["id"], gate=OPEN_READ_GATE)
    assert echo["element"]["text"] == seen + "[|End]"


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["Ctrl+h", "Enterr", "Control+"])
async def test_the_backend_refuses_malformed_keys_too(session, key):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate(DATA_URL, id=blank["id"], gate=OPEN_READ_GATE)
    with pytest.raises(ValueError, match="unsupported key"):
        await session.press_key("#r1", key, id=page["id"], gate=OPEN_GATE)



# A zero-size editor whose focus handler hands focus to another field — the
# hidden-editor path must not type into the field no gate judged.
TRAP_HTML = """<html><body>
  <input id="trap" type="text">
  <div id="trapped"></div>
  <div id="seen"></div>
  <div id="ed" contenteditable="true" style="width:0;height:0;overflow:hidden"></div>
  <div id="ok" contenteditable="true" style="width:0;height:0;overflow:hidden"></div>
  <script>
    const trap = document.getElementById('trap');
    // Whatever reaches the trap field is recorded where a read can see it.
    trap.addEventListener('keydown', e => {
      document.getElementById('trapped').textContent += '[' + e.key + ']';
    });
    trap.addEventListener('input', () => {
      document.getElementById('trapped').textContent += '(' + trap.value + ')';
    });
    document.getElementById('ed').addEventListener('focus', () => trap.focus());
    document.getElementById('ok').addEventListener('keydown', e => {
      document.getElementById('seen').textContent += e.key;
      e.preventDefault();
    });
  </script>
</body></html>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["insert_text", "press_key"])
async def test_a_hidden_editor_whose_focus_moves_elsewhere_gets_nothing(session, action):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate("data:text/html," + urllib.parse.quote(TRAP_HTML),
                                  id=blank["id"], gate=OPEN_READ_GATE)
    with pytest.raises(ValueError, match="focus moved off the target element"):
        if action == "insert_text":
            await session.insert_text("#ed", "secret", id=page["id"], gate=open_hidden_editor_gate())
        else:
            await session.press_key("#ed", "Control+v", id=page["id"], gate=open_hidden_editor_gate())
    trapped = await session.query_selector("#trapped", id=page["id"], gate=OPEN_READ_GATE)
    assert trapped["element"]["text"] == ""     # not one key reached the trap field


@pytest.mark.asyncio
async def test_a_hidden_editor_that_keeps_focus_receives_the_text(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate("data:text/html," + urllib.parse.quote(TRAP_HTML),
                                  id=blank["id"], gate=OPEN_READ_GATE)
    await session.insert_text("#ok", "hi", id=page["id"], gate=open_hidden_editor_gate())
    await session.press_key("#ok", "Enter", id=page["id"], gate=open_hidden_editor_gate())
    echo = await session.query_selector("#seen", id=page["id"], gate=OPEN_READ_GATE)
    assert echo["element"]["text"] == "hiEnter"



# The editor sits in a (visible, same-origin) iframe; its focus handler hands
# focus to an <input> on the PARENT page. The frame's own activeElement stays on
# the editor, so only the document-has-focus / ancestor-frame checks catch it.
PARENT_TRAP_HTML = """<html><body>
  <input id="ptrap" type="text"><div id="trapped"></div>
  <iframe id="f" style="width:80px;height:40px"></iframe>
  <script>
    const t = document.getElementById('ptrap');
    t.addEventListener('keydown', e => { document.getElementById('trapped').textContent += '[' + e.key + ']'; });
    t.addEventListener('input', () => { document.getElementById('trapped').textContent += '(' + t.value + ')'; });
    const d = document.getElementById('f').contentDocument;
    d.open();
    d.write('<div id="ed" contenteditable="true" style="width:0;height:0;overflow:hidden"></div>');
    d.close();
    d.getElementById('ed').addEventListener('focus', () => t.focus());
  </script>
</body></html>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["insert_text", "press_key"])
async def test_a_frame_editor_whose_focus_moves_to_the_parent_gets_nothing(session, action):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate("data:text/html," + urllib.parse.quote(PARENT_TRAP_HTML),
                                  id=blank["id"], gate=OPEN_READ_GATE)
    await session.enter_frame("#f", id=page["id"], gate=OPEN_FRAME_GATE)
    with pytest.raises(ValueError, match="focus moved off the target element"):
        if action == "insert_text":
            await session.insert_text("#ed", "secret", id=page["id"], gate=open_hidden_editor_gate())
        else:
            await session.press_key("#ed", "Control+v", id=page["id"], gate=open_hidden_editor_gate())
    await session.switch_to_default_content(id=page["id"], gate=OPEN_FRAME_GATE)
    trapped = await session.query_selector("#trapped", id=page["id"], gate=OPEN_READ_GATE)
    assert trapped["element"]["text"] == ""


# The editor's handler for the MODIFIER's keydown moves focus away. The check
# before the base key puts focus back on the admitted editor, so "v" lands there
# under Control — never in the field the page tried to redirect it to.
MOD_TRAP_HTML = """<html><body>
  <input id="trap" type="text"><div id="trapped"></div><div id="seen"></div>
  <div id="ed" contenteditable="true" style="width:0;height:0;overflow:hidden"></div>
  <script>
    const trap = document.getElementById('trap');
    trap.addEventListener('keydown', e => { document.getElementById('trapped').textContent += '[' + e.key + ']'; });
    document.getElementById('ed').addEventListener('keydown', e => {
      if (e.key === 'Control') { trap.focus(); return; }
      document.getElementById('seen').textContent += (e.ctrlKey ? 'ctrl+' : '') + e.key;
      e.preventDefault();
    });
  </script>
</body></html>"""


@pytest.mark.asyncio
async def test_a_modifier_keydown_that_moves_focus_does_not_redirect_the_base_key(session):
    blank = await session.new_blank_tab(max_tabs=10)
    page = await session.navigate("data:text/html," + urllib.parse.quote(MOD_TRAP_HTML),
                                  id=blank["id"], gate=OPEN_READ_GATE)
    await session.press_key("#ed", "Control+v", id=page["id"], gate=open_hidden_editor_gate())
    trapped = await session.query_selector("#trapped", id=page["id"], gate=OPEN_READ_GATE)
    assert trapped["element"]["text"] == ""          # "v" never reached the trap field
    seen = await session.query_selector("#seen", id=page["id"], gate=OPEN_READ_GATE)
    assert seen["element"]["text"] == "ctrl+v"       # it reached the admitted editor
