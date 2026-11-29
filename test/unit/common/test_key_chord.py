"""The key-chord parser shared by the press-key gate and the backend.

It only checks that a key is a key. Whether it may be sent is the rules'
decision (``rule_lists_key``); nothing here refuses a well-formed key.
"""
import pytest

from browden.common.key_chord import (
    ANY_KEY,
    webdriver_special_chars,
    CONTROL_KEYS,
    NAMED_KEYS,
    KeyRefused,
    canonical_key,
    parse_key,
    rule_lists_key,
)


@pytest.mark.parametrize("key", sorted(NAMED_KEYS))
def test_named_keys_parse_alone(key):
    chord = parse_key(key)
    assert chord.modifiers == () and chord.base == key and not chord.is_character


def test_control_keys_are_a_subset_of_named_keys():
    assert CONTROL_KEYS < NAMED_KEYS
    assert {"Backspace", "Delete", "F5", "Insert"} <= NAMED_KEYS - CONTROL_KEYS


@pytest.mark.parametrize("key, canonical", [
    ("Shift+ArrowRight", "Shift+ArrowRight"),
    ("Shift+Control+ArrowLeft", "Control+Shift+ArrowLeft"),   # modifier order is canonicalized
    ("Alt+Control+m", "Control+Alt+m"),
    ("Control+Alt+z", "Control+Alt+z"),
    ("Control+Home", "Control+Home"),
    ("Control+H", "Control+Shift+h"),     # what the driver sends for H under a modifier
    ("Shift+A", "Shift+a"),
    ("Alt+Meta+Z", "Alt+Shift+Meta+z"),
    ("A", "A"),                           # a lone uppercase letter is typing: kept
    ("Control+İ", "Control+İ"),           # lowercases to two characters: kept as written
    ("Control+v", "Control+v"),           # paste parses; whether it is sent is a rule's call
    ("Shift+a", "Shift+a"),
    ("Control++", "Control++"),           # the "+" key under Control
    ("+", "+"),
    ("a", "a"),
    ("é", "é"),
    ("Control+F4", "Control+F4"),
])
def test_keys_and_chords_parse_to_their_canonical_form(key, canonical):
    assert parse_key(key).canonical == canonical
    assert canonical_key(key) == canonical


@pytest.mark.parametrize("key, character", [("a", True), ("/", True), ("Enter", False),
                                            ("F5", False), ("Control+h", True)])
def test_is_character(key, character):
    assert parse_key(key).is_character is character


@pytest.mark.parametrize("key", [
    "", "Control+", "+End", "Shift+++End", "Control+Control+h", "Ctrl+h", "control+h",
    "Shift", "Control+Shift",   # no base key
    "Control+hh", "Enterr", "F13", "Esc", "Return", "Shift + End",
    "\ue007", "Control+\ue009",           # WebDriver special-key code points
])
def test_malformed_keys_are_refused(key):
    with pytest.raises(KeyRefused):
        parse_key(key)
    assert canonical_key(key) is None


def test_a_non_string_is_refused():
    with pytest.raises(KeyRefused):
        parse_key(None)  # type: ignore[arg-type]


def test_rule_lists_key_is_exact_or_wildcard():
    listed = frozenset({"Shift+ArrowLeft", "Backspace"})
    assert rule_lists_key(listed, parse_key("Shift+ArrowLeft"))
    assert not rule_lists_key(listed, parse_key("ArrowLeft"))
    assert not rule_lists_key(listed, parse_key("Delete"))
    assert not rule_lists_key(frozenset(), parse_key("Enter"))
    anything = frozenset({ANY_KEY})
    for key in ("a", "Control+v", "F5", "Shift+Control+End"):
        assert rule_lists_key(anything, parse_key(key)), key



def test_control_h_and_control_shift_h_spellings_meet():
    assert parse_key("Control+H").canonical == parse_key("Shift+Control+h").canonical


def test_webdriver_special_chars_are_found_in_text():
    assert webdriver_special_chars("plain text, é, ✓") == []
    assert webdriver_special_chars("a\ue009v\ue007") == ["U+E009", "U+E007"]
    assert webdriver_special_chars("\ue05d\ue05e") == ["U+E05D"]   # the range ends at U+E05D
