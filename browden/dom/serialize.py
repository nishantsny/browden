"""Serialize a BeautifulSoup element into a plain JSON-able dict (a "node").

Pure: no Selenium, no I/O. The caps below keep tool responses small. A single
Amazon order card is ~355 chars of text but ~167 KB of HTML, and a few
attributes (an ad iframe's ``name``) hold 15 KB of JSON — so raw HTML and raw
attribute values are never echoed by default; we truncate, report the true
length, and let the caller opt in to more (``include_html`` / ``max_html_bytes``).
"""
from ._helpers import tag_class_list

ATTR_CAP = 256          # max chars per attribute value
TEXT_CAP = 2000         # max chars of collapsed text
DEFAULT_MAX_HTML_BYTES = 4096


def _attr_value(value) -> str:
    """bs4 returns multi-valued attrs (class, rel, ...) as lists; flatten to a string."""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value)
    return str(value)


def _labelledby_text(tag) -> str:
    """The control's accessible name contributed by ``aria-labelledby``, or "".

    A control's human-readable name can live on a *different* element, referenced
    by id: the common "a-button" pattern (Amazon, etc.) puts the visible glyphs
    in a ``<span aria-hidden="true" id="x">Continue</span>`` and makes the actual
    click target — a transparent ``<input type="submit">`` with no text, ``value``
    or ``aria-label`` — borrow it via ``aria-labelledby="x"``. The accessible-name
    algorithm resolves those idrefs (document-global, getElementById semantics)
    and concatenates their text *even when the target is ``aria-hidden``* — that
    hidden-so-it-isn't-announced-twice span is exactly the visible label.

    We surface that resolved text so the click guard can match a control by the
    name a human actually reads, instead of missing it because the name sits one
    element away. It is authored metadata of the same kind the guard already
    trusts via ``aria-label``, so resolving it adds no new trust surface.
    """
    ref = tag.get("aria-labelledby")
    if not ref:
        return ""
    ids = ref if isinstance(ref, (list, tuple)) else ref.split()
    # idrefs are document-global, so resolve from the parsed document root rather
    # than this element's own subtree.
    root = tag
    for parent in tag.parents:
        root = parent
    parts = []
    for rid in ids:
        target = root.find(id=str(rid))
        if target is not None:
            parts.append(" ".join(target.get_text(separator=" ", strip=True).split()))
    return " ".join(p for p in parts if p)


# The HTML spec's *labelable element* set — what a <label> is allowed to label.
# `input[type=hidden]` is deliberately absent, and that absence carries weight:
# a hidden input is the one labelable-looking thing a page can place first inside
# a <label> to change which control the label really names.
_LABELABLE_TAGS = ("button", "input", "meter", "output", "progress", "select", "textarea")


def _attr_str(value) -> str:
    """One attribute value as a string (bs4 hands back a list for some attrs)."""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value)
    return "" if value is None else str(value)


def _is_labelable(tag) -> bool:
    """Whether the browser would let a ``<label>`` label this element."""
    name = getattr(tag, "name", None)
    if name not in _LABELABLE_TAGS:
        return False
    if name == "input":
        return (_attr_str(tag.get("type")) or "text").strip().lower() != "hidden"
    return True


def _document_root(tag):
    root = tag
    for parent in tag.parents:
        root = parent
    return root


def _first_labelable_descendant(label):
    """The control a wrapping ``<label>`` labels: its FIRST labelable descendant.

    The whole rule, and the reason this function exists: a ``<label>`` labels one
    control, not every field inside it. A page that drops a second field into the
    same label gives that field no label at all.
    """
    for descendant in label.descendants:
        if _is_labelable(descendant):
            return descendant
    return None


def _labeled_control_of(label):
    """The control ``label`` labels, by the browser's rules, or ``None``.

    ``for=`` wins outright when it is present: it names *the first element in the
    document* with that id, and the label labels nothing at all when that element
    is not labelable. The page does not get a second chance at an implicit
    association — otherwise ``<label for="ghost">`` around a checkbox would read
    as labelling the checkbox, which no browser does.
    """
    fid = _attr_str(label.get("for"))
    if fid:
        target = _document_root(label).find(attrs={"id": fid})
        return target if target is not None and _is_labelable(target) else None
    return _first_labelable_descendant(label)


def _label_text(label) -> str:
    return " ".join(label.get_text(separator=" ", strip=True).split())


