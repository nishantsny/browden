"""The full default-deny gate sequences for the write actions (``click`` / ``insert_text`` / ``press_key`` / ``upload_file``).

Composes the three lower-level pieces — the per-action host allowlist (in the
:class:`BrowdenAccessRuleSet` each gate is handed), the URL gate
(:func:`validate_url`), and the pure element-integrity predicates
(:mod:`.intent`) — into the exact ordered checks each write tool must pass
before it is allowed to touch the page.

Every *access decision* lives in this module, next to the predicates it builds
on. Each gate function raises :class:`ValidationError` on the first failing gate
and returns ``None`` when the action is authorized.

The tool does not run these itself. It binds them into a :class:`WriteGate`
(``click_gate`` / ``write_text_gate`` / ``press_key_gate``) and hands that to the
session, which runs it inside the same driver-lock hold that performs the action
— see docs/design/gate-atomicity.md for why.
"""
import errno
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ...common.key_chord import KeyRefused, parse_key, rule_lists_key, webdriver_special_chars
from ...common.url import ParsedUrl, parse_url
from .access_rule_set import BrowdenAccessRuleSet
from .allowlist import PageRule
from .errors import ValidationError
from .read_gates import validate_url
from . import upload_staging
from .intent import (
    accept_matches,
    classify_anchor_target,
    field_id_matches,
    field_label_matches,
    is_clickable_control,
    is_fillable_control,
    is_focusable_control,
    is_hidden_editor,
    is_uploadable_control,
    label_matches,
    normalize_accept,
)


def _parsed(url: str) -> ParsedUrl:
    """``url`` as a browser reads it, or a refusal.

    Every gate here goes through this, so the host and page they judge are the
    ones the browser resolved — never ``urllib``'s different reading of the same
    string (see ``browden/common/url.py``). A URL no conforming parser can read
    is refused rather than guessed at.
    """
    parsed = parse_url(url)
    if parsed is None:
        raise ValidationError(f"not a URL the browser can load: {url} — refusing to act on it")
    return parsed


def check_action_host(access_rules: BrowdenAccessRuleSet, action: str, url: str) -> None:
    """Gate 1 for a write action: denylist veto, then the action's host allowlist.

    The denylist is consulted first — a denied host is never actionable, even
    when the human opened it — and then the ``action`` section's own host
    allowlist must admit the tab's live ``url``. Raises :class:`ValidationError`
    if either refuses; the caller runs this *before* inspecting the element, so a
    denied host is never even queried.
    """
    parsed = _parsed(url)
    host = parsed.host
    if access_rules.is_denied(host, parsed.path, parsed.query, parsed.fragment):
        raise ValidationError(f"URL on denylist: {parsed.host}{parsed.path}")
    # Page-scoped: the host must have at least one rule whose page selector
    # matches this exact URL, or the action is refused here — even on a host that
    # authorizes the action on *other* pages.
    if not access_rules.rules_for(action, host, parsed.path, parsed.query, parsed.fragment):
        raise ValidationError(
            f"no {action} rule authorizes {host}{parsed.path or '/'} — "
            f"{action} not allowed on this page")


def _single_node(found: dict, css_selector: str, refusal: str) -> dict:
    """The one matched element, or a :class:`ValidationError` if zero or many matched.

    ``found`` is a ``query_selector_all`` result fetched with ``limit=2`` so
    "more than one" is detectable without listing them all. ``refusal`` tails the
    ambiguity message (e.g. ``"refusing to click"``).
    """
    total = found["total_count"]
    if total == 0:
        raise ValidationError(f"no element matches selector {css_selector!r}")
    if total > 1:
        raise ValidationError(
            f"selector {css_selector!r} is ambiguous ({total} matches) — {refusal}")
    return found["elements"][0]


