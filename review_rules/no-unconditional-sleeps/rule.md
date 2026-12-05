# Tighten the interval and poll to a deadline; never sleep a fixed wait

A test that waits for something must poll for the thing it wants, up to a
generous deadline. It must not `sleep(n)` for the time the thing usually takes.

Where the wait is a configured interval, **tighten the interval** rather than
waiting out the production value. `BROWDEN_RELOAD_INTERVAL=0.2` exists for
exactly this and makes a config-reload test land in about a second instead of
ten.

## Why

Two failures, opposite in direction.

- **A fixed sleep that is long enough is pure cost, forever.** The e2e suite
  gates every deploy. `test_hot_reload.py` held an unconditional
  `await asyncio.sleep(25)` -- the single largest wait in the suite -- because
  its harness never tightened the poll interval, while `test_allowlist_reload.py`
  already did the same work in about a second. Two `list_tabs` tests each sat
  through the real 10s config poller for the same reason. Roughly 40 seconds of
  the run was a test waiting on a number it could have set.
- **A fixed sleep that is too short becomes a false pass.** The "nothing
  happened" negatives in `test_restart_on_chrome_update.py` and
  `test_software_webgl.py` slept 1s and then asserted an absence. On a loaded
  runner, fewer reaper ticks land inside that second than the test assumes, so
  it passes because nothing had time to happen -- not because nothing was
  supposed to. That failure is invisible: the test is green either way.

A deadline-based poll fixes both. It returns as soon as the condition holds
(fast on an idle box) and still waits long enough on a loaded one, and the
deadline is a timeout for a hung system rather than the expected wait.

## How to comply

- Set the interval: `monkeypatch.setenv("BROWDEN_RELOAD_INTERVAL", "0.2")` in
  the server fixture, an injected `reap_interval_seconds=lambda: 0.05`, or an
  injected clock.
- Poll: `await _wait_until(predicate, DEADLINE)`, with `DEADLINE` loose (10-15s)
  and the poll step small (0.05-0.1s). Fail with a message naming what never
  happened, not a bare `assert`.
- For an *absence*, do not sleep and assert. Drive the thing that would cause
  the event a known number of times (an injected clock, an explicit tick call)
  and assert it did not fire -- or push the assertion down to a unit test with a
  fake clock, which is where "the reaper does not sweep on a tool call" belongs.
- Keep real-time waits only where the wait *is* the subject: a page-load bound,
  a process-death poll after a signal.
