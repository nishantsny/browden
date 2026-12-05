# Examples

## Bad — a fixed sleep because the interval was never tightened

`test/e2e/test_hot_reload.py::test_broken_edit_keeps_last_good_policy`
(deleted in the test-reconciliation change):

```python
_RELOAD_DEADLINE = DEFAULT_RELOAD_INTERVAL_SECONDS + 15      # 25s
...
harness.allowlist_path.write_text('read: {enabled: true\n  broken: [')
# Wait past a full poll interval so the poller has re-stat'd and tried
# (and rejected) the broken file at least once.
await asyncio.sleep(_RELOAD_DEADLINE)
assert not await _is_allowlist_refused(mcp, url, handle)
```

25 seconds, unconditionally, every run. The fixture never set
`BROWDEN_RELOAD_INTERVAL`, so the poller really did tick every 10s.

## Bad — sleep-then-assert-an-absence

`test/e2e/test_restart_on_chrome_update.py`, the unchanged-version half:

```python
await asyncio.sleep(REAP_INTERVAL * 5)      # ~1s
assert proc.poll() is None                  # nothing was restarted
```

The assertion holds if the reaper correctly declined to restart, and equally if
the box was loaded enough that no tick completed. Nothing distinguishes them.

## Good — tighten, then poll to a deadline

`test/e2e/test_allowlist_reload.py`:

```python
monkeypatch.setenv("BROWDEN_RELOAD_INTERVAL", "0.2")        # in the fixture
...
async def _wait_until(predicate, deadline_s: float) -> bool:
    end = time.time() + deadline_s
    while time.time() < end:
        if await predicate():
            return True
        await asyncio.sleep(0.1)
    return False

allowlist_path.write_text(_DISALLOWED_CFG)
assert await _wait_until(lambda: _refused(mcp, _URL, handle), 15.0), \
    "the tightening edit was never picked up by the hot-reload poller"
```

Returns in ~0.3s in practice, tolerates a loaded runner up to 15s, and says what
failed. The whole three-phase reload cycle this test now covers -- tighten,
loosen, corrupt -- costs less than the single sleep above.

## Good — a real-time wait that IS the subject

`test/e2e/test_page_load_timeout.py::test_a_page_whose_load_event_never_fires_is_cut_short`:
the 5s bound is the thing under test, so waiting for it is the measurement, not
an approximation of one.
