# Applies to

- `test/e2e/**/*.py` — where the rule pays, because each case is a Chrome launch.
- `test/unit/**/*.py` — for readability; a near-twin unit test costs
  milliseconds, so merge it for clarity, not for runtime.

## What to look for in a diff

- a new test function whose body is an existing one with one literal changed
- a `parametrize` list gaining a case with no comment naming the branch it
  reaches
- parameters that are two spellings of the same state: `display:none` vs
  `visibility:hidden` vs `left:-9999px`; `yolo=True` vs `False` on a path that
  never consults the profile; a visible vs hidden frame downstream of an origin
  check that already refused
- two tests that share a long setup and differ only in the last two calls
  (merge, do not parametrize)
- `ids=` missing, or ids that restate the value (`ids=["true", "false"]`)
  rather than the reason

## Not this rule

- Cases that reach different code: distinct Chrome behaviours (`about:srcdoc`
  vs `about:blank`), different gates firing, different error classes.
- A positive-control case beside a guard case. They assert opposite outcomes,
  which is the point — without the control, a guard that always raised would
  pass.
- Exhaustive decision tables in `test/unit/mcp/validator/**`. Covering the
  whole matrix cheaply, one layer down, is exactly what lets the e2e suite keep
  one case.
