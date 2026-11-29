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
``Meta``, so ``Shift+Control+End`` and ``Control+Shift+End`` are one key. An
uppercase letter under any modifier is the lowercase letter plus ``Shift`` —
which is what the driver actually sends — so ``Control+H`` *is*
``Control+Shift+h``, and a rule listing either authorizes both. A lone ``A``
stays ``A`` (it is typing, not a shortcut). Rules are compared in canonical form.

A WebDriver special-key code point (U+E000–U+E05D: the driver reads U+E009 as
Control, U+E007 as Enter, …) is never a "character" here: it would send a key
other than the one written. :func:`webdriver_special_chars` finds them in text,
so ``insert_text`` can refuse a value carrying them.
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

# WebDriver's "normalized key" code points (W3C WebDriver, Keyboard actions):
# element-send-keys and key actions read these as special keys, not characters.
_WEBDRIVER_SPECIAL = range(0xE000, 0xE05E)


def webdriver_special_chars(text: str) -> "list[str]":
    """The WebDriver special-key code points in ``text``, as ``U+XXXX`` strings.

    Text handed to the driver is typed character by character, and each of these
    is pressed as a special key instead: U+E009 is Control, so "\ue009v" in a
    value would paste this machine's clipboard; U+E007 is Enter. They have no
    business in text an agent types.
    """
    return [f"U+{ord(ch):04X}" for ch in text if ord(ch) in _WEBDRIVER_SPECIAL]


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
            f"— write W3C names and chords like 'Enter', 'Escape', 'ArrowLeft', "
            f"'Backspace', 'F5', 'Control+h', 'Shift+End'")
    if webdriver_special_chars(base):
        raise KeyRefused(
            f"{key!r} uses a WebDriver special-key code point "
            f"({webdriver_special_chars(base)[0]}); name the key instead (e.g. 'Enter')")
    held = frozenset(mods)
    if len(base) == 1 and held and base.isupper() and len(base.lower()) == 1:
        # What the driver sends for an uppercase letter under a modifier.
        base, held = base.lower(), held | {"Shift"}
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
