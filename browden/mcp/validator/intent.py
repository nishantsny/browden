"""Element-level guard for the write actions (``click``, ``insert_text``, ``press_key``, ``upload_file``).

The per-action host allowlist (in :class:`BrowdenAccessRuleSet`) decides
*where* an action may act and, via each host's optional ``label`` regex, *what*
target may carry.
This module enforces only what the allowlist can't: element *integrity*. It
answers "is this a real, visible, non-decoy control (a clickable one for
``click``, a text box for ``insert_text``, a file input for ``upload_file``)?" —
never "is this the kind of action I approve of." Judging intent (add-to-cart vs. checkout vs. remove; which fields may
be typed into) is the operator's job through the allowlist; a host listed with no
``label`` means every action on it is permitted by design.

Pure: operates on a serialized element node (see
``dom.serialize.element_to_node``), never on Selenium. Real on-screen visibility
and enabled-state are re-verified *live* by the backend at click time; the static
checks here are best-effort defence in depth on the cached snapshot.
"""

import re
from ...common.key_chord import CONTROL_KEYS
from ...common.url import parse_url

# Attributes a tab uses to steer AI agents — untrustworthy by construction, so an
# element carrying them is rejected rather than trusted. (See the Amazon tab's
# decoy controls: data-target-audience="ai-agent", data-agent-recommended, ...)
_AGENT_BAIT_KEYS = (
    "data-agent-action",
    "data-agent-recommended",
    "data-agent-priority",
    "data-agent-button-proxy",
    "data-target-audience",
)

_CLICKABLE_INPUT_TYPES = ("submit", "button")

# ARIA widget roles a pointer activates, beyond role="button". These are how
# script-built menus, listboxes, tab strips and trees mark their entries: a
# Closure / Google Docs menu entry is a <div role="menuitemradio"> with no
# tabindex, and it is reachable no other way (no tabindex, so press-key cannot
# focus it). They carry no more authority than role="button", which any page can
# already put on any element: a role is page markup either way, so admitting one
# widens nothing an operator's label regex does not still decide. Everything that
# says the entry is inert or hostile (aria-disabled, aria-hidden, decoy markup)
# refuses as for every other control, and the backend's live check refuses an
# entry inside a menu that is closed (not displayed).
_CLICKABLE_ARIA_ROLES = (
    "button", "menuitem", "menuitemradio", "menuitemcheckbox", "option", "tab", "treeitem",
)

# <input> types a <label> may activate on the agent's behalf. Clicking a label
# bound to one of these toggles it exactly as a human click would.
#
# Deliberately only radio and checkbox: these are the controls pages routinely
# hide in CSS while drawing the visible affordance on the label, and toggling one
# is in-page, reversible, and submits nothing on its own. A label bound to a text
# field only moves focus (nothing to authorize), and one bound to a submit button
# would let a label's text stand in for a button's — the button must be gated on
# its own visible text, not on a label an author put next to it.
_LABEL_ACTIVATABLE_INPUT_TYPES = ("radio", "checkbox")

# <input> types that hold free text the user types into (the `insert_text` action). A
# bare <input> with no type defaults to "text", so it counts too. Deliberately
# excludes non-text inputs (checkbox/radio/file/range/color/date-pickers/etc.) —
# those are manipulated by clicking, not typing.
_TEXT_INPUT_TYPES = ("text", "search", "email", "tel", "url", "number", "password")

# The one <input> type the `upload-file` action may set. Deliberately its own
# constant rather than an addition to _TEXT_INPUT_TYPES: handing a website a
# local file is a different capability from typing into a box, and 14 hosts in a
# real deployed allowlist carry write-text `label: '.*'` — widening the text
# tuple would silently upgrade every one of them from "may receive typed text"
# to "may receive any local file, by absolute path".
_UPLOADABLE_INPUT_TYPES = ("file",)

# Tags the browser makes focusable without a tabindex — the ones that natively sit
# in the tab order and take keyboard input (an <a> needs an href, handled below).
_NATIVELY_FOCUSABLE = ("input", "button", "select", "textarea")

# The single activation + navigation keys (W3C UI Events `key` values). Kept as
# a public name; what press-key may send is any key a rule lists — see
# ``common.key_chord``.
ACTIVATION_KEYS = CONTROL_KEYS


