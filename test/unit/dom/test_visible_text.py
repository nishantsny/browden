"""An element's text reads the way a human sees it (issue #217).

The cases that matter are the word boundaries: an inline element in the middle
of a word must not split it, and a block boundary must still separate. The
serializer's ``text`` and the ``<label>``/``aria-labelledby`` helpers all go
through ``visible_text``, and ``text`` is what ``click``'s ``label`` regex is
matched against — so each case is asserted through the serializer too, not only
through the helper, and the label gate itself is exercised at the bottom.
"""
import re

from browden.dependencies.bs4 import BeautifulSoup
from browden.dom.serialize import element_to_node
from browden.dom.visible_text import visible_text
from browden.mcp.validator.intent import label_matches


def _tag(html):
    return BeautifulSoup(html, "html.parser").find()


# The real Google Docs mode-switcher entry, as observed live on 2026-11-30: the
# mnemonic letter is underlined by a span of its own inside the word.
GDOCS_SUGGESTING = (
    '<div role="menuitemradio" class="goog-menuitem apps-menuitem">'
    '<span aria-label="Suggesting Edits become suggestions s">'
    '<div class="docs-toolbar-mode-switcher-menu-label">'
    '<span><span class="goog-menuitem-mnemonic-hint">S</span>uggesting</span>'
    '</div>'
    '<div class="docs-toolbar-mode-switcher-menu-description">Edits become suggestions</div>'
    '</span></div>'
)


def test_a_mnemonic_span_inside_a_word_does_not_split_it():
    node = element_to_node(_tag(GDOCS_SUGGESTING))
    assert node["text"] == "Suggesting Edits become suggestions"


def test_inline_elements_mid_word_join_with_nothing():
    assert visible_text(_tag("<button>Add <b>to</b> c<u>a</u>rt</button>")) == "Add to cart"
    assert visible_text(_tag("<button>Pay<span>Now</span></button>")) == "PayNow"
    assert visible_text(_tag("<span>Can</span>")) == "Can"
    # Every inline tag in the set behaves the same way; a few representative ones.
    for tag in ("a", "em", "strong", "i", "small", "sub", "sup", "mark", "code", "wbr"):
        html = f"<div>Sugg<{tag}>e</{tag}>sting</div>"
        assert visible_text(_tag(html)) == "Suggesting", tag


def test_block_boundaries_still_separate_words():
    assert visible_text(_tag("<div><div>Replace</div><div>all</div></div>")) == "Replace all"
    assert visible_text(_tag("<div><p>a</p><p>b</p></div>")) == "a b"
    assert visible_text(_tag("<div>a<br>b</div>")) == "a b"
    assert visible_text(_tag("<ul><li>one</li><li>two</li></ul>")) == "one two"
    assert visible_text(_tag("<table><tr><td>x</td><td>y</td></tr></table>")) == "x y"
    assert visible_text(_tag("<div><h1>Title</h1><div>Body</div></div>")) == "Title Body"
    # An empty block between two words still breaks them.
    assert visible_text(_tag("<div>a<div></div>b</div>")) == "a b"


def test_non_rendered_content_contributes_nothing():
    tag = _tag("<div>a<script>var x = 1</script><style>p{color:red}</style><!--c-->b</div>")
    # Inline-adjacent and all invisible: a browser renders just "ab".
    assert visible_text(tag) == "ab"


def test_whitespace_is_collapsed_and_stripped_as_before():
    assert visible_text(_tag("<div>  a\n\n  <span> b </span>  </div>")) == "a b"
    assert visible_text(_tag("<div></div>")) == ""


def test_label_gate_accepts_the_mnemonic_split_entry():
    """The sample's own regex, against the real markup, is the point of the fix."""
    node = element_to_node(_tag(GDOCS_SUGGESTING))
    pattern = re.compile(r"(?is)(edit|insert|(editing|suggesting)\b.*|find and replace|replace|comment|reply|cancel)")
    assert label_matches(node, pattern) is True


def test_label_gate_still_judges_the_whole_visible_text():
    """Joining inline runs must not let a looser regex through on a block boundary."""
    node = element_to_node(_tag("<button>Replace <span>all</span></button>"))
    assert node["text"] == "Replace all"
    assert label_matches(node, re.compile("replace")) is False
    assert label_matches(node, re.compile("(?i)replace all")) is True
