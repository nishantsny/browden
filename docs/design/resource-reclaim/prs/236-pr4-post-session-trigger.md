# #236 PR 4: post-session trigger (after #233)

**Issue:** #236 (per-profile storage sweep) · **Design:**
[../design/236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)
· **Test plan:**
[../test-plans/236-profile-storage-sweep.md](../test-plans/236-profile-storage-sweep.md)
· **Master plan:** [../README.md](../README.md)

## Goal

Sweep a configured profile right after its session ends, on both of #233's
retirement paths (last-tab `close_tab` and reaper idle retirement). Once #233
PR 3 lands, idle retirement becomes the main sweep trigger for a configured
profile and the launch sweep the backstop. Implementation step 9 of the design.

## Scope

- One call, `self._backend.sweep_storage()`, after `shutdown()` in #233's
  `BrowserSessionManager._retire_in_hold`, wrapped so a failure is logged and
  never blocks eviction.
- Schema and docs:
  - No schema change.
  - Update the README "when it runs" paragraph. Idle retirement is the main
    trigger for a configured profile, and launch is the backstop.
  - The design doc's **Status** becomes "implemented".

## Tests

All in the [test plan](../test-plans/236-profile-storage-sweep.md):

- `test_retire_sweeps_after_shutdown` and
  `test_retire_sweep_failure_still_evicts` in
  `test/unit/web_navigator/test_session.py`. They use `FakeBackend` (`:30`),
  extended with a recording `sweep_storage`. This is a fake of the backend
  boundary; no private method is stubbed.
- `test_reaper_retirement_sweeps_a_configured_profile` (same file). An idle
  configured session, with the clock advanced past `IDLE_TTL_SECONDS` and one
  reaper tick, records `shutdown` then `sweep_storage`.
- The e2e
  `test_persistent_cookie_survives_idle_retirement_sweep_and_relaunch` in
  `test/e2e/test_profile_storage_sweep.py`.

## CHANGELOG `[Unreleased]`

Under `### Changed`:

> A profile with `storage_sweep` is now also swept right after its session
> ends, whether its last tab was closed or it was idle-retired by the reaper
> (#233). Not only at the next launch. The sweep never touches cookies
> (`Cookies`, `Network/Cookies`), logins or session-restore files, so a retired
> profile comes back signed in.

## Depends on / blocks

- **Depends on:**
  - #233 PR 2 ([233-pr2-retire-primitive.md](233-pr2-retire-primitive.md), the
    retire primitive and `close_tab`) for the last-tab path.
  - #233 PR 3 ([233-pr3-idle-sweep-retires.md](233-pr3-idle-sweep-retires.md),
    the idle sweep retires, extended to every profile per the user's decision)
    for the reaper path.
  - PR 3 of this plan
    ([236-pr3-config-launch-trigger.md](236-pr3-config-launch-trigger.md)).
  - PR 4 can merge after #233 PR 2. The reaper path then switches on, with no
    further change here, when #233 PR 3 merges. The reaper unit test and the
    e2e land with whichever of the two merges second.
- **Blocks:** nothing in this plan; it closes the plan.

## Size

S, about 10 lines of code, 100 lines of unit tests and 80 lines of e2e.

## Done when

- [ ] `test_retire_sweeps_after_shutdown`: `FakeBackend.calls` shows
      `shutdown` before `sweep_storage`.
- [ ] `test_retire_sweep_failure_still_evicts`: `sweep_storage` raises, the
      session is still evicted, and a warning is logged.
- [ ] `test_reaper_retirement_sweeps_a_configured_profile` (needs #233 PR 3)
      passes.
- [ ] `test_persistent_cookie_survives_idle_retirement_sweep_and_relaunch`
      (after #233 PRs 2 and 3) passes.
- [ ] Suites and lint: `uv run --extra dev pytest test/unit/ -q` (CI
      `unit.yml` on Linux, macOS, Windows), `uv run --extra dev ruff check .`,
      `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` (`e2e.yml`
      green).
- [ ] Non-regression: every pre-existing test passes unchanged.
- [ ] Docs: the README "when it runs" paragraph is updated; the design doc's
      Status reads "implemented".
- [ ] The CHANGELOG `[Unreleased]` Changed entry above is present.