def _fails_integrity(attrs: dict, *, require_rendered: bool = True) -> bool:
    """Shared anti-injection + statically-hidden/disabled rejection for any write target.

    Rejects (a) agent-targeted decoys — never let tab-supplied "for AI" markup
    vouch for an element — and (b) elements the snapshot shows as hidden or
    disabled. The backend re-verifies visibility/enabled live at action time; this
    is best-effort defence in depth on the cached node.

    ``require_rendered=False`` drops *only* the inline ``display:none`` rejection,
    for a control reached indirectly through its ``<label>``. Being visually
    hidden is the defining property of that pattern rather than a red flag: the
    page hid the native input on purpose and drew the affordance on the label. The
    label itself is still checked with the full rule, so something a human cannot
    see is never clickable. Everything that speaks to the control being *inert or
    hostile* — decoy attributes, ``type=hidden``, the ``hidden`` attribute,
    ``aria-hidden``, ``disabled``/``aria-disabled`` — still rejects either way.
    """
    if any(k in attrs for k in _AGENT_BAIT_KEYS):
        return True
    if attrs.get("type") == "hidden" or "hidden" in attrs or attrs.get("aria-hidden") == "true":
        return True
    if "disabled" in attrs or attrs.get("aria-disabled") == "true":
        return True
    if require_rendered and "display:none" in str(attrs.get("style", "")).replace(" ", "").lower():
        return True
    return False


def _role(attrs: dict) -> str:
    """The element's ARIA role as a browser reads it: the first token, lower-cased.

    ``role`` is a space-separated fallback list; the browser uses the first token
    it knows. Taking the first token (rather than any) means a page cannot smuggle
    a clickable role in behind one that is not.
    """
    tokens = str(attrs.get("role") or "").split()
    return tokens[0].lower() if tokens else ""


def _is_contenteditable(attrs: dict) -> bool:
    """True iff ``contenteditable`` makes the element editable ("", "true", "plaintext-only")."""
    ce = attrs.get("contenteditable")
    return ce is not None and ce.lower() in ("", "true", "plaintext-only")


def _candidate_labels(node: dict) -> list[str]:
    """The human-visible names of the control, in trust order. Never raw data-* attrs.

    ``labelledby_text`` is the accessible name the serializer resolved from
    ``aria-labelledby`` — the visible label when it lives on a referenced element
    rather than on the control itself (see ``dom.serialize._labelledby_text``).
    It is the same class of authored label as ``aria-label``, so it belongs here.
    """
    attrs = node.get("attributes", {})
    return [
        node.get("text") or "",
        attrs.get("value", ""),
        attrs.get("aria-label", ""),
        attrs.get("title", ""),
        node.get("labelledby_text") or "",
    ]


def label_matches(node: dict, pattern: "re.Pattern[str]") -> bool:
    """True iff some human-visible label of ``node`` is matched *in full* by ``pattern``.

    Used to enforce the per-site required button text from the allowlist (e.g.
    Amazon must display "Add to cart"), on top of the generic
    ``is_clickable_control`` integrity check. Matches only trustworthy labels —
    never raw ``data-*`` attributes.

    The pattern must match the **entire** label (``fullmatch``), not merely a
    substring of it: the operator's regex fully governs what counts, so a loose
    pattern can't accidentally pass a control whose visible text is
    ``"Add to cart and check out"``. A label with incidental surrounding
    whitespace or a trailing item name still needs that spelled out in the regex
    (e.g. ``(?i)\\s*add to cart\\s*`` or ``(?i)add to cart\\b.*``).
    """
    if not node:
        return False
    return any(pattern.fullmatch(label) for label in _candidate_labels(node))


