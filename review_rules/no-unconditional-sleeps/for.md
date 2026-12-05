# Applies to

- `test/e2e/**/*.py`
- `test/unit/**/*.py`
- `test/e2e/conftest.py`, `test/e2e/mcp_harness.py` — the fixtures that decide
  which intervals the tests below them inherit.

## What to look for in a diff

- `time.sleep(...)` / `await asyncio.sleep(...)` with a literal > ~0.2s outside
  a polling loop
- a deadline derived from a production default
  (`DEFAULT_RELOAD_INTERVAL_SECONDS + 15`) in a fixture that never overrides
  that default
- a new server/session fixture that does not set `BROWDEN_RELOAD_INTERVAL` (or
  inject the relevant interval) although its tests wait on a poller
- `sleep` immediately followed by an assertion of an absence (`is None`,
  `not in`, `== []`, `poll() is None`)
- a polling loop whose step is large (`await asyncio.sleep(0.5)`) — correct in
  shape, needlessly coarse

## Not this rule

- Short settles inside a polling step (`0.05`-`0.1s`).
- A wait that is the subject of the test: a page-load bound, a process-death
  poll after a signal, the `perf_benchmark/**` timings.
- `test/unit/**` tests that inject a fake clock and advance it explicitly —
  that is the pattern this rule asks for.
