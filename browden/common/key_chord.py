"""What ``press_key`` may send: one control key, an editing key, or a modifier chord.

Pure. Shared by the press-key gate, which decides whether a key is ever
sendable and whether a rule lists it, and by the backend, which turns the
parsed key into driver input. One parser for both means the key that was judged
is the key that is sent.

A key string is ``Mod+Mod+Base``: zero or more modifiers, then exactly one base
key, joined by ``+``. Modifiers are the W3C ``key`` names ``Control``, ``Alt``,
``Shift`` and ``Meta``. The base is one of:

* a **control key** (:data:`CONTROL_KEYS`): Enter, Space, Tab, Escape, the
  arrows, Home/End, PageUp/PageDown. Allowed alone or under any modifiers, so
  ``Shift+ArrowRight`` (extend a selection) and ``Control+End`` are chords;
* an **editing key** (:data:`EDITING_KEYS`): Backspace and Delete. Alone or under
  any modifiers. They remove text but cannot add any;
* a single **lowercase letter or digit**, and only in a chord that holds
  ``Control`` or ``Meta`` (``Control+h``, ``Control+Alt+m``). That is a shortcut,
  not typing: with Control or Meta held a browser inserts no character.

Everything else is refused, and that is the security boundary of the action:

* **No plain character keys**, and none under Shift or Alt alone. ``a``,
  ``Shift+a`` (= "A") and ``Alt+e`` (on macOS, Option+E types an accent) all put
  text into the page. Typing text is ``insert_text``'s job, gated by the field's
  visible label, so press-key must not become a second text-entry channel that
  skips that gate.
* **No paste.** ``Control+v`` / ``Meta+v`` (with or without Shift or Alt) would
  insert this machine's clipboard into the page: text no gate has seen,
  possibly a password, sent to a website. Refused even if a rule lists it.
* No uppercase base letter (``Control+H``): it is ambiguous between "h" and
  "Shift+h". Write the Shift explicitly.

The canonical form orders the modifiers ``Control``, ``Alt``, ``Shift``,
``Meta``, so ``Shift+Control+End`` and ``Control+Shift+End`` are one key. Rules
are compared in canonical form, so either spelling in the allowlist authorizes
either spelling in a request.
"""
from dataclasses import dataclass

# The single control keys press-key has always sent: activation and navigation,
# never characters. W3C UI Events `key` values.
CONTROL_KEYS = frozenset({
    "Enter", "Space", "Tab", "Escape",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
    "Home", "End", "PageUp", "PageDown",
})

# Keys that delete text. They cannot insert any, so they are not a text-entry
# channel, but they do change content, so a rule must list them by name.
EDITING_KEYS = frozenset({"Backspace", "Delete"})

# Canonical order of the modifiers in a chord.
MODIFIERS = ("Control", "Alt", "Shift", "Meta")

# A character base is a shortcut only while one of these is held.
_SHORTCUT_MODIFIERS = frozenset({"Control", "Meta"})

_CHARACTER_BASES = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")

# Paste inserts the host clipboard into the page, so it is never sendable.
_PASTE_BASES = frozenset({"v"})


@dataclass(frozen=True)
class KeyChord:
    """A parsed, sendable key: its modifiers (canonical order) and its base key."""
    modifiers: "tuple[str, ...]"
    base: str

    @property
    def canonical(self) -> str:
        return "+".join((*self.modifiers, self.base))

    @property
    def is_character(self) -> bool:
        """True when the base is a letter or digit (only ever in a shortcut chord)."""
        return self.base in _CHARACTER_BASES


class KeyRefused(ValueError):
    """A key string that press-key never sends, with the reason why."""


def parse_key(key: str) -> KeyChord:
    """Parse ``key`` into a :class:`KeyChord`, or raise :class:`KeyRefused`.

    See the module docstring for what is accepted and why.
    """
    if not isinstance(key, str) or not key:
        raise KeyRefused("key must be a non-empty string")
    # A lone "+" is a character key, not an empty chord.
    parts = key.split("+") if key != "+" else ["+"]
    if any(p == "" for p in parts):
        raise KeyRefused(f"key {key!r} has an empty part (write chords as 'Shift+ArrowRight')")
    *mods, base = parts
    for m in mods:
        if m not in MODIFIERS:
            raise KeyRefused(
                f"{m!r} in {key!r} is not a modifier (use {', '.join(MODIFIERS)})")
    if len(set(mods)) != len(mods):
        raise KeyRefused(f"key {key!r} repeats a modifier")
    if base in MODIFIERS:
        raise KeyRefused(f"key {key!r} has no base key after its modifiers")
    held = frozenset(mods)
    if base in CONTROL_KEYS or base in EDITING_KEYS:
        pass
    elif base in _CHARACTER_BASES:
        if not held & _SHORTCUT_MODIFIERS:
            raise KeyRefused(
                f"key {key!r} would type a character — press-key sends only control "
                f"keys, Backspace/Delete, and Control/Meta shortcut chords; type text "
                f"with insert_text instead")
        if base in _PASTE_BASES:
            raise KeyRefused(
                f"key {key!r} is paste, which would insert this machine's clipboard "
                f"into the page — never sent")
    else:
        raise KeyRefused(
            f"key {key!r} is not sendable — press-key sends only "
            f"{sorted(CONTROL_KEYS | EDITING_KEYS)}, optionally under modifiers, or a "
            f"Control/Meta chord on a lowercase letter or digit (e.g. 'Control+h'); "
            f"type text with insert_text instead")
    ordered = tuple(m for m in MODIFIERS if m in held)
    return KeyChord(modifiers=ordered, base=base)


def canonical_key(key: str) -> "str | None":
    """The canonical spelling of ``key``, or ``None`` if press-key never sends it."""
    try:
        return parse_key(key).canonical
    except KeyRefused:
        return None