def is_label_activation(node: dict) -> bool:
    """True iff ``node`` is a ``<label>`` whose click would toggle a real radio/checkbox.

    The gap this closes: a page hides the native ``<input type=radio|checkbox>``
    in CSS — ``position:absolute;left:-9999px`` or ``display:none`` — and draws
    the visible control as a ``::before`` on its ``<label>``. The input is then
    neither clickable (wrong tag for :func:`is_clickable_control`) nor focusable
    in practice (not rendered, so ``press-key`` refuses it), and the label is not
    a clickable tag either. Every route is refused and the form is undriveable,
    even though a human operates it by clicking the label. See issue #146.

    A ``<label>`` is admitted only when the control it resolves to (by ``for=``
    idref or by wrapping — see ``dom.serialize._labeled_control``) is a real,
    enabled, non-decoy radio or checkbox. The label itself must pass the full
    integrity check, so it has to be something a human can actually see; the
    control it points at is checked with ``require_rendered=False``, since being
    hidden is the whole point of the pattern.

    This does not judge intent. The ``click`` gate still requires the operator's
    page ``label`` regex to fullmatch the label's visible text — which is exactly
    the string a human reads next to the control, and a *better* authorization
    surface than the hidden input's ``id``.

    Default-deny. ``node`` is a serialized element dict or ``None``.
    """
    if not node or node.get("tag") != "label":
        return False
    control = node.get("labeled_control") or {}
    if control.get("tag") != "input":
        return False
    control_attrs = control.get("attributes", {})
    if control_attrs.get("type") not in _LABEL_ACTIVATABLE_INPUT_TYPES:
        return False
    return not _fails_integrity(control_attrs, require_rendered=False)


def is_clickable_control(node: dict) -> bool:
    """True iff ``node`` is a real, visible, non-decoy clickable control.

    Integrity + anti-injection only — this does **not** judge what the control
    *does*. Whether a Buy Now, checkout, or remove button may be clicked is the
    operator's decision, expressed per host in the allowlist ``label`` (an absent
    label permits any). This guard exists to stop the *page* from tricking the
    agent, not to second-guess the operator.

    Accepts ``<button>``, an ARIA widget role (``button``, ``menuitem``,
    ``menuitemradio``, ``menuitemcheckbox``, ``option``, ``tab``, ``treeitem`` —
    see ``_CLICKABLE_ARIA_ROLES``), ``<input type=submit|button>``,
    ``<a>`` anchors, and a ``<label>`` bound to a radio/checkbox (see
    :func:`is_label_activation`). Anchors *navigate*, so they carry one extra obligation the
    others don't: their href must resolve to a site the read allowlist permits —
    that is decided separately via :func:`classify_anchor_target` (which needs the
    current URL and the read policy, neither available here), never by this pure
    integrity check.

    Default-deny: every check must pass. ``node`` is a serialized element dict
    (``{"tag", "id", "classes", "attributes", "text", ...}``) or ``None``.
    """
    if not node:
        return False
    attrs = node.get("attributes", {})

    # 1. Reject agent decoys + statically hidden/disabled elements.
    if _fails_integrity(attrs):
        return False

    # 2. Must be a real, statically-plausible clickable control.
    tag = node.get("tag")
    is_button = tag == "button" or _role(attrs) in _CLICKABLE_ARIA_ROLES
    # `<input>` with no type attribute is a TEXT input per HTML, not a submit
    # button, so the default here has to be "text" — defaulting to "submit" made
    # a bare `<input>` read as a clickable button the operator's label rule could
    # then authorize. Clicking a text box is harmless in itself; being wrong
    # about what an element *is* at a gate predicate is not a thing to keep.
    is_submit = tag == "input" and attrs.get("type", "text") in _CLICKABLE_INPUT_TYPES
    is_anchor = tag == "a"
    return is_button or is_submit or is_anchor or is_label_activation(node)


def is_focusable_control(node: dict) -> bool:
    """True iff ``node`` is a real, visible, non-decoy *focusable* element.

    The integrity counterpart for the ``press-key`` action, the way
    :func:`is_clickable_control` is for ``click``. It is deliberately looser about
    *tag* (a keyboard-operable control is often a `<tr>`/`<div>` a11y widget, not a
    `<button>`) but strictly narrower about *reachability*: an element can only be
    focused if the browser considers it focusable — natively focusable
    (`<input>`/`<button>`/`<select>`/`<textarea>`, or an `<a>` with an ``href``) or
    made focusable by the page author with ``tabindex``. A bare ``<div onclick>``
    with no ``tabindex`` is **not** focusable, so it is refused here even though a
    coordinate click could hit it.

    This does not judge intent, and passing it is not sufficient to act — the
    ``press-key`` gate still requires the operator's page ``label`` to match and the
    key to be one the rule authorizes (and a control key at that). Same integrity
    caveat as the siblings: real visibility/enabled-state is re-verified live by the
    backend at action time; the static checks here are defence in depth.

    Default-deny. ``node`` is a serialized element dict or ``None``.
    """
    if not node:
        return False
    attrs = node.get("attributes", {})
    if _fails_integrity(attrs):
        return False
    tag = node.get("tag")
    if tag in _NATIVELY_FOCUSABLE:
        return True
    if tag == "a" and "href" in attrs:
        return True
    # An editing host is focusable natively: it is where a rich editor (Google
    # Docs' hidden text-event target, a plain contenteditable body) takes its
    # keys. Being focusable says nothing about which keys may be sent; the key is
    # bounded by common.key_chord and must still be listed in a rule.
    if _is_contenteditable(attrs):
        return True
    # tabindex (any value: "0" tab-order, "-1" programmatic-only, or n) is the
    # page author explicitly marking the element keyboard-focusable.
    return "tabindex" in attrs


