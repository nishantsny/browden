"""What ``press_key`` is asked to send: one key, or a modifier chord, parsed.

Pure. Shared by the press-key gate, which decides whether a rule lists the key,
and by the backend, which turns the parsed key into driver input. One parser for
both means the key that was judged is the key that is sent.

A key string is ``Mod+Mod+Base``: zero or more modifiers, then exactly one base
key, joined by ``+``. Modifiers are the W3C ``key`` names ``Control``, ``Alt``,
``Shift`` and ``Meta``. The base is a named key (:data:`NAMED_KEYS`: Enter,
the arrows, Backspace, F1…F12, …) or any single character (``a``, ``A``, ``7``,
``/``, ``+``). ``Control++`` is Control with the ``+`` key.

**There is no built-in set of refused keys.** Whether a key may be sent is decided
only by the operator's rules: a key or chord is sent when a press-key rule
matching the page lists it in ``keys`` (or lists the wildcard ``'*'``, meaning
any keyboard command on that rule's pages). That is a deliberate trade, and it
opens two things an operator must weigh before listing them:

* **press_key can type text.** A character key, or ``'*'``, lets press_key enter
  text into the focused control, which ``insert_text`` would only do for a field
  whose visible label the ``write-text`` rule admits. The press-key rule's own
  ``label`` regex is then the only check on where that text goes.
* **``Control+v`` / ``Meta+v`` paste this machine's clipboard into the page** —
  content no gate has seen, possibly a password — and send it to the website.

The canonical form orders the modifiers ``Control``, ``Alt``, ``Shift``,
``Meta`` and keeps the base exactly as written (``Control+H`` and ``Control+h``
are different keys), so ``Shift+Control+End`` and ``Control+Shift+End`` are one
key. Rules are compared in canonical form.
"""
from dataclasses import dataclass

# The single control keys press-key has always sent: activation and navigation.
# They are what an `allow_all` profile grants without listing anything.
CONTROL_KEYS = frozenset({
    "Enter", "Space", "Tab", "Escape",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
    "Home", "End", "PageUp", "PageDown",
})

# Every named (non-character) key the parser knows. W3C UI Events `key` values.
NAMED_KEYS = CONTROL_KEYS | frozenset(
    {"Backspace", "Delete", "Insert", "Help", "Pause", "Clear"}
    | {f"F{n}" for n in range(1, 13)})

# Canonical order of the modifiers in a chord.
MODIFIERS = ("Control", "Alt", "Shift", "Meta")

# The rule `keys` entry that matches any key or chord.
ANY_KEY = "*"


@dataclass(frozen=True)
class KeyChord:
    """A parsed key: its modifiers (canonical order) and its base key."""
    modifiers: "tuple[str, ...]"
    base: str

    @property
    def canonical(self) -> str:
        return "+".join((*self.modifiers, self.base))

    @property
    def is_character(self) -> bool:
        """True when the base is a single character rather than a named key."""
        return self.base not in NAMED_KEYS


class KeyRefused(ValueError):
    """A key string that is not a key or chord at all, with the reason why."""


def parse_key(key: str) -> KeyChord:
    """Parse ``key`` into a :class:`KeyChord`, or raise :class:`KeyRefused` if malformed."""
    if not isinstance(key, str) or not key:
        raise KeyRefused("key must be a non-empty string")
    # A trailing "+" key: "+" alone, or "Control++".
    if key == "+":
        mods, base = [], "+"
    elif key.endswith("++"):
        mods, base = key[:-2].split("+"), "+"
    else:
        *mods, base = key.split("+")
    if any(p == "" for p in [*mods, base]):
        raise KeyRefused(f"key {key!r} has an empty part (write chords as 'Shift+ArrowRight')")
    for m in mods:
        if m not in MODIFIERS:
            raise KeyRefused(
                f"{m!r} in {key!r} is not a modifier (use {', '.join(MODIFIERS)})")
    if len(set(mods)) != len(mods):
        raise KeyRefused(f"key {key!r} repeats a modifier")
    if base in MODIFIERS:
        raise KeyRefused(f"key {key!r} has no base key after its modifiers")
    if base not in NAMED_KEYS and len(base) != 1:
        raise KeyRefused(
            f"{base!r} in {key!r} is neither a single character nor a known key name "
            f"({', '.join(sorted(NAMED_KEYS))})")
    held = frozenset(mods)
    return KeyChord(modifiers=tuple(m for m in MODIFIERS if m in held), base=base)


def canonical_key(key: str) -> "str | None":
    """The canonical spelling of ``key``, or ``None`` if it is not a key at all."""
    try:
        return parse_key(key).canonical
    except KeyRefused:
        return None


def rule_lists_key(rule_keys: "frozenset[str]", chord: KeyChord) -> bool:
    """True iff a rule's (canonicalized) ``keys`` lists ``chord`` or the wildcard."""
    return ANY_KEY in rule_keys or chord.canonical in rule_keys