def validate_click_target(access_rules: BrowdenAccessRuleSet, url: str,
                          css_selector: str, found: dict) -> None:
    """Gates 2, 2b and 3 for ``click`` — element integrity, anchor target, label.

    ``url`` is the tab's live URL; ``found`` is the ``query_selector_all(limit=2)``
    result for ``css_selector``. Raises :class:`ValidationError` on the first
    failing gate; returns ``None`` when the click is authorized.
    """
    # Gate 2: the element must be a single, real, visible, non-decoy control.
    node = _single_node(found, css_selector, "refusing to click")
    if not is_clickable_control(node):
        raise ValidationError(
            "selected element is not a clickable control (or is a hidden/disabled/decoy element) — refusing to click")

    # Gate 2b: an <a> anchor may navigate, so gate *where it goes* through the
    # same read allowlist that governs `navigate` — a click that leaves for
    # another site is only as safe as navigating there directly. In-page and
    # javascript: hrefs stay put (no check); an http(s) target must be on the read
    # allowlist (cross-domain is fine if allow-listed); other schemes are refused.
    kind, target = classify_anchor_target(node, url)
    if kind == "blocked":
        raise ValidationError(
            "anchor uses a non-navigational scheme (mailto:/tel:/data:/…) — refusing to click")
    if kind == "nav":
        # Through validate_url, not a second hand-rolled read-policy call: the
        # href is page-supplied, so it must clear every check `navigate` applies
        # to the same URL — the browser's own parse of it, the scheme gate, and
        # the allowlist. Calling read_policy.is_allowed directly skipped the
        # first two.
        try:
            validate_url(target, access_rules.read_policy)
        except ValidationError as e:
            raise ValidationError(
                f"anchor target {target!r} is not allowed by the read policy "
                f"({e}) — refusing to click") from None

    # Gate 3: the label required for THIS page. A control is authorized when some
    # page rule matching this URL has a label the control's text fully matches
    # ('.*' opts a page into any control). rules_for already excludes non-matching
    # pages, so a label allowed elsewhere on the host does not leak onto this one.
    p = _parsed(url)
    rules = access_rules.rules_for("click", p.host, p.path, p.query, p.fragment)
    if not any(r.label is not None and label_matches(node, r.label) for r in rules):
        raise ValidationError(
            f"control text does not match any click label configured for "
            f"{p.host}{p.path or '/'} — refusing to click")


def validate_write_text_target(access_rules: BrowdenAccessRuleSet, url: str,
                               css_selector: str, found: dict) -> bool:
    """Gates 2 and 3 for ``insert_text``; True if the field was admitted as a hidden editor.

    See :func:`_admit_write_text_target`.
    """
    return _admit_write_text_target(access_rules, url, css_selector, found)


def _admit_write_text_target(access_rules: BrowdenAccessRuleSet, url: str,
                             css_selector: str, found: dict) -> bool:
    """Gates 2 and 3 for ``insert_text`` — text-control integrity, then label/id.

    ``url`` is the tab's live URL; ``found`` is the ``query_selector_all(limit=2)``
    result for ``css_selector``. Raises :class:`ValidationError` on the first
    failing gate. When the text entry is authorized, returns whether the field
    was admitted *as a hidden editor*: the action must then skip the backend's
    live visibility check (which such a field fails by design) and type at the
    editor's caret instead of clearing the field first.

    A hidden editor is admitted only by a rule matching this URL that sets
    ``hidden_editor: true`` and admits the element by its label or ``field_ids``,
    and only when the element is a writable, non-decoy ``contenteditable``
    (:func:`intent.is_hidden_editor`). Such a match reports it hidden whether or
    not its attributes show it: a zero-size or offscreen editing host looks
    visible to the snapshot but fails the live check.
    """
    node = _single_node(found, css_selector, "refusing to insert text")
    p = _parsed(url)
    rules = access_rules.rules_for("write-text", p.host, p.path, p.query, p.fragment)

    def admits(r: PageRule) -> bool:
        return (r.label is not None and field_label_matches(node, r.label)) \
            or field_id_matches(node, r.field_ids)

    if is_hidden_editor(node) and any(r.hidden_editor and admits(r) for r in rules):
        return True

    # Gate 2: the element must be a single, real, visible, non-decoy text box.
    if not is_fillable_control(node):
        raise ValidationError(
            "selected element is not a fillable text control (or is a "
            "hidden/disabled/readonly/decoy element) — refusing to insert text")

    # Gate 3: authorize the field against the page rules matching THIS URL —
    # either by its visible label (a rule's write-text label regex) OR, for a
    # label-less box the operator named explicitly, by its exact id/name in that
    # same rule's field_ids. Fail closed: no matching rule => nothing is typed, so
    # a field authorized on another page of the host does not leak onto this one.
    if not any(admits(r) for r in rules):
        raise ValidationError(
            f"field label does not match any write-text rule for "
            f"{p.host}{p.path or '/'} — refusing to insert text")
    return False


