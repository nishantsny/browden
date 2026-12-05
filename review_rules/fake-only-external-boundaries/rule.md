# Fake the driver, the network and the clock — never a private method

A test may replace only the boundaries the process does not own: the Selenium
driver and its WebElements, sockets and `urlopen`, the clock, the filesystem
root it is pointed at, and subprocesses.

It must not patch a private attribute or method of the code under test
(anything named `_foo`), nor reload a module to swap its globals.

## Why

**A stubbed private method keeps passing after the real one is deleted.** This
has already cost this repo: a test stubbed a `_helper`, the method was later
removed from the source, every test using the stub stayed green, and 14 CI e2e
failures followed. A fake at a private seam asserts that the test's own stub
behaves — the one thing never shipped.

**And it makes refactors fail for no reason.** A private name is not an
interface. Renaming `_vet` should not break a test that never meant to pin the
name.

The module-reload variant is worse, because it is also order-dependent.
`test_invalidate_is_not_read_gated_but_reads_still_are` called
`importlib.reload` on the server module and patched `server._store` and
`server._refresher`. It asserted real behaviour -- that `invalidate_dom_cache`
skipping the read gate must not become a read channel -- but through a seam that
leaks into whatever test runs next, and in a way that would survive the
server's wiring being rebuilt around it. The same property is testable through
`test/unit/mcp/gated_fakes.py`: a canned URL, the real gate, the real rules.

A fake driver is different in kind: ChromeDriver is a separate process speaking
a wire protocol. Standing in for it is standing in for the outside world, which
is what a test is supposed to control.

## How to comply

- Fake a WebElement (`is_displayed`, `is_enabled`, `send_keys`, `click`,
  `get_dom_attribute`) or a driver, and let the real backend method run on it.
  `test/unit/web_navigator/selenium_chrome/test_backend_frames.py` has the
  established shape.
- For the tool layer, use `test/unit/mcp/gated_fakes.py` — real gates and real
  rules over a fake session.
- Inject the clock and the intervals through the constructor
  (`reap_interval_seconds=lambda: 0.05`), which the session manager already
  supports; do not patch a module-level default.
- Point the code at a `tmp_path` config dir rather than patching the resolver
  that finds it.
- If a property is only reachable by patching a private, that is a design
  signal: pass the collaborator in, or assert the property one layer out where
  it is observable.
