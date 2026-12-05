# Applies to

- `test/e2e/**/*.py`
- `test/unit/**/*.py`

Any test that observes an outcome through a fixture page's own echo, or whose
assertions describe browser or standard-library behaviour.

## What to look for in a diff

- assertions on a fixture page's rendered markup for its own sake: class names
  the page's JS adds, sidebar/card text, a screen-reader mirror's contents
- assertions on well-known platform behaviour: cookies persisting within a
  profile, radio-group exclusivity, a `<textarea>` holding text, `dict` ordering
- a test whose name claims a discrimination (the *focused* tab, the *frame's*
  URL, *only* that tab) where both arms of the setup are identical
- a new assertion added to an existing test that names no browden code path
- a large hand-written mock page gaining assertions about how it renders

## Not this rule

- Preconditions and control assertions that make a later assertion falsifiable
  (`assert state == "none"` before acting, a positive control beside a guard
  test) -- see `examples.md`.
- Pinning a *result envelope* browden defines, even when it looks trivial:
  `res["id"] == page["id"]`, `next_offset is None`. browden chose those keys.
- `test/unit/dom/**`, where a parsed literal HTML string is the input under
  test rather than a fixture standing in for a real page.