def validate_press_key_target(access_rules: BrowdenAccessRuleSet, url: str,
                              css_selector: str, found: dict, key: str) -> bool:
    """Gates 2, 2b and 3 for ``press-key``; True if the target was admitted as a hidden editor.

    See :func:`_admit_press_key_target`.
    """
    return _admit_press_key_target(access_rules, url, css_selector, found, key)


def _admit_press_key_target(access_rules: BrowdenAccessRuleSet, url: str,
                            css_selector: str, found: dict, key: str) -> bool:
    """Gates 2, 2b and 3 for ``press-key`` — focusability, a well-formed key, then label+key.

    ``url`` is the tab's live URL; ``found`` is the ``query_selector_all(limit=2)``
    result for ``css_selector``; ``key`` is the W3C ``key`` value, or a
    ``Mod+Key`` chord, the caller wants to send. Raises :class:`ValidationError`
    on the first failing gate. When the press is authorized, returns whether the
    target was admitted as a hidden editor (see :func:`_admit_write_text_target`),
    so the backend skips its live visibility check. Gate 1 (host + page section)
    is :func:`check_action_host`, run first by the :class:`WriteGate`.
    """
    node = _single_node(found, css_selector, "refusing to press a key")

    # Gate 2b: the key must at least be a key — a named key or one character,
    # optionally under modifiers (see common.key_chord). There is no built-in
    # list of refused keys: what may be sent is the rules' decision alone.
    try:
        chord = parse_key(key)
    except KeyRefused as e:
        raise ValidationError(f"{e} — refusing to press a key") from None

    p = _parsed(url)
    rules = access_rules.rules_for("press-key", p.host, p.path, p.query, p.fragment)

    def admits(r: PageRule) -> bool:
        return r.label is not None and label_matches(node, r.label) and rule_lists_key(r.keys, chord)

    if is_hidden_editor(node) and any(r.hidden_editor and admits(r) for r in rules):
        return True

    # Gate 2: the element must be a single, real, visible, non-decoy *focusable*
    # control (natively focusable, contenteditable or tabindex) — the keyboard
    # analogue of the is_clickable_control integrity check.
    if not is_focusable_control(node):
        raise ValidationError(
            "selected element is not a focusable control (or is a "
            "hidden/disabled/decoy element) — refusing to press a key")

    # Gate 3: some page rule matching THIS url must both admit the control (its
    # visible-text label matches) AND list this exact key or chord, or '*'.
    # Authority is per page and per key — a rule that allows Enter on the picker
    # doesn't thereby allow Escape, Shift+ArrowRight doesn't imply ArrowRight, and
    # one that allows a control here does not leak onto another page. Both sides
    # are compared in canonical form, so modifier order in either spelling is moot.
    if not any(admits(r) for r in rules):
        raise ValidationError(
            f"no press-key rule authorizes key {key!r} on this control for "
            f"{p.host}{p.path or '/'} — refusing to press a key")
    return False


def resolve_upload_path(file_path: str) -> Path:
    """The caller's path as one real, absolute path — expanded and fully resolved.

    The single transform between what the agent asks to upload and what is judged
    and then sent, so the file the gate admitted is the file the browser opens.
    Resolving the whole chain (``~``, ``..`` segments, every symlink) is what lets
    the containment check below be a simple one.
    """
    return Path(file_path).expanduser().resolve()


def validate_upload_path(allowed_upload_locations: "tuple[Path, ...]", file_path: str,
                         *, max_upload_bytes: int) -> Path:
    """Gate 4 for ``upload-file``; returns the **staged copy's** path.

    Not the caller's file: see :func:`_admit_upload_file`. The copy carries the
    same basename and the same bytes, and it is what the browser is handed.
    """
    return _admit_upload_file(allowed_upload_locations, file_path,
                              max_upload_bytes=max_upload_bytes)[0]


