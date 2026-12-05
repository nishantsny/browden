"""The text of an element as a human reads it on screen.

``bs4``'s ``get_text(separator=" ")`` puts a space between *every* pair of text
nodes, whatever the element boundary between them. A word split by an inline
element therefore comes back split: Google Docs underlines a menu entry's
mnemonic letter in its own span::

    <span><span class="goog-menuitem-mnemonic-hint">S</span>uggesting</span>

which the screen shows as "Suggesting" but ``get_text`` reads as ``"S
uggesting"``. That text is an **authorization input** — ``click``'s ``label``
regex is matched against it — so an operator's regex written against what a
human sees ("suggesting") refused the very control they authorized.

Browsers do not work that way: ``innerText`` introduces whitespace at block
boundaries (``div``, ``p``, ``li``, ``td``, headings, ``<br>``, …) and nothing
at all across phrasing/inline content (``span``, ``b``, ``a``, ``u``, …). Having
no layout, we approximate that by tag name, which is the practical reading — the
page would have to use CSS to make an inline tag render as a block to drift from
it, and the reverse direction (a block tag styled inline) is the one that costs
a *missed* match rather than a wrong one.

**On the gate's guarantee.** The guarantee is "the regex fully matches the
visible text", and joining inline runs faithfully keeps it: the text browden
judges is closer to what a human reads than it was before. A page splitting a
word across spans — ``<span>Can</span><span>cel</span>`` — now reads "Cancel",
and that is exactly what a human reads there too, so it is the honest answer,
not a new decoy: the page could equally have written the nine characters in one
node. What the change cannot do is *invent* a word the screen does not show:
every character still comes from a real text node, in document order.

Pure: no Selenium, no I/O.
"""
from ..dependencies.bs4 import Comment, NavigableString

# HTML phrasing content that renders inline, so a boundary inside it is not a
# word boundary. Anything not listed here is treated as block-level and does
# separate words. ``wbr`` is here deliberately: it marks a break *opportunity*
# and contributes no character of its own.
INLINE_TAGS = frozenset({
    "a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "data", "dfn",
    "del", "em", "font", "i", "ins", "kbd", "mark", "nobr", "q", "rp", "rt",
    "ruby", "s", "samp", "small", "span", "strike", "strong", "sub", "sup",
    "time", "tt", "u", "var", "wbr",
})

# Elements whose contents are not rendered as text. ``bs4``'s ``get_text``
# already skips these, and so do we: dropping them is not a change.
NON_RENDERED_TAGS = frozenset({"script", "style", "template", "noscript"})


def visible_text(tag) -> str:
    """``tag``'s rendered text, whitespace-collapsed, as a human reads it.

    Words split across inline elements are joined with nothing; block boundaries
    and ``<br>`` separate. The result is collapsed to single spaces and stripped,
    exactly as the previous ``" ".join(get_text(...).split())`` did, so a caller
    sees the same shape of string — only the word boundaries are now right.
    """
    parts: list[str] = []
    _collect(tag, parts)
    return " ".join("".join(parts).split())


def _collect(node, parts: list[str]) -> None:
    for child in node.children:
        if isinstance(child, NavigableString):
            # Comments, CDATA, doctypes and the contents of script/style are all
            # NavigableString subclasses that render nothing; bs4's own get_text
            # leaves them out, and ``type(...) is NavigableString`` is the check
            # that keeps every one of them out without naming each class.
            if type(child) is NavigableString and not isinstance(child, Comment):
                parts.append(str(child))
            continue
        name = getattr(child, "name", None)
        if name is None or name in NON_RENDERED_TAGS:
            continue
        if name == "br":
            parts.append(" ")
            continue
        if name in INLINE_TAGS:
            _collect(child, parts)
        else:
            # A block boundary separates words on both sides, whether or not the
            # block itself holds any text (an empty <div> between two words
            # still breaks them).
            parts.append(" ")
            _collect(child, parts)
            parts.append(" ")
