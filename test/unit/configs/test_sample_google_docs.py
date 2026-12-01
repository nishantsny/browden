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
    validate_write_text_target,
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
                                 "Control+h", "Enter", "Escape", "Tab", "ArrowRight",
                                 "Control+Home", "Control+Alt+m", "Control+Alt+z"])
def test_the_selection_keys_pass(rules, key):
    validate_press_key_target(rules, DOC, "#tet", _found(_EDITOR), key)


@pytest.mark.parametrize("key", ["a", "Control+v", "Delete"])
def test_what_the_sample_does_not_grant_is_refused(rules, key):
    with pytest.raises(ValidationError, match="no press-key rule authorizes"):
        validate_press_key_target(rules, DOC, "#tet", _found(_EDITOR), key)


_HIDDEN_EDITOR = {"tag": "div", "id": None, "classes": [],
                  "attributes": {"contenteditable": "true", "aria-hidden": "true"}, "text": ""}


def test_the_hidden_text_event_target_is_admitted_for_typing_and_keys(rules):
    assert validate_write_text_target(rules, DOC, "#tet", _found(_HIDDEN_EDITOR)) is True
    assert validate_press_key_target(rules, DOC, "#tet", _found(_HIDDEN_EDITOR), "ArrowRight") is True


def test_the_hidden_editor_opt_in_admits_no_hidden_input(rules):
    hidden_input = {"tag": "input", "id": None, "classes": [],
                    "attributes": {"type": "text", "aria-hidden": "true"}, "text": ""}
    with pytest.raises(ValidationError):
        validate_write_text_target(rules, DOC, "#x", _found(hidden_input))


def test_the_sample_names_only_the_text_event_frame_and_only_on_its_document(rules):
    from browden.mcp.validator import hidden_frame_selectors
    assert hidden_frame_selectors(rules, DOC) == ("iframe.docs-texteventtarget-iframe",)
    assert hidden_frame_selectors(rules, OTHER) == ()


def test_the_paths_from_variant_it_describes_reaches_the_listed_documents(tmp_path):
    """The comment block's alternative: every `path:` swapped for `paths_from:`."""
    text = SAMPLE.read_text()
    path_line = "- path: ['^/document/d/DOCUMENT_ID(/.*)?$']"
    assert text.count(path_line) == 4
    (tmp_path / "allowlist.yaml").write_text(text.replace(path_line, "- paths_from: gdocs.json"))
    (tmp_path / "gdocs.json").write_text(
        '["https://docs.google.com/document/d/DOCUMENT_ID",'
        ' "https://docs.google.com/document/d/ANOTHER_ID/edit"]')
    listed = load_runtime_configuration(tmp_path / "allowlist.yaml").access_rules_for("/any/profile")
    for action in ("click", "write-text", "press-key"):
        assert check_action_host(listed, action, DOC) is None
        assert check_action_host(listed, action, "https://docs.google.com/document/d/DOCUMENT_ID/view") is None
        assert check_action_host(listed, action, "https://docs.google.com/document/d/ANOTHER_ID/edit") is None
        for refused in (OTHER, "https://docs.google.com/document/d/ANOTHER_ID/view"):
            with pytest.raises(ValidationError):
                check_action_host(listed, action, refused)