def _admit_upload_file(allowed_upload_locations: "tuple[Path, ...]", file_path: str,
                       *, max_upload_bytes: int) -> "tuple[Path, int, Path]":
    """Gate 4 for ``upload-file``: the file must be a real file in an allowed location.

    The gate with no analogue in the other write actions, and the reason this is
    an action of its own. ``click`` and ``insert_text`` act with data the agent
    already has; an upload makes browden **read the local filesystem and ship the
    bytes to a website**. With nowhere declared allowed, "upload to host X" means
    "exfiltrate ``~/.ssh/id_rsa`` to host X", and the tool is an arbitrary
    local-file read primitive wearing a form control.

    So: the path is expanded and **fully resolved**, and the result must sit under
    one of the operator's resolved ``allowed_upload_locations``. Resolving first
    is what closes the two ways out of an allowed location — ``../`` traversal in
    the path the agent passes, and a symlink *inside* one pointing anywhere on
    disk. The file must also exist, be a regular file (not a directory, FIFO or
    device) and be no larger than ``max_upload_bytes``. The gate passes the
    largest cap any upload-file rule on this page could grant (see
    :meth:`BrowdenAccessRuleSet.upload_cap`); the cap of the rule that actually
    admits the control is checked again once gate 3 knows which rule that is.

    No location configured means no upload is authorized — including under
    ``allow_all``, which grants authority over *pages* and says nothing about the
    filesystem.

    Once admitted, the file's **contents are captured**, not just its path: it is
    opened refusing a symlinked final component, checked by ``fstat`` on that very
    fd, and copied into a private browden-owned directory, and the browser is
    handed the copy (see :mod:`upload_staging`). Returns
    ``(staged copy, size as judged, the caller's resolved file)``.

    That closes what carrying only a path could not. Chrome reads the bytes when
    the page submits the form, long after this gate, and it re-resolves the name
    from scratch — so a party able to write inside an allowed location could
    previously append past ``max_upload_bytes``, or replace the file with a
    symlink pointing anywhere on disk. Checking harder here would not have helped:
    an ``fstat`` describes the inode that was there *then*, while Chrome follows
    the name *later*. Sending bytes browden has already captured is what makes
    this verdict cover what is actually transmitted.

    Both of those need write access inside an allowed location, and such a party
    could equally copy the file it wants into that location and upload it within
    policy — so this does not move the boundary the gate draws ("nothing outside
    the allowed locations"). It makes the cap and that boundary hold against a
    racing writer as well as against honest mistakes.

    The copy is also bounded independently during the read, so a file that grows
    between the ``fstat`` and the copy is refused rather than quietly shipped.
    """
    # Selenium hands the path to the driver as keystrokes and splits it on "\n",
    # so a path containing one names TWO files and a `multiple` input would take
    # both — the second never judged by anything here. Control characters have no
    # business in a path browden was asked to upload, so refuse the lot.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in file_path):
        raise ValidationError(
            "upload path contains a control character — refusing to upload "
            "(a newline in a path names a second file to the browser)")
    if not allowed_upload_locations:
        raise ValidationError(
            "no allowed_upload_locations are configured — upload-file is not "
            "authorized to read any local file (add an allowed_upload_locations "
            "list to the allowlist)")
    try:
        resolved = resolve_upload_path(file_path)
    except (OSError, ValueError, RuntimeError) as e:
        raise ValidationError(f"{file_path!r} is not a usable path: {e}") from None
    if not any(resolved == allowed or resolved.is_relative_to(allowed)
               for allowed in allowed_upload_locations):
        raise ValidationError(
            f"{str(resolved)!r} is outside every allowed upload location "
            f"({', '.join(str(r) for r in allowed_upload_locations)}) — refusing to upload")
    # Open it, then judge the fd — not the name a second time. O_NOFOLLOW refuses
    # a final component that has become a symlink since the resolve above, and
    # every check from here on describes the inode actually opened.
    try:
        fd = upload_staging.open_for_upload(resolved)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.EMLINK):
            raise ValidationError(
                f"{str(resolved)!r} is a symbolic link — refusing to upload "
                f"(it was a regular file when its location was checked)") from None
        if e.errno in (errno.ENOENT, errno.ENOTDIR):
            # The ordinary "you named a file that isn't there" case. Kept as its
            # own message rather than an errno dump, since it is what an operator
            # or agent hits by mistake far more often than any of the above.
            raise ValidationError(
                f"{str(resolved)!r} is not an existing regular file — refusing to upload"
            ) from None
        raise ValidationError(f"cannot read {str(resolved)!r}: {e}") from None
    try:
        try:
            st = os.fstat(fd)
        except OSError as e:
            raise ValidationError(f"cannot read {str(resolved)!r}: {e}") from None
        if not stat.S_ISREG(st.st_mode):
            raise ValidationError(
                f"{str(resolved)!r} is not an existing regular file — refusing to upload")
        size = st.st_size
        _check_upload_size(resolved, size, max_upload_bytes)
        try:
            staged = upload_staging.stage(fd, resolved.name, max_upload_bytes)
        except upload_staging.StagingError as e:
            raise ValidationError(str(e)) from None
    finally:
        os.close(fd)
    return staged, size, resolved