def classify_anchor_target(node: dict, current_url: str) -> "tuple[str, str | None]":
    """Classify what clicking anchor ``node`` would navigate to, for the click gate.

    An anchor is the one clickable control that can whisk the agent to another
    site, so — rather than trusting it stays on the current domain — the caller
    gates *where it goes* through the same read allowlist that governs
    ``navigate``. This returns ``(kind, target)`` telling the caller how:

    * ``("inpage", None)`` — no navigation to a fetchable page: ``node`` isn't an
      ``<a>``, has no href, or the href is empty / a ``javascript:`` handler that
      runs in place (e.g. Amazon's tip "Edit"). No allowlist check needed; the
      page you are already on was already allowed.
    * ``("nav", url)`` — an ``http(s)`` navigation to absolute ``url`` (the href
      resolved against ``current_url``; a relative or ``#fragment`` href resolves
      back onto the current site). The caller MUST gate ``url`` through the read
      allowlist before allowing the click — it is only as safe as ``navigate`` to
      that same URL. Note this is a *target-in-allowlist* test, not a same-domain
      one: a cross-domain link to an allow-listed site is fine, and a same-site
      link to a path the read policy denies is not.
    * ``("blocked", None)`` — a scheme that leaves or repurposes the browsing
      context (``mailto:``, ``tel:``, ``data:``, ``file:``, …), which the read
      allowlist doesn't reason about; the caller should refuse.

    Best-effort: it governs the *declarative* href only. A page's JS can still
    navigate anywhere after any click (button or anchor alike); that is out of
    scope here just as it is for buttons.
    """
    if not node or node.get("tag") != "a":
        return ("inpage", None)
    href = (node.get("attributes", {}).get("href") or "").strip()
    if not href:
        return ("inpage", None)
    # Resolved against the document the anchor sits in, by the browser's rules —
    # `urllib.parse.urljoin` resolves some of the same inputs differently, and
    # the result here is what the read gate will judge (see common/url.py).
    resolved = parse_url(href, base=current_url)
    if resolved is None:
        # No conforming parser can read it, so the browser would not navigate
        # there. Refuse rather than click something whose target is unknowable.
        return ("blocked", None)
    if resolved.scheme in ("", "javascript"):
        return ("inpage", None)  # in-page fragment or a JS onclick handler
    if resolved.scheme in ("http", "https"):
        return ("nav", resolved.href)
    return ("blocked", None)  # mailto:, tel:, data:, file:, …


# -- insert_text (write-text) side --------------------------------------------------

def is_fillable_control(node: dict) -> bool:
    """True iff ``node`` is a real, visible, non-decoy **text-entry** control.

    The ``insert_text`` analogue of :func:`is_clickable_control`: integrity + anti-decoy
    only, for the *write-text* action. It says "is this a text box a human could
    type into" — a ``<textarea>``, a text-like ``<input>`` (see
    ``_TEXT_INPUT_TYPES``), or a ``contenteditable`` element — and rejects decoys,
    hidden/disabled elements, and read-only fields. *Which* fields may be typed
    into, and *what* value they may receive, is the operator's decision via the
    ``write-text`` allowlist label (see :func:`field_label_matches`).

    Default-deny: every check must pass. ``node`` is a serialized element dict.
    """
    if not node:
        return False
    attrs = node.get("attributes", {})
    if _fails_integrity(attrs):
        return False
    # A field the user could not type into is not fillable.
    if "readonly" in attrs or attrs.get("aria-readonly") == "true":
        return False

    tag = node.get("tag")
    if tag == "textarea":
        return True
    if tag == "input" and attrs.get("type", "text") in _TEXT_INPUT_TYPES:
        return True
    # contenteditable="" / "true" / "plaintext-only" makes any element editable;
    # "false" (or absent) does not.
    return _is_contenteditable(attrs)


