# Applies to

- `test/unit/**/*.py`
- `test/e2e/**/*.py`
- `test/unit/mcp/gated_fakes.py`, `test/e2e/gates.py` and the conftests — the
  shared fakes themselves, which must stay at the boundary too.

## What to look for in a diff

- `patch` / `patch.object` / `monkeypatch.setattr` whose target name starts with
  `_`, or is a module-level global of code under test (`server._store`)
- `importlib.reload` anywhere in a test
- a test reaching into `obj._something` to *set* it (reading a private to assert
  on observed state is a lesser smell; writing one is this rule)
- a fake class whose methods mirror the names of the class under test rather
  than the driver's API
- a new constructor keyword added to production code solely so a test can
  inject a fake — fine for a clock or an interval, a smell for a private helper

## Not this rule

- Faking ChromeDriver, WebElements, sockets, `urlopen`, `subprocess`, the clock,
  or a `tmp_path` config root. That is the boundary, and it is what this rule
  asks for.
- `monkeypatch.setenv` for documented environment variables
  (`BROWDEN_RELOAD_INTERVAL`, `BROWDEN_HEADLESS`).
- *Reading* a private for an assertion where no public surface exposes it
  (`session._registry.tracked_ids()`, `session._backend._chrome_proc`). Prefer a
  public accessor, but an assertion cannot hide a deleted method the way a stub
  can.
