# #233 PR 2 — the retire primitive, `close_tab` ends a session, store eviction, cancellation safety

**Issue:** #233 · **Design:** [../design/233-session-reclaim.md](../design/233-session-reclaim.md) ·
**Test plan:** [../test-plans/233-session-reclaim.md](../test-plans/233-session-reclaim.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Add the session-level **retire** primitive and its first trigger: `close_tab`
on a session's last tab (or its last agent tab next to an unused launch window)
ends the session, its Chrome and chromedriver exit, the store evicts it, and
its cookies (session cookies included) are carried to the next Chrome for that
profile. A retirement finishes even if the requesting call is cancelled, and a
retired manager never drives again.

## Scope

- `browden/mcp/validator/errors.py`: add `SessionEndedError` (not a
  `RuntimeError` subclass, so `new_blank_tab`'s `except RuntimeError` cannot
  swallow it before the retry).
- `browser_session_manager.py`:
  - the constructor takes `on_retired`;
  - `_retired` and `retired`, `_begin_retirement`, `_retire_in_hold`,
    idempotent `_finish_retirement`, `wait_retired`;
  - `_driver_lock` refuses once retired (raises `SessionEndedError`, releasing
    first);
  - `close_tab` decides between close and retire in one read-only hold that
    also takes the cookie snapshot (an export failure keeps the tab and
    returns an error);
  - `save_cookie_jar` wiring (`Callable[[list, bool], None]`, store-provided;
    `_begin_retirement` hands the snapshot to it before `_retired` is set; the
    SIGKILL flag from `shutdown()` later upgrades the jar to "restore
    persistent too");
  - the module docstring.
- `browser_session_store.py`:
  - `_evict` (identity-guarded on `(digest, session)`);
  - `_cookie_jars`, which outlives eviction and is handed to the next
    manager's backend;
  - the retired-manager checks in `get_or_create_session`, `route` and
    `sessions`;
  - `on_retired` wiring.
- `server.py`:
  - `close_tab` returns `session_ended` and `profile_dir`, with an updated
    docstring (cookies are kept across the restart);
  - `_tool` maps `SessionEndedError` to `tab_gone_envelope(id)`;
  - `new_blank_tab` catches `SessionEndedError`, awaits `wait_retired()`, and
    retries once.
- `README.md`: the `close_tab` row (`:211`).

## Tests

See the [test plan](../test-plans/233-session-reclaim.md) for what each asserts.

- `test/unit/web_navigator/test_session.py`:
  - the `close_tab` cases (`test_close_tab_on_the_last_tab_retires_the_session`,
    `test_close_tab_on_one_of_two_tabs_does_not_retire`,
    `test_close_tab_next_to_the_unclaimed_launch_window_retires`,
    `test_close_tab_with_a_human_window_left_does_not_retire`);
  - the queued-request refusal
    (`test_a_request_queued_behind_retirement_gets_tab_gone_and_never_drives`);
  - `test_cancelled_close_tab_still_finishes_retirement`;
  - `test_retirement_flag_is_set_before_teardown_starts`;
  - `test_finish_retirement_is_idempotent`;
  - `LiveCountBackend` gains the window rules.
- `test/unit/mcp/test_server.py`:
  - `test_cancelled_close_tab_then_new_blank_tab_gets_a_fresh_session`;
  - `test_store_never_returns_a_retired_manager`;
  - the store-eviction and `route` cases
    (`test_close_tab_of_the_last_tab_evicts_the_session`);
  - the identity-guarded `_evict` case
    (`test_evict_of_a_superseded_manager_is_a_noop`);
  - the `new_blank_tab` `SessionEndedError` retry
    (`test_new_blank_tab_retries_once_on_session_ended`).
- New e2e `test/e2e/test_session_reclaim.py`:
  `test_close_tab_on_last_tab_ends_the_chrome_process`,
  `test_a_retired_profile_frees_a_session_slot` and
  `test_cookies_survive_close_tab_retirement_and_relaunch` (through the
  server).
- Unit: the cookie-jar cases (snapshot before `shutdown`, jar outlives
  eviction, session-only vs. kill-upgraded restore set, `close_tab` export
  failure): `test_retirement_snapshots_cookies_before_shutdown`,
  `test_cookie_jar_outlives_eviction_and_reaches_the_next_session`,
  `test_clean_exit_restores_only_session_cookies`,
  `test_killed_exit_restores_persistent_cookies_too`,
  `test_close_tab_keeps_the_session_when_cookie_export_fails`.
- The `test/e2e/README.md` row.

## CHANGELOG `[Unreleased]`

- Under `Fixed`: "`close_tab` on a session's last tab now ends the session:
  its Chrome and chromedriver exit and the profile stops counting against
  `infra.max_browser_sessions`. The profile's cookies, session cookies
  included, are carried over to the next Chrome browden starts for it.
  Before, it was refused with `Cannot close the last tab`, and the session
  lived until the server restarted (#233)."
- Under `Changed`: "`close_tab` returns `session_ended` (always present) and
  `profile_dir`."

## Depends on / blocks

- **Depends on:** [PR 1](233-pr1-backend-groundwork.md), and
  [#234 PR 1](234-pr1-honest-teardown.md) (baseline: the benchmark close-phase checks, so a pre-fix baseline run
  exists).
- **Blocks:** [PR 3](233-pr3-idle-sweep-retires.md);
  [#236 PR 4](236-pr4-post-session-trigger.md) (the
  end-of-session hook, `sweep_storage()` after `shutdown()` in
  `_retire_in_hold`, needs this PR to exist).
- `browsers = 0` at `settle` in #234's benchmark is expected from this PR on.

## Size

L, ~250 LOC + ~400 test.

## Done when

- `ruff check`, unit and e2e suites exit 0; `unit.yml` and `e2e.yml` green on
  this PR.
- Every test listed above passes; `test_session.py` and `test_server.py`
  items as specified in the test plan.
- e2e: `close_tab` returns `session_ended: true` and within 15 s no process has
  `--user-data-dir=<that tmp profile>` in its argv, and the `SingletonLock` is
  not a symlink (`os.path.lexists` / `os.readlink`, not `exists()`); under
  `mcp_server_low_caps` a retired profile frees a session slot; cookies
  survive a `close_tab` retirement and relaunch.
- Non-regression: closing a non-last tab returns `session_ended: false` and the
  other tabs keep working; `test/e2e/test_incognito_tabs.py` passes (closing
  the last incognito tab next to a plain tab still disposes only the context);
  `test/e2e/test_sigterm_reaps_chrome.py` passes.
- Docs: the `README.md` `close_tab` row and the `close_tab` docstring in
  `server.py` say closing the last tab ends the session and mention
  `session_ended`; `test/e2e/README.md` has a row for `test_session_reclaim.py`;
  both CHANGELOG entries above are present.
- After deploy (live checks, re-run at the end of PR 4): the #233 repro, reuse
  and old-id checks, and the `close_tab` half of the headful cookie check.