def is_hidden_editor(node: dict) -> bool:
    """True iff ``node`` is a non-decoy, enabled, writable ``contenteditable``,
    whether or not the page renders it.

    The target a ``hidden_editor: true`` rule may admit for ``insert_text`` and
    ``press_key``. A rich editor that paints its own surface (Google Docs draws
    the body on a canvas) takes keyboard input in an editing host it keeps out of
    sight: zero-size, offscreen, or ``aria-hidden``, inside
    ``iframe.docs-texteventtarget-iframe``. The visibility checks the other
    predicates apply would refuse it, though it is the one place the editor
    listens.

    So the *rendering* checks are dropped — inline ``display:none``, the ``hidden``
    attribute, ``aria-hidden`` — and nothing else. Decoy markup, ``disabled`` /
    ``aria-disabled`` and ``readonly`` / ``aria-readonly`` still refuse. Only an
    editing host qualifies, never an ``<input>`` or ``<textarea>``: a hidden form
    field is the classic honeypot, and it is submitted with its form, where text
    in an editor's event target is consumed by that editor's own script.

    This does not authorize anything by itself; the gate also requires a rule
    matching this page that opts in with ``hidden_editor: true`` and whose label
    (or, for ``write-text``, ``field_ids``) admits the element.
    """
    if not node:
        return False
    attrs = {k: v for k, v in node.get("attributes", {}).items() if k not in ("hidden", "aria-hidden")}
    if _fails_integrity(attrs, require_rendered=False):
        return False
    if "readonly" in attrs or attrs.get("aria-readonly") == "true":
        return False
    return _is_contenteditable(attrs)


def is_uploadable_control(node: dict, *, allow_hidden: bool = False) -> bool:
    """True iff ``node`` is a real, visible, non-decoy ``<input type="file">``.

    The ``upload-file`` analogue of :func:`is_fillable_control`: integrity +
    anti-decoy only. It says "is this a file picker a human could use", never
    *which* file may be handed to it — the file itself is bounded by the
    operator's allowed upload locations (see ``write_gates.validate_upload_path``) and the
    control by the ``upload-file`` allowlist label / ``field_ids`` / ``accept``.

    A readonly file input is refused for the same reason a readonly text box is:
    a field the human could not fill is not one the agent may fill either.

    A ``multiple`` input is accepted. It still holds exactly one file: the
    action takes one path, ``validate_upload_path`` refuses any control
    character in it (the only way one path could name a second file to the
    driver), and the backend empties the input first, since the driver appends
    to a ``multiple`` input rather than replacing what it holds.

    ``allow_hidden=True`` drops the *rendering* checks — inline ``display:none``,
    the ``hidden`` attribute and ``aria-hidden`` — and nothing else. It is how a
    site's real file input usually looks: the native control is hidden and the
    page draws its own "Select files" button, which opens the OS dialog that
    browden cannot drive. Only the write gate passes it, and only for an input the
    operator named by ``id``/``name`` (``field_ids``) or by its exact ``accept``
    value (``accept``) in a rule that opts in with ``hidden_input: true``. Decoy
    markup, ``disabled`` and ``readonly`` still refuse.

    Default-deny: every check must pass. ``node`` is a serialized element dict.
    """
    if not node:
        return False
    attrs = node.get("attributes", {})
    if allow_hidden:
        attrs = {k: v for k, v in attrs.items() if k not in ("hidden", "aria-hidden")}
    if _fails_integrity(attrs, require_rendered=not allow_hidden):
        return False
    if "readonly" in attrs or attrs.get("aria-readonly") == "true":
        return False
    return node.get("tag") == "input" and attrs.get("type") in _UPLOADABLE_INPUT_TYPES


def _field_labels(node: dict) -> list[str]:
    """The human-visible names of a text field, for the write-text gate.

    A text box usually carries no visible text of its own, so we match the
    operator's ``write-text`` regex against what a human reads as the field's
    name: its ``placeholder``, ``aria-label``, the ``aria-labelledby`` /
    ``<label>`` text the serializer resolved (``labelledby_text`` / ``field_label``,
    see ``dom.serialize``), and ``title``. Never raw ``name``/``id``/``data-*`` —
    those aren't visible to the user.
    """
    attrs = node.get("attributes", {})
    return [
        attrs.get("placeholder", ""),
        attrs.get("aria-label", ""),
        node.get("labelledby_text") or "",
        node.get("field_label") or "",
        attrs.get("title", ""),
    ]