def _field_label(tag) -> str:
    """The text of the ``<label>`` associated with a form field, or "".

    A text box's human-readable name often lives on a ``<label>`` rather than on
    the field itself: either ``<label for="<field-id>">`` (document-global, like an
    idref) or a ``<label>`` ancestor that wraps the field. We resolve it so the
    ``write-text`` guard (``mcp.validator.intent.field_label_matches``) can match a
    field by the label a human reads next to it. Only computed for form fields.

    **This is an authorization input, so it answers the browser's question, not a
    looser one.** ``field_label`` is what a ``write-text`` rule's ``label`` regex
    is matched against, so a field that reads as carrying a label it does not
    actually carry is a field the operator never authorized. Both associations are
    therefore checked in the direction that matters — *does this label label THIS
    field* — rather than "is there a label somewhere that mentions this field's
    id", which a page can arrange for two fields at once:

    * ``for=`` names the **first** element in the document with that id. On a page
      with a duplicate id, every later field answered to the same label while the
      browser labelled only the first.
    * A wrapping label labels its **first labelable descendant**. A second field
      inside the same ``<label>`` has no label; before this it inherited the
      first one's, so ``label: '^Search$'`` authorized typing into whatever else
      the page had tucked inside that label.

    No label resolves to "", which denies a label-keyed rule — the safe direction.
    """
    if getattr(tag, "name", None) not in ("input", "textarea", "select"):
        return ""
    if not _is_labelable(tag):
        return ""
    root = _document_root(tag)
    fid = _attr_str(tag.get("id"))
    # Explicit association, but only if this field is the element that id names.
    if fid and root.find(attrs={"id": fid}) is tag:
        lab = root.find("label", attrs={"for": fid})
        if lab is not None:
            return _label_text(lab)
    # Implicit association — the field sits inside the label. The nearest <label>
    # ancestor is the only candidate; if it labels something else, this field has
    # no label rather than the enclosing text.
    for parent in tag.parents:
        if getattr(parent, "name", None) == "label":
            if not _attr_str(parent.get("for")) and _first_labelable_descendant(parent) is tag:
                return _label_text(parent)
            return ""
    return ""


# The attributes of a labelled control that the click guard actually judges.
# A fixed, small set: this is gate input, not a DOM dump.
_LABELED_CONTROL_ATTRS = (
    "type", "disabled", "aria-disabled", "hidden", "aria-hidden", "style",
    "data-agent-action", "data-agent-recommended", "data-agent-priority",
    "data-agent-button-proxy", "data-target-audience",
)


def _labeled_control(tag) -> dict:
    """The form control a ``<label>`` would activate, as a minimal node, or ``{}``.

    Clicking a ``<label>`` activates the control bound to it. That is how a human
    ticks a radio or checkbox on the very common pattern where the page hides the
    native input in CSS (``position:absolute;left:-9999px`` or ``display:none``)
    and draws the visible control as a ``::before`` on the label — the input is
    then unclickable and unfocusable, and the label is the only real affordance.

    The click guard must know *what* such a label would activate before allowing
    the click, so we resolve it here with :func:`_labeled_control_of` — the same
    association rules :func:`_field_label` uses, read in the same direction. In
    particular ``for=`` is final when present: a label whose ``for`` names
    nothing, or names something unlabelable, activates nothing, and does not fall
    back to a control it happens to wrap.

    Extraction only — whether the resolved control may be activated is policy, and
    lives in ``mcp.validator.intent.is_label_activation``, which admits only a
    real radio or checkbox. A label resolving to some other labelable control is
    reported faithfully here and refused there.
    """
    if getattr(tag, "name", None) != "label":
        return {}
    target = _labeled_control_of(tag)
    if target is None:
        return {}
    return {
        "tag": target.name,
        "attributes": {k: _attr_value(v)[:ATTR_CAP] for k, v in target.attrs.items()
                       if k in _LABELED_CONTROL_ATTRS},
    }


def element_to_node(tag, *, include_html: bool = False,
                    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES) -> dict:
    """Return the JSON node for one bs4 ``Tag``. See module docstring for the caps."""
    el_id = tag.get("id")
    if isinstance(el_id, (list, tuple)):
        el_id = " ".join(str(v) for v in el_id)
    if not el_id:
        el_id = None

    attributes: dict[str, str] = {}
    attributes_truncated: list[str] = []
    for key, value in tag.attrs.items():
        if key in ("id", "class"):
            continue  # surfaced as dedicated fields
        s = _attr_value(value)
        if len(s) > ATTR_CAP:
            s = s[:ATTR_CAP]
            attributes_truncated.append(key)
        attributes[key] = s

    full_text = " ".join(tag.get_text(separator=" ", strip=True).split())
    text_length = len(full_text)
    text = full_text[:TEXT_CAP]
    text_truncated = text_length > TEXT_CAP

    html_str = str(tag)

    node = {
        "tag": tag.name,
        "id": el_id,
        "classes": tag_class_list(tag),
        "attributes": attributes,
        "text": text,
        "text_length": text_length,
        "text_truncated": text_truncated,
        "html_length": len(html_str),
        "child_count": len(tag.find_all(recursive=False)),
    }
    if attributes_truncated:
        node["attributes_truncated"] = attributes_truncated
    labelledby_text = _labelledby_text(tag)
    if labelledby_text:
        node["labelledby_text"] = labelledby_text[:TEXT_CAP]
    field_label = _field_label(tag)
    if field_label:
        node["field_label"] = field_label[:TEXT_CAP]
    labeled_control = _labeled_control(tag)
    if labeled_control:
        node["labeled_control"] = labeled_control
    if include_html:
        encoded = html_str.encode("utf-8")
        if len(encoded) > max_html_bytes:
            node["html"] = encoded[:max_html_bytes].decode("utf-8", "ignore")
            node["html_truncated"] = True
        else:
            node["html"] = html_str
            node["html_truncated"] = False
    return node