def _check_upload_size(resolved: Path, size: int, max_upload_bytes: int) -> None:
    """Refuse a file of ``size`` bytes over the effective ``max_upload_bytes`` cap."""
    if size > max_upload_bytes:
        raise ValidationError(
            f"{str(resolved)!r} is {size} bytes, over the {max_upload_bytes}-byte "
            f"upload cap — refusing to upload")


def _visibly_admitting(node: dict, rules: "list[PageRule]",
                       survey: "list[dict] | None") -> "list[PageRule]":
    """The rules that admit a visible file input: by its label, its exact id/name,
    or its exact ``accept`` value (see :func:`_named_by_rule`)."""
    return [r for r in rules
            if (r.label is not None and field_label_matches(node, r.label))
            or _named_by_rule(node, r, survey)]


def _named_by_rule(node: dict, rule, survey: "list[dict] | None") -> bool:
    """True iff ``rule`` names this file input by exact id/name or exact ``accept``.

    An id or name is the operator's name for one control. An ``accept`` value
    names a file *type*, and a page can carry several inputs of one type (a
    public-post attachment beside a direct-message one), so ``accept`` names this
    input only when it is the one id-less, name-less file input in the snapshot
    (``survey``: every ``input[type=file]`` on the page) whose normalized
    ``accept`` is that value.
    The agent writes the selector, so "the selector matched one element" alone
    would let it pick whichever same-typed input it liked. No survey (a caller
    that did not take one) fails closed.
    """
    if field_id_matches(node, rule.field_ids):
        return True
    if not accept_matches(node, rule.accept) or survey is None:
        return False
    value = normalize_accept(node["attributes"]["accept"])
    # Peers are the inputs this same value could reach: an input with an id or a
    # name is never reached by accept (see accept_matches), only by field_ids.
    peers = [n for n in survey
             if not (n.get("id") or n.get("attributes", {}).get("name"))
             and normalize_accept(n.get("attributes", {}).get("accept") or "") == value]
    return len(peers) == 1


def validate_upload_target(access_rules: BrowdenAccessRuleSet, url: str,
                           css_selector: str, found: dict) -> bool:
    """Gates 2 and 3 for ``upload-file``; True if the input was admitted as hidden.

    See :func:`_admit_upload_target`, which also reports the rules that admitted
    the control (for the per-rule size cap).
    """
    return _admit_upload_target(access_rules, url, css_selector, found)[0]


