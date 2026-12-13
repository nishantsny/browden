# #233 PR 3 — the idle sweep retires every profile, cookie-preserving, and never relaunches

**Issue:** #233 · **Design:** [../design/233-session-reclaim.md](../design/233-session-reclaim.md) ·
**Test plan:** [../test-plans/233-session-reclaim.md](../test-plans/233-session-reclaim.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

The idle reaper retires a session whose last tab has been idle past
`IDLE_TTL_SECONDS` instead of forgetting the tab, for every profile (default,
configured and runtime alike), preserving cookies, and never ending a Chrome
that has a window browden did not open. The reaper no longer relaunches a
stopped Chrome (leak 4). A per-profile `idle_retire: false` opts out.

## Scope

- `browser_session_manager.py`:
  - the constructor takes `idle_retirable` (`Callable[[], bool]`);
  - `sweep_idle`: `is_running` first (never launches, `backend.py:750-758`),
    forget only on success or `TabNotFoundError`, the human-window guard via
    `unused_launch_window()`, and return a retire verdict with the cookie
    snapshot (an export failure means no verdict);
  - `_sweep_idle_locked` acts on the verdict through `_begin_retirement`
    (shutdown off the loop);
  - `_reaper_loop` exits once retired (`_finish_retirement` must not cancel
    the running reaper task).
- `browser_session_store.py`: pass `idle_retirable` through (like
  `software_webgl`, `browser_session_store.py:68-110`).
- `browden/configs/loader/schema.py` (`_check_profiles`, `:417`) and
  `runtime_configuration.py`: the `profiles.<dir>.idle_retire` boolean
  (default true) and `idle_retire_for()`.
- `server.py`: pass `idle_retire_for(<profile>)` as the `idle_retirable`
  getter (`idle_retirable=lambda: _refresher.runtime_configuration.idle_retire_for(<profile>)`).
- `README.md` / sample allowlist comments: document `idle_retire`.

## Tests

See the [test plan](../test-plans/233-session-reclaim.md) for what each asserts.

- `test/unit/web_navigator/test_session.py`:
  - the sweep cases: the default and configured profiles retire, an
    opted-out profile stays tracked, a human window blocks, a navigated
    launch window blocks, a stopped backend is never relaunched, a
    non-`TabNotFoundError` failure stays tracked, and an export failure means
    no retirement (`test_sweep_keeps_an_opted_out_last_tab_tracked`,
    `test_sweep_does_not_retire_with_a_human_window_open`,
    `test_sweep_does_not_retire_when_the_launch_window_was_navigated`,
    `test_sweep_never_relaunches_a_stopped_browser`,
    `test_sweep_keeps_a_tab_whose_close_failed_for_another_reason`,
    `test_sweep_does_not_retire_when_cookie_export_fails`);
  - the reaper exiting by itself (`test_reaper_exits_after_retiring_its_session`);
  - the shutdown-off-loop case (`test_retirement_shutdown_runs_off_the_loop`);
  - `test_sweep_idle_swallows_close_errors` is replaced by
    `test_sweep_retires_a_session_whose_last_tab_is_idle`.
- `test/unit/mcp/test_server.py`: `idle_retirable` follows the live allowlist
  (`test_idle_retirable_follows_the_live_allowlist`).
- The schema tests for `idle_retire`
  (`test_profiles_idle_retire_accepts_only_booleans`).
- `test/e2e/test_idle_reaper.py`:
  `test_reaper_retires_an_idle_session_and_never_relaunches_it`.
- `test/e2e/test_session_reclaim.py`:
  `test_cookies_survive_idle_retirement_and_relaunch` and
  `test_retirement_leaves_the_profile_prefs_alone`.

## CHANGELOG `[Unreleased]`

- Under `Fixed`: "The idle reaper now ends a profile's Chrome once its last
  tab has been idle for an hour, instead of forgetting the tab and leaving
  Chrome running until the server restarts. This applies to every profile,
  the default one included. The profile's cookies, session cookies included,
  are restored in the next Chrome browden starts for it. Chrome is never
  ended while it has a window browden did not open, so a human using the
  browser keeps it. The reaper also no longer relaunches a Chrome that
  crashed or was stopped by the update check (#233)."
- Under `Added`: "`profiles.<dir>.idle_retire: false` keeps a profile's Chrome
  running when it is idle."

## Depends on / blocks

- **Depends on:** [PR 2](233-pr2-retire-primitive.md).
- **Blocks:** [PR 4](233-pr4-session-cap-reclaim.md).
- **Cross-plan:** from this PR on every profile is idle-retirable, so
  [#236 PR 4](236-pr4-post-session-trigger.md)'s end-of-session hook also fires when the reaper retires a configured
  profile, not only on an explicit `close_tab`; #236 should expect its sweep
  to run about once per idle hour per profile.

## Size

M, ~170 LOC + ~300 test.

## Done when

- `ruff check`, unit and e2e suites exit 0; `unit.yml` and `e2e.yml` green on
  this PR.
- Every test listed above passes; `test_sweep_retires_a_session_whose_last_tab_is_idle`
  is parametrized over the default profile path, a configured profile and a
  runtime profile, and all three retire. Every other existing test in
  `test_session.py` still passes.
- e2e: the reaper retires an idle session (Chrome PID exits after a tick past
  the TTL, two further ticks launch no Chrome); cookies survive an idle
  retirement and relaunch; no `session.restore_on_startup` key in
  `Default/Preferences` afterwards.
- Non-regression: the Chrome-update and WebGL restarts still keep the manager
  in the store (`test_reaper_restarts_an_updated_chrome_and_forgets_its_tabs`
  and the `*webgl*` tests in `test_session.py` pass unchanged).
- Docs: `README.md` and the sample allowlist comments document
  `profiles.<dir>.idle_retire`; `test/e2e/README.md` row for the updated
  `test_idle_reaper.py`; both CHANGELOG entries above, the `Fixed` one saying
  every profile, the default one included, is idle-retired with its cookies
  preserved.
- After deploy (live checks, re-run at the end of PR 4): the reaper half of the
  headful cookie check, the default profile retiring and coming back, the
  human-window guard on the default profile, and an `idle_retire: false`
  profile not being ended by the reaper.
