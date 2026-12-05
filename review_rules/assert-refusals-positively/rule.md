# Assert a refusal by its own phrase, never as a negative

A test that expects a gate to refuse must assert the **positive** signature of
that refusal: the phrase the gate words it with (`"not on allowlist"`,
`"scheme not allowed"`, `"cross-domain frame ignored"`, `"not visible"`), or
`pytest.raises(..., match=...)`.

`assert "cross-origin" not in msg`, `assert not await _refused(...)` and
`assert "new browser session" not in err` are not assertions about a refusal.
They are assertions about the absence of one substring.

The same applies to the *allowed* half of a pair: "was not refused" is satisfied
by any failure, so assert what success produced instead — the content that was
read, or the tab dict the navigation returned.

## Why

**A negative is satisfied by every unrelated failure.** A renamed tool, a
missing selector, a server that died at startup, a typo in the fixture, a
crash — all of them yield a message that does not contain the forbidden
substring, so the test is green. These are security gates: the test suite was
reporting that a frame-origin check, a scheme check and a PSL reduction held,
when all it had observed was that something went wrong in a different way.

The weaker variant is just as bad in the other direction: two tests whose only
difference is which substring is *absent* (`"cross-origin" not in refused`
versus `"cross-origin" in refused`) are the same test, and neither one pins the
reason the gate gave.

## How to comply

- Assert the phrase: `assert "not on allowlist" in refused, refused` — include
  the message in the assert so a failure shows what was actually said.
- For an exception, `pytest.raises(ValueError, match="not visible")`.
- For the allowed half, assert the positive outcome: the element's text, the
  landed URL, the `{"url": ...}` the `navigate` tool returned. A host that is
  allowed but unresolvable still returns a tab dict — assert that, not the
  absence of a refusal.
- Keep a `not in` only as a *secondary* guard next to a positive assert, to pin
  *which* of two refusals fired (as `test_a_frame_whose_url_is_denied_is_refused`
  does: `"frame_url" not in refused and "allowlist" in refused.lower()`).
