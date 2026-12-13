# #233 PR 1 — backend groundwork: typed last-tab error, launch-window check, cookie export/restore, SIGKILL reporting

**Issue:** #233 · **Design:** [../design/233-session-reclaim.md](../design/233-session-reclaim.md) ·
**Test plan:** [../test-plans/233-session-reclaim.md](../test-plans/233-session-reclaim.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Lay the backend groundwork the retirement needs, with no behaviour change:
the last-window refusal becomes a typed `LastTabError`, the backend can say
whether its launch window is still unused, it can export a profile's cookies
and restore them on the next launch, and `shutdown()` reports whether Chrome
had to be SIGKILLed. Nothing calls the cookie methods yet.

## Scope

- `browden/web_navigator/interface.py`:
  - add `LastTabError(ValueError)` (next to `TabNotFoundError`);
  - add abstract `unused_launch_window()`, `export_cookies()` and
    `restore_cookies_on_launch()` (`restore_cookies_on_launch(cookies,
    include_persistent)`);
  - `shutdown() -> bool` (True when Chrome exited without SIGKILL);
  - update the `close_tab` docstring (raises `LastTabError` if it is the last
    window).
- `browden/web_navigator/selenium_chrome/backend.py`:
  - `close_tab` raises `LastTabError` (`:1017-1018`; method at `:1006-1030`);
  - add `unused_launch_window()`: returns the unclaimed handle only if it still
    exists and shows a URL in `_UNUSED_WINDOW_URLS`;
  - `_terminate` (`:485-496`) returns whether it killed, logging a warning
    plus a counter when it does;
  - `_teardown` and `shutdown` pass that result through;
  - `export_cookies()`;
  - `restore_cookies_on_launch()`, applied in `_drv()` (`:760-784`) after
    attach, before `_unclaimed_window` is recorded as adoptable; filters out
    expired cookies first, falls back to one-by-one on a failed batch (rejects
    logged by name and domain, never value), and clears the pending jar only
    once applied.
- `browden/web_navigator/selenium_chrome/cdp.py`: `get_cookies(port)` and
  `set_cookies(port, cookies)` (`Storage.getCookies` / `Storage.setCookies`
  with no `browserContextId`, the default context), on the same `_Socket` as
  `create_browser_context` (`:89`).
- `browser_session_manager.py`: narrow `list_tabs`'s close `except` (`:253`) to
  `LastTabError` and `TabNotFoundError`, and log anything else at warning.
- No behaviour change: nothing calls the cookie methods yet.

## Tests

See the [test plan](../test-plans/233-session-reclaim.md) for what each asserts.

- `test/unit/web_navigator/selenium_chrome/test_backend.py`:
  - `test_last_window_close_raises_last_tab_error`;
  - `test_unused_launch_window_is_none_once_adopted_or_navigated`;
  - `test_terminate_reports_whether_it_had_to_kill`;
  - `test_restore_on_launch_runs_before_a_tab_is_handed_out` (fake driver and
    CDP);
  - `test_restore_skips_expired_cookies_and_logs_rejects_without_values`.
- `test/unit/mcp/test_gated_page_guard.py`: classify the three new methods as
  lifecycle.
- `FakeBackend.close_raises` users in `test_session.py` switch to
  `LastTabError`.
- e2e `test/e2e/test_session_reclaim.py`:
  - `test_sigterm_exits_chrome_cleanly`;
  - `test_without_the_restore_the_session_cookie_is_gone` (the control that
    pins Chrome's default);
  - `test_export_then_restore_on_launch_keeps_a_session_cookie`, at backend
    level.

## CHANGELOG `[Unreleased]`

Under `Changed`: "The backend's refusal to close a session's last window is now
a typed `LastTabError` (still a `ValueError`), and a Chrome that has to be
SIGKILLed at shutdown is now logged as a warning. Groundwork for #233."

## Depends on / blocks

- **Depends on:** nothing.
- **Blocks:** [PR 2](233-pr2-retire-primitive.md).
- **Cross-plan:** [#236 PR 3](236-pr3-config-launch-trigger.md) adds `sweep_storage` to the same `LIFECYCLE` set
  in `test/unit/mcp/test_gated_page_guard.py:24` that this PR extends. Each PR
  owns only its own names; whichever merges second rebases.

## Size

M, ~180 LOC + ~200 test.

## Done when

- `ruff check`, unit and e2e suites exit 0; `unit.yml` and `e2e.yml` green on
  this PR.
- The `test_backend.py` items above pass, and
  `test_closing_an_already_gone_tab_reports_it_gone_even_as_the_only_handle`
  still passes unchanged.
- `test_gated_page_guard.py` passes with `unused_launch_window`,
  `export_cookies` and `restore_cookies_on_launch` classified as lifecycle.
- The three e2e tests above pass (`test_sigterm_exits_chrome_cleanly`:
  `shutdown()` returns True, return code 0,
  `profile.exit_type == "SessionEnded"`).
- `test/e2e/test_list_tabs_h2.py::test_the_last_tab_cannot_be_closed_but_is_never_listed`
  still passes (update its error type if it asserts one).
- Gate atomicity non-regression: `test/unit/mcp/test_gate_races.py` and
  `test_gated_page_guard.py` pass, with no new backend content method.
- The CHANGELOG entry above is present.