def _admit_upload_target(access_rules: BrowdenAccessRuleSet, url: str,
                         css_selector: str, found: dict) -> "tuple[bool, list[PageRule]]":
    """Gates 2 and 3 for ``upload-file`` — file-control integrity, then label/id.

    ``url`` is the tab's live URL; ``found`` is the ``query_selector_all(limit=2)``
    result for ``css_selector``. Raises :class:`ValidationError` on the first
    failing gate. When the upload is authorized, returns whether the input was
    admitted *as a hidden control* — the action must then skip the backend's live
    visibility check, which such an input would fail by design — and the rules
    that admitted it, whose ``max_bytes`` decide the size cap.

    Gate 3 mirrors ``write-text``'s label-or-id shape because this target needs
    the id half even more often: a file input routinely carries no visible label
    of any kind (Splitwise's receipt picker has a sibling ``<p>``, not a
    ``<label for>``, and no placeholder / aria-label / title), so no ``label``
    regex could ever authorize it.

    A hidden input (YouTube Studio's ``<input name="Filedata">`` is
    ``display:none`` + ``aria-hidden`` behind a "Select files" button) passes
    gate 2 only through a rule matching this URL that sets ``hidden_input: true``
    *and* names the input in that same rule — by its id/name in ``field_ids``, or,
    for an input with neither (TikTok Studio's ``<input type="file"
    accept="video/*" style="display: none;">``), by its exact ``accept`` value in
    ``accept``. That same match is its gate 3, so a label regex never admits a
    hidden control.

    ``accept`` counts wherever ``field_ids`` counts here: the hidden match above
    and gate 3's id half. Like an id it is page markup, trusted only because the
    operator wrote the value into a rule for this host and path (see
    :func:`intent.accept_matches`). It reaches only an input with no id and no
    name, and only when that input is the one such file input on the page
    carrying the value; ``found["survey"]`` (every ``input[type=file]`` in the same
    snapshot) is what that is judged against, and without it ``accept`` admits
    nothing.

    Such a match reports the input as hidden whether or not its own attributes
    show it: a page can just as well hide it with a stylesheet class, a hidden
    ancestor or zero size, which the snapshot cannot see but the backend's live
    visibility check would still refuse.
    """
    node = _single_node(found, css_selector, "refusing to upload")
    p = _parsed(url)
    rules = access_rules.rules_for("upload-file", p.host, p.path, p.query, p.fragment)

    # Gate 2: the element must be a single, real, visible, non-decoy file input —
    # or, failing visibility alone, one the operator opted in to by id/name or accept.
    survey = found.get("survey")
    hidden_rules = [r for r in rules if r.hidden_input and _named_by_rule(node, r, survey)]
    visible_ok = is_uploadable_control(node)
    if hidden_rules and is_uploadable_control(node, allow_hidden=True):
        # Admitted as hidden. A control that also passes the visible checks may
        # be admitted by other rules too (its label, its id or accept); they
        # count toward its size cap, so a bigger-cap rule is not lost to the
        # hidden branch.
        admitting = _visibly_admitting(node, rules, survey) if visible_ok else []
        return True, list(dict.fromkeys([*hidden_rules, *admitting]))
    if not visible_ok:
        raise ValidationError(
            "selected element is not a file input (or is a "
            "hidden/disabled/readonly/decoy element) — refusing to upload")

    # Gate 3: authorize the control against the page rules matching THIS URL —
    # by its visible label, or by the exact id/name (field_ids) or accept value
    # (accept) the operator named in that same rule. Fail closed, exactly as
    # write-text does.
    admitting = _visibly_admitting(node, rules, survey)
    if not admitting:
        raise ValidationError(
            f"file input does not match any upload-file rule for "
            f"{p.host}{p.path or '/'} — refusing to upload")
    return False, admitting


@dataclass(frozen=True)
class WriteGate:
    """The full gate sequence for one write request, bound to one rule set.

    Built once per request, from a single read of the access rules, and run by
    the session *inside the driver-lock hold that performs the action*. So the
    URL it judges, the element it judges, the rules it judges them by and the
    page the action lands on are all the same — nothing (a concurrent
    ``navigate``, a config hot-reload) can come between the decision and the
    action. Both checks raise :class:`ValidationError` to refuse.
    """
    check_page: Callable[[str], None]                # gate 1: (url); runs before the DOM is read
    check_element: Callable[[str, str, dict], None]  # gates 2+: (url, css_selector, found)


