# Applies to

- `test/e2e/**/*.py`
- `test/unit/**/*.py`

Every test that expects a gate, a policy or a cap to refuse — and every test
asserting the allowed half of such a pair.

## What to look for in a diff

- `not in` applied to an error message, a refusal string or a tool result's text
- `assert not <something>_refused(...)` / `assert not await ...`
- `pytest.raises` with no `match=`
- a helper returning `bool` for "was it refused", used in its negated form

## Not this rule

- A negative *beside* a positive assertion of the same refusal, used to
  distinguish two refusal reasons (encouraged — see `examples.md`).
- Negatives about state rather than messages, where the state can genuinely
  change: `assert handle not in [p["id"] for p in pages]` after a tab was
  closed. Those are falsifiable; the rule is about message substrings.