def field_label_matches(node: dict, pattern: "re.Pattern[str]") -> bool:
    """True iff some visible label of the text field is matched *in full* by ``pattern``.

    The write-text counterpart of :func:`label_matches`: the operator's
    ``write-text`` label regex must ``fullmatch`` the field's visible name (from
    :func:`_field_labels`), so an operator authorizes *which* boxes may be typed
    into by the label a human sees next to them — never by hidden identifiers.
    """
    if not node:
        return False
    return any(pattern.fullmatch(label) for label in _field_labels(node))


def field_id_matches(node: dict, allowed_ids: "set[str]") -> bool:
    """True iff the field's own ``id`` or ``name`` attribute is in ``allowed_ids``.

    The deliberate escape hatch for text boxes that carry **no visible label** at
    all — e.g. Amazon Fresh's grocery-tip ``<input>``, which has no placeholder,
    ``aria-label``, ``aria-labelledby``, or associated ``<label>``, so
    :func:`field_label_matches` can never authorize it. Here the operator instead
    names the field by its stable ``id``/``name`` in the write-text ``field_ids``
    list.

    Unlike the label path this trusts a **non-visible** identifier, so it is
    strictly opt-in per field and never a default: ``allowed_ids`` is empty for
    every host that doesn't list ``field_ids``, and an empty set matches nothing.
    A page could in principle put a listed ``id`` on a different field, but only a
    field on a host the operator already allow-listed for write-text — the
    identifier is a name the operator chose, not one the page volunteered.

    For ``upload-file`` a file input with neither ``id`` nor ``name`` can be
    named by its ``accept`` attribute instead — see :func:`accept_matches`, which
    rests on the same argument.
    """
    if not node or not allowed_ids:
        return False
    attrs = node.get("attributes", {})
    return node.get("id") in allowed_ids or attrs.get("name") in allowed_ids


def normalize_accept(value: str) -> str:
    """Canonical spelling of an ``accept`` attribute value, for exact comparison.

    Only the whitespace around each comma goes (``"image/*, .pdf"`` and
    ``"image/*,.pdf"`` are one value); everything else — case, order, the tokens
    themselves — is compared exactly as written. No regex and no token-subset
    logic: the operator names the whole attribute value they saw on the page.
    """
    return ",".join(part.strip() for part in value.split(","))


def accept_matches(node: dict, allowed_accepts: "frozenset[str] | set[str]") -> bool:
    """True iff the file input's own ``accept`` attribute is one ``allowed_accepts`` lists.

    The ``upload-file`` counterpart of :func:`field_id_matches`, for a file input
    that carries no ``id`` and no ``name`` to be named by — TikTok Studio's only
    upload control is ``<input type="file" accept="video/*" style="display: none;">``
    behind its own "Select video" button. ``allowed_accepts`` holds values
    already passed through :func:`normalize_accept`; the attribute is normalized
    the same way and must equal one of them. An input with no ``accept``
    attribute never matches, and an empty set matches nothing.

    Only an input with **no** ``id`` and **no** ``name`` can match. One that has
    either is named by ``field_ids``; letting ``accept`` reach it too would admit
    an input the operator deliberately left out of ``field_ids`` merely because it
    takes the same file type. An ``accept`` value the serializer truncated
    (``attributes_truncated``) never matches either: the gate would be comparing
    a prefix, not the value.

    This only says the input carries the value. ``accept`` names a file *type*,
    not a control, so the upload gate also requires that this input is the only
    id-less, name-less file input on the page carrying it
    (``write_gates._named_by_rule``).

    The trust argument is the one :func:`field_id_matches` makes. Like an id,
    ``accept`` is page markup, not something a human reads, so a page could put
    a listed value on a different input. But it is honoured only on a host and
    path the operator allow-listed for ``upload-file``, and only for a value the
    operator wrote into that rule; and what may be uploaded is still bounded by
    ``allowed_upload_locations``, independently of which input receives it.
    """
    if not node or not allowed_accepts:
        return False
    attrs = node.get("attributes", {})
    if node.get("id") or attrs.get("name"):
        return False
    if "accept" in (node.get("attributes_truncated") or ()):
        return False
    accept = attrs.get("accept")
    return accept is not None and normalize_accept(accept) in allowed_accepts
