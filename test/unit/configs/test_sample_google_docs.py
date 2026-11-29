"""configs/samples/allow_google_docs_suggestions.yaml says what it allows — keep it true.

Runs the sample's claims through the real gates: its rules reach one document
only, its menu entries and key chords pass, and what it says is never sendable
is refused.
"""
from pathlib import Path

import pytest

from browden.configs.loader import load_runtime_configuration
from browden.mcp.validator import (
    ValidationError,
    check_action_host,
    validate_click_target,
    validate_press_key_target,
)

SAMPLE = (Path(__file__).resolve().parents[3] / "configs" / "samples"
          / "allow_google_docs_suggestions.yaml")
DOC = "https://docs.google.com/document/d/DOCUMENT_ID/edit"
OTHER = "https://docs.google.com/document/d/SOME_OTHER_DOC/edit"


@pytest.fixture(scope="module")
def rules():
    return load_runtime_configuration(SAMPLE).access_rules_for("/any/profile")


def _found(node):
    return {"total_count": 1, "elements": [node]}


def _entry(text, role="menuitemradio"):
    return {"tag": "div", "id": None, "classes": ["goog-menuitem"],
            "attributes": {"role": role}, "text": text}


_EDITOR = {"tag": "div", "id": None, "classes": [],
           "attributes": {"contenteditable": "true"}, "text": ""}


@pytest.mark.parametrize("action", ["click", "write-text", "press-key"])
def test_the_rules_reach_the_named_document_only(rules, action):
    assert check_action_host(rules, action, DOC) is None
    with pytest.raises(ValidationError):
        check_action_host(rules, action, OTHER)


@pytest.mark.parametrize("text, role", [
    ("Suggesting Edits become suggestions", "menuitemradio"),
    ("Suggesting", "button"),          # the mode switcher, reading the current mode
    ("Find and replace", "menuitem"),
])
def test_the_menu_entries_pass(rules, text, role):
    validate_click_target(rules, DOC, "#x", _found(_entry(text, role)))


def test_other_menu_entries_are_refused(rules):
    with pytest.raises(ValidationError, match="does not match any click label"):
        validate_click_target(rules, DOC, "#x", _found(_entry("Move to trash", "menuitem")))


@pytest.mark.parametrize("key", ["End", "Shift+ArrowLeft", "Control+Shift+ArrowLeft", "Backspace",
                                 "Control+h", "Enter", "Escape"])
def test_the_selection_keys_pass(rules, key):
    validate_press_key_target(rules, DOC, "#tet", _found(_EDITOR), key)


@pytest.mark.parametrize("key, why", [
    ("a", "would type a character"),
    ("Control+v", "paste"),
    ("Delete", "no press-key rule authorizes"),
])
def test_what_the_sample_does_not_grant_is_refused(rules, key, why):
    with pytest.raises(ValidationError, match=why):
        validate_press_key_target(rules, DOC, "#tet", _found(_EDITOR), key)