class AdmittedFile:
    """The one file this request's upload gate admitted.

    Written by the gate's page check and read by the action it guards, so the
    bytes that were *judged* are the bytes the browser is *handed*. The action
    deliberately cannot resolve the caller's spelling for itself: resolving twice
    means the second resolve can land somewhere the first never saw if a symlink
    or a directory inside an allowed location is replaced in between — and that
    result would reach the browser unchecked. One resolve, carried.

    ``path`` is browden's own private copy of the admitted file, not the file the
    agent named (:attr:`origin`). Carrying a path alone was not enough: Chrome
    opens it when the page submits the form, re-resolving the name from scratch
    long after this gate ran, so the contents could be swapped or grown in
    between. See :mod:`upload_staging`.

    Per request, like the gate that owns it; it is never shared or reused.
    """

    __slots__ = ("_path", "_origin", "size")

    def __init__(self) -> None:
        self._path: "Path | None" = None
        self._origin: "Path | None" = None
        self.size = 0

    def admit(self, path: Path, size: int, origin: "Path | None" = None) -> None:
        """Record the path the browser gets, its judged size, and the caller's file.

        ``origin`` is the file the agent named, once resolved — kept apart from
        ``path`` because ``path`` is browden's private copy of it (see
        :mod:`upload_staging`), whose name is a temp directory nobody asked
        about. Refusal messages and the tool's result report ``origin``; only the
        browser sees ``path``. It defaults to ``path`` for the test helpers that
        admit a file directly without staging one.
        """
        self._path = path
        self._origin = origin if origin is not None else path
        self.size = size

    @property
    def origin(self) -> Path:
        """The caller's own file, for messages and reporting. Never sent anywhere."""
        if self._origin is None:
            raise ValidationError(
                "no file was admitted by the upload gate — refusing to upload")
        return self._origin

    @property
    def path(self) -> Path:
        """The admitted path — browden's staged copy. Raises if the page check never ran."""
        if self._path is None:
            # Unreachable while GatedPage gates before it acts; fail closed
            # rather than trust that, because what follows is a filesystem read.
            raise ValidationError(
                "no file was admitted by the upload gate — refusing to upload")
        return self._path


class AdmittedControl:
    """Whether this request's upload gate admitted its file input as a hidden control.

    Written by the gate's element check and read by the action it guards, like
    :class:`AdmittedFile`: the backend skips its live visibility check only for
    the input the gate judged and admitted as hidden, never on its own say-so.
    Per request; never shared or reused.
    """

    __slots__ = ("hidden",)

    def __init__(self) -> None:
        self.hidden = False


@dataclass(frozen=True)
class UploadFileGate(WriteGate):
    """A :class:`WriteGate` that also carries the file its page check admitted.

    ``upload-file`` is the one action whose subject is not fully described by the
    element it touches: it also has a *file*, judged by gate 4. This carries that
    decision to the action, so there is no second path in play for the action to
    pick up by mistake.
    """
    admitted: AdmittedFile = field(default_factory=AdmittedFile)
    control: AdmittedControl = field(default_factory=AdmittedControl)


def click_gate(access_rules: BrowdenAccessRuleSet) -> WriteGate:
    """The ``click`` gates, bound to ``access_rules``."""
    return WriteGate(
        check_page=lambda url: check_action_host(access_rules, "click", url),
        check_element=lambda url, css_selector, found: validate_click_target(
            access_rules, url, css_selector, found))


@dataclass(frozen=True)
class EditorGate(WriteGate):
    """A :class:`WriteGate` for ``insert_text`` / ``press_key`` that records
    whether its element check admitted the target as a hidden editor.

    The backend skips its live visibility check only for the element the gate
    judged and admitted as hidden, never on its own say-so (like
    :class:`UploadFileGate`'s :class:`AdmittedControl`).
    """
    control: AdmittedControl = field(default_factory=AdmittedControl)


def check_typed_value(value: str) -> None:
    """Refuse text carrying a WebDriver special-key code point (U+E000–U+E05D).

    The driver types ``value`` character by character and presses each of those
    as a key — U+E009 is Control, U+E007 is Enter — so a value could otherwise
    send chords, Enter or paste (Control+v) that no press-key rule lists, into any
    field a write-text rule admits.
    """
    bad = webdriver_special_chars(value)
    if bad:
        raise ValidationError(
            f"text contains WebDriver special-key code point(s) {', '.join(dict.fromkeys(bad))}, "
            f"which the driver would press as keys — refusing to insert text "
            f"(send keys with press_key)")


