"""What press-key may ever send: the key-chord parser shared by the gate and the backend."""
import pytest

from browden.common.key_chord import CONTROL_KEYS, KeyRefused, canonical_key, parse_key


@pytest.mark.parametrize("key", sorted(CONTROL_KEYS) + ["Backspace", "Delete"])
def test_single_control_and_editing_keys_are_sendable(key):
    chord = parse_key(key)
    assert chord.modifiers == () and chord.base == key and chord.canonical == key


@pytest.mark.parametrize("key, canonical", [
    ("Shift+ArrowRight", "Shift+ArrowRight"),
    ("Shift+End", "Shift+End"),
    ("Control+Shift+ArrowLeft", "Control+Shift+ArrowLeft"),
    ("Shift+Control+ArrowLeft", "Control+Shift+ArrowLeft"),   # modifier order is canonicalized
    ("Control+h", "Control+h"),
    ("Alt+Control+m", "Control+Alt+m"),
    ("Meta+Shift+z", "Shift+Meta+z"),
    ("Control+Backspace", "Control+Backspace"),
    ("Control+1", "Control+1"),
])
def test_chords_parse_to_their_canonical_form(key, canonical):
    assert parse_key(key).canonical == canonical
    assert canonical_key(key) == canonical


@pytest.mark.parametrize("key", ["a", "A", "1", " ", "é", "+", "Shift+a", "Alt+e", "Shift+Alt+e"])
def test_anything_that_would_type_a_character_is_refused(key):
    # Typing text is insert_text's job, gated by field label. Shift+a is "A";
    # Alt+e types an accent on macOS. A character is a shortcut only under
    # Control or Meta.
    with pytest.raises(KeyRefused):
        parse_key(key)
    assert canonical_key(key) is None


@pytest.mark.parametrize("key", ["Control+v", "Meta+v", "Control+Shift+v", "Control+Alt+v"])
def test_paste_is_never_sendable(key):
    # It would put this machine's clipboard into the page.
    with pytest.raises(KeyRefused, match="paste"):
        parse_key(key)


@pytest.mark.parametrize("key", [
    "", "Control+", "+End", "Shift++End", "Control+Control+h", "Ctrl+h", "control+h",
    "Control+H",        # uppercase base is ambiguous with Shift+h
    "Shift", "Control+Shift",   # no base key
    "Insert", "F5", "Control+F4", "Control+/", "Control+hh",
])
def test_malformed_or_unknown_keys_are_refused(key):
    with pytest.raises(KeyRefused):
        parse_key(key)


def test_a_non_string_is_refused():
    with pytest.raises(KeyRefused):
        parse_key(None)  # type: ignore[arg-type]