def check_typed_controls(value: str, node: dict) -> None:
    """Refuse characters the driver would press as Enter or Tab where they act as keys.

    ChromeDriver types ``\n`` / ``\r`` as Enter and ``\t`` as Tab. In a
    single-line ``<input>`` Enter submits its form — a press-key the rules never
    granted. Tab moves focus out of any field (an ``<input>``, a ``<textarea>``,
    an editor), so the rest of the text would go to the next field, which no gate
    judged. Newlines stay allowed in a ``<textarea>`` and an editor, where they
    are text.
    """
    if "\t" in value:
        raise ValidationError(
            "text contains a tab, which the driver presses as Tab (moving focus to "
            "another field) — refusing to insert text (send Tab with press_key)")
    if node.get("tag") == "input" and ("\n" in value or "\r" in value):
        raise ValidationError(
            "text for a single-line <input> contains a newline, which the driver "
            "presses as Enter (submitting its form) — refusing to insert text "
            "(send Enter with press_key)")


def write_text_gate(access_rules: BrowdenAccessRuleSet, value: str = "") -> EditorGate:
    """The ``insert_text`` gates for ``value``, bound to ``access_rules``.

    ``value`` is judged before the DOM is read (:func:`check_typed_value`).
    """
    control = AdmittedControl()

    def check_page(url: str) -> None:
        check_action_host(access_rules, "write-text", url)
        check_typed_value(value)

    def check_element(url: str, css_selector: str, found: dict) -> None:
        control.hidden = _admit_write_text_target(access_rules, url, css_selector, found)
        check_typed_controls(value, found["elements"][0])

    return EditorGate(check_page=check_page, check_element=check_element, control=control)


def press_key_gate(access_rules: BrowdenAccessRuleSet, key: str) -> EditorGate:
    """The ``press_key`` gates for ``key``, bound to ``access_rules``."""
    control = AdmittedControl()

    def check_element(url: str, css_selector: str, found: dict) -> None:
        control.hidden = _admit_press_key_target(access_rules, url, css_selector, found, key)

    return EditorGate(check_page=lambda url: check_action_host(access_rules, "press-key", url),
                      check_element=check_element, control=control)


def upload_file_gate(access_rules: BrowdenAccessRuleSet, file_path: str) -> UploadFileGate:
    """The ``upload_file`` gates for ``file_path``, bound to ``access_rules``.

    The filesystem gate runs in ``check_page``, i.e. **before the DOM is read**:
    there is no reason to inspect a page for an upload that is refused whatever
    the page holds, and it keeps the decision inside the one driver hold with
    every other gate (see docs/design/gate-atomicity.md).

    The path it admits is recorded on the returned gate (:class:`AdmittedFile`)
    and is the only one the action can reach.
    """
    admitted = AdmittedFile()
    control = AdmittedControl()

    def check_page(url: str) -> None:
        check_action_host(access_rules, "upload-file", url)
        # Before the DOM is read, the most any rule on this page could grant: a
        # file over every one of their caps is refused whatever control it targets.
        p = _parsed(url)
        page_rules = access_rules.rules_for("upload-file", p.host, p.path,
                                            p.query, p.fragment)
        admitted.admit(*_admit_upload_file(access_rules.allowed_upload_locations, file_path,
                                           max_upload_bytes=access_rules.upload_cap(page_rules)))

    def check_element(url: str, css_selector: str, found: dict) -> None:
        # check_page has already staged a private copy of the file. This check can
        # still refuse — the rule admitting *this* control may cap smaller than the
        # page-wide maximum staged against — so the copy is discarded on the way
        # out, leaving nothing behind for an upload that never happened. Nothing
        # has been handed to the browser at this point; once it has, the copy is
        # the age reap's business, because Chrome has not read it yet.
        try:
            control.hidden, admitting = _admit_upload_target(
                access_rules, url, css_selector, found)
            # Now the rules that admit THIS control are known: the file must fit
            # the cap one of them grants (its max_bytes, else max_upload_bytes).
            _check_upload_size(admitted.origin, admitted.size,
                               access_rules.upload_cap(admitting))
        except BaseException:
            upload_staging.discard(admitted.path)
            raise

    return UploadFileGate(check_page=check_page, check_element=check_element,
                          admitted=admitted, control=control)
