# Session reclaim — test plan and acceptance spec

**Issue:** #233 · **Design:** [../design/233-session-reclaim.md](../design/233-session-reclaim.md) ·
**Master plan:** [../README.md](../README.md) · **PRs:**
[PR 1](../prs/233-pr1-backend-groundwork.md),
[PR 2](../prs/233-pr2-retire-primitive.md),
[PR 3](../prs/233-pr3-idle-sweep-retires.md),
[PR 4](../prs/233-pr4-session-cap-reclaim.md)

Each item is tagged with the PR that delivers it, e.g. **[PR 2]**. Every box
must be ticked on the final merge commit of PR 4. Commands are run from the
repo root, as in `DEVELOPMENT_GUIDE.md`, and `.github/workflows/` runs the same
ones.

## Test approach

Unit tests fake only the external boundaries — the backend (driver), the clock,
and the reaper's sleep — as the existing suite does (`FakeBackend` /
`LiveCountBackend` in `test/unit/web_navigator/test_session.py:30-150`,
`:1128-1170`; `fake_clock` fixture). No private method of the manager, store or
server is stubbed or patched; tests observe retirement through public behaviour
(store membership via `sessions()`, `route()` raising `UnknownTabError`,
envelopes returned, backend calls recorded).

**Fake backend changes.**
- **[PR 1]** `FakeBackend.close_raises` users in `test_session.py` switch to
  `LastTabError`.
- **[PR 2]** `LiveCountBackend` gains the real backend's window rules:
  `close_tab` raises `LastTabError` when one window is left, `shutdown` sets
  `running = False` and empties `live`, `list_handles` on a stopped backend
  records a *launch* (so tests can assert the sweep never relaunches),
  `unused_launch_window()` returns `unclaimed` unless the test marked it
  navigated, and a `cookies` list models the browser's jar:
  - `export_cookies` returns it, or raises when `export_fails` is set;
  - `shutdown` returns `not self.killed`;
  - `restore_cookies_on_launch` records what a launch would set.

This fakes the backend at its interface (the driver and CDP boundary). It is
not a private method.

## Suites and lint (every PR)

- [ ] **[PR 1–4]** `uv run --extra dev ruff check .` exits 0.
- [ ] **[PR 1–4]** `uv run --extra dev pytest test/unit/ -q` exits 0 with no
      skips added by this work.
- [ ] **[PR 1–4]** `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q`
      exits 0.
- [ ] **[PR 1–4]** GitHub `unit.yml` and `e2e.yml` are green on each of the
      four PRs.
- [ ] There is no type checker in this repo (`pyproject.toml` has none
      configured), so none is required.

The commands stay spelled `uv run --extra dev …` (what CI runs); #235's
`scripts/builder/check.sh` and `e2e.sh` are equivalent wrappers, not a
replacement.

## Unit tests (named, with the behaviour each asserts)

### `test/unit/web_navigator/selenium_chrome/test_backend.py`

- [ ] **[PR 1]** `test_last_window_close_raises_last_tab_error`: closing the
      only window raises `LastTabError`, and `isinstance(e, ValueError)`.
- [ ] **[PR 1]** `test_unused_launch_window_is_none_once_adopted_or_navigated`:
      returns the launch handle while it is blank, and `None` after a plain
      `new_blank_tab` adopts it or after the window navigates away.
- [ ] **[PR 1]** `test_terminate_reports_whether_it_had_to_kill`: False when
      the fake process exits on SIGTERM; True, with a warning logged, when its
      `wait` raises `TimeoutExpired`. Uses a fake `Popen` with an injectable
      `wait` that raises `TimeoutExpired`: that is the subprocess boundary.
- [ ] **[PR 1]** `test_restore_on_launch_runs_before_a_tab_is_handed_out` (fake
      driver and CDP): the fake CDP `Storage.setCookies` call is recorded
      before the first `new_blank_tab` returns, and the pending jar is then
      empty.
- [ ] **[PR 1]** `test_restore_skips_expired_cookies_and_logs_rejects_without_values`:
      an expired cookie is not sent, and a cookie the fake CDP rejects is
      logged by name and domain, with no value in the log.
- [ ] **[PR 1]** `test_closing_an_already_gone_tab_reports_it_gone_even_as_the_only_handle`
      (the existing "already-gone tab reports gone even as the only handle"
      test, `:440-455`) still passes, unchanged.

### `test/unit/mcp/test_gated_page_guard.py`

- [ ] **[PR 1]** Passes with `unused_launch_window`, `export_cookies` and
      `restore_cookies_on_launch` classified as lifecycle (the `LIFECYCLE` set
      at `:24`). None of them returns page content to an agent: cookies stay
      in server memory. (#236 PR 3 adds `sweep_storage` to the same set;
      whichever merges second rebases.)

### `test/unit/web_navigator/test_session.py`

Close path:
- [ ] **[PR 2]** `test_close_tab_on_the_last_tab_retires_the_session`:
      `shutdown` is called once, the result has `session_ended is True`, every
      tracked handle is dropped (the registry is empty), and `on_retired` is
      called once.
- [ ] **[PR 2]** `test_close_tab_on_one_of_two_tabs_does_not_retire`: plain
      close, `session_ended is False`, no `shutdown`.
- [ ] **[PR 2]** `test_close_tab_next_to_the_unclaimed_launch_window_retires`:
      closing the only agent tab next to an unclaimed launch window retires
      (leak 5).
- [ ] **[PR 2]** `test_close_tab_with_a_human_window_left_does_not_retire`: an
      untracked, non-launch window blocks retirement; plain close.
- [ ] **[PR 2]** `test_a_request_queued_behind_retirement_gets_tab_gone_and_never_drives`:
      a request queued on the lock behind a retiring `close_tab` gets
      `tab_gone_envelope(id)`, and the backend records no call after
      `shutdown` (no relaunch).

Cancellation:
- [ ] **[PR 2]** `test_cancelled_close_tab_still_finishes_retirement`: the fake
      `shutdown` blocks on a `threading.Event`. Start `close_tab` on the last
      tab as a task, wait until `shutdown` is entered, then cancel the task,
      which raises `CancelledError`. While `shutdown` is still blocked, a
      queued `select_tab` gets the tab-gone envelope and the backend records no
      new driver call. Release the event and await `wait_retired()`. Then the
      teardown has completed, `on_retired` has fired exactly once and
      `retired` is True.
- [ ] **[PR 2]** `test_retirement_flag_is_set_before_teardown_starts`: with
      `shutdown` blocked, `session.retired` is already True and a waiter that
      takes the lock refuses. This pins the fix for the
      lock-released-under-teardown window.
- [ ] **[PR 2]** `test_finish_retirement_is_idempotent`: after a completed
      retirement, a second lookup through the store's backstop does not call
      `on_retired` again and does not raise; the second call is a no-op.

Cookies:
- [ ] **[PR 2]** `test_retirement_snapshots_cookies_before_shutdown`: a
      retirement calls `export_cookies` in the deciding hold, before
      `shutdown` (recorded call order is `export_cookies`, then `shutdown`).
      The store's jar for that digest holds the snapshot, and the next
      manager's backend receives it through `restore_cookies_on_launch` before
      its first `new_blank_tab`.
- [ ] **[PR 2]** `test_clean_exit_restores_only_session_cookies`: with a clean
      exit only the session cookies are queued.
- [ ] **[PR 2]** `test_killed_exit_restores_persistent_cookies_too`: with
      `killed = True` the persistent ones are queued too.
- [ ] **[PR 2]** `test_close_tab_keeps_the_session_when_cookie_export_fails`:
      `export_cookies` fails on the `close_tab` path; the tab stays open and
      the result is an error envelope that names the failed cookie save.
- [ ] **[PR 3]** `test_sweep_does_not_retire_when_cookie_export_fails`:
      `export_cookies` fails on the sweep path; no retirement, no `shutdown`,
      the tab stays tracked, and the next tick retries.

Sweep path:
- [ ] **[PR 3]** `test_sweep_retires_a_session_whose_last_tab_is_idle`: sweep,
      one idle tab, default `idle_retirable` (True): retires. Replaces
      `test_sweep_idle_swallows_close_errors` (`:720-733`), whose assertion
      ("still dropped from tracking") encodes the bug. Parametrized over the
      default profile path, a configured profile and a runtime profile, and
      all three retire.
- [ ] **[PR 3]** `test_sweep_keeps_an_opted_out_last_tab_tracked`: with
      `idle_retire: false` and one idle tab, the tab is not closed, the session
      is not retired, and the handle is still in `tracked_ids()`.
- [ ] **[PR 3]** `test_sweep_does_not_retire_with_a_human_window_open`: one
      idle tab plus an untracked, non-launch window: no retirement.
- [ ] **[PR 3]** `test_sweep_does_not_retire_when_the_launch_window_was_navigated`:
      one idle tab plus the launch window that a human has navigated: no
      retirement.
- [ ] **[PR 3]** `test_sweep_never_relaunches_a_stopped_browser`: with
      `running = False` there is no `list_handles` call and no launch, tracked
      handles are dropped, and the session is retired (unless the profile
      opted out).
- [ ] **[PR 3]** `test_sweep_keeps_a_tab_whose_close_failed_for_another_reason`:
      `close_tab` raises a non-`TabNotFoundError` error; the handle stays
      tracked.
- [ ] **[PR 3]** `test_reaper_exits_after_retiring_its_session`: a reaper tick
      that retires; the reaper task finishes on its own (`done()`, not
      `cancelled()`), and no further sweep/tick runs.
- [ ] **[PR 3]** `test_retirement_shutdown_runs_off_the_loop`: a retirement
      whose fake `shutdown` blocks on an event does not stall a concurrent
      coroutine on another session.

Tab cap:
- [ ] **[PR 3]** `test_tab_cap_reclaim_at_one_retires_the_session`: tab-cap
      reclaim at `max_tabs=1` with an idle tab on a retirable profile:
      `new_blank_tab` raises `SessionEndedError` (the server retries — see
      `test_new_blank_tab_retries_once_on_session_ended`). *Tagging note: the
      development plan lists this test under no PR; PR 3 is the first PR in
      which the sweep retires, so it lands there.*

Whole file:
- [ ] **[PR 1–4]** Every existing test in the file still passes, except the
      one replaced above (in PR 3).

### `test/unit/mcp/test_server.py`

Store and tools, real store, fake backend via the existing seams.

- [ ] **[PR 2]** `test_close_tab_of_the_last_tab_evicts_the_session`: the store
      entry is gone, `list_profiles` omits that runtime profile, and `route()`
      on the old id yields the unknown-id envelope.
- [ ] **[PR 2]** `test_cancelled_close_tab_then_new_blank_tab_gets_a_fresh_session`:
      the cross-check gap, end to end through the server's tool functions. The
      fake backend's `shutdown` blocks on an event. Cancel
      `close_tab(<last tab>)` mid-teardown, then call
      `new_blank_tab(profile_dir=<same>)` while `shutdown` is still blocked.
      That call does not return early and does not construct a new backend
      driver session yet. Release the event. Then `new_blank_tab` returns a tab
      id, `_store.sessions()` holds a manager that `is not` the old one, the
      old manager is absent, and only the new backend recorded a launch.
- [ ] **[PR 2]** `test_store_never_returns_a_retired_manager`: covers `route`,
      `sessions` and `get_or_create_session`. `route()` on a retired manager's
      id gives the unknown-id envelope, and `sessions()` excludes it, even
      before its done-callback has run.
- [ ] **[PR 2]** `test_evict_of_a_superseded_manager_is_a_noop`: `_evict` of a
      manager that is no longer the store's entry for that digest is a no-op
      (the profile was re-opened in between).
- [ ] **[PR 2]** `test_new_blank_tab_retries_once_on_session_ended`: returns a
      tab from a fresh session.
- [ ] **[PR 2]** `test_cookie_jar_outlives_eviction_and_reaches_the_next_session`:
      retire, then `new_blank_tab` on the same profile; the next manager's
      backend receives the jar, and the store's jar is then cleared.
- [ ] **[PR 3]** `test_idle_retirable_follows_the_live_allowlist`: setting
      `idle_retire: false` on a profile stops it being retired on the next
      tick, and removing the key makes it retirable again.
- [ ] **[PR 4]** `test_session_cap_reclaims_idle_sessions_and_retries`: two
      idle sessions at a cap of 2; a third profile's `new_blank_tab` succeeds
      after the reclaim and the store holds the new one.
- [ ] **[PR 4]** `test_session_cap_still_refuses_when_every_session_is_in_use`:
      with both sessions in use, it fails with today's message,
      `Cannot start a new browser session (limit of 2 reached)`.

### `test/unit/configs/` (schema tests)

- [ ] **[PR 3]** `test_profiles_idle_retire_accepts_only_booleans`:
      `true`/`false` load, `idle_retire: "no"` is a config error, and a missing
      key means true.

## e2e tests (real headless Chrome)

Only what a fake cannot show — per
`docs/e2e-test-reconciliation-and-review-rules.md`.

- [ ] **[PR 1]** `test/e2e/test_session_reclaim.py::test_sigterm_exits_chrome_cleanly`:
      after `shutdown()`, the return value is True (no SIGKILL), the process
      return code is 0, and `Default/Preferences` has
      `profile.exit_type == "SessionEnded"`.
- [ ] **[PR 1]** `test/e2e/test_session_reclaim.py::test_without_the_restore_the_session_cookie_is_gone`:
      the control. Shut the backend down directly with no jar (a plain
      `shutdown()`) and relaunch. `persist` is present and `sess` is absent.
      This pins Chrome's default, so a future Chrome that starts restoring
      session cookies by itself is noticed, not silently relied on. If this
      starts failing, Chrome's default changed: re-examine the design, don't
      delete the test.
- [ ] **[PR 1]** `test/e2e/test_session_reclaim.py::test_export_then_restore_on_launch_keeps_a_session_cookie`,
      at backend level.
- [ ] **[PR 2]** `test/e2e/test_session_reclaim.py::test_close_tab_on_last_tab_ends_the_chrome_process`:
      the #233 repro through the real MCP server (`mcp_server_low_caps`):
      `new_blank_tab(profile_dir=<tmp>)`, `close_tab` returns
      `session_ended: true`, and within 15 s no process has
      `--user-data-dir=<that tmp profile>` in its argv (its PID no longer
      exists). The profile's `SingletonLock` is released, i.e. not a symlink:
      check with `os.path.lexists` / `os.readlink`, not `exists()`, which is
      False for a live lock too (see #236's Problem 3).
- [ ] **[PR 2]** `test/e2e/test_session_reclaim.py::test_a_retired_profile_frees_a_session_slot`:
      under `mcp_server_low_caps` (2 sessions), open A and B, close B's last
      tab, and a new profile C then succeeds (a third distinct profile fits
      under the 2-session cap).
- [ ] **[PR 2]** `test/e2e/test_session_reclaim.py::test_cookies_survive_close_tab_retirement_and_relaunch`:
      the same check as the idle-retirement cookie test, through the MCP server
      and `close_tab`.
- [ ] **[PR 3]** `test/e2e/test_idle_reaper.py::test_reaper_retires_an_idle_session_and_never_relaunches_it`:
      a manager over a real Chrome with one tab, clock advanced past the TTL;
      the live reaper tick retires it — the Chrome PID exits and `on_retired`
      fired — and two further ticks launch no Chrome for that profile (leak 4,
      which only a real `_drv()` demonstrates).
- [ ] **[PR 3]** `test/e2e/test_session_reclaim.py::test_cookies_survive_idle_retirement_and_relaunch`
      (real Chrome, local HTTP page): set a persistent cookie (`Max-Age=86400`)
      and a session cookie, and **immediately** (no sleep) retire through a
      reaper tick with the clock advanced. Then `new_blank_tab` on the same
      profile and navigate to the same origin. Both cookies are present with
      their original values, and the persistent cookie's expiry is unchanged.
      This is the cookie-set-just-before-retirement case #236 asked for. It
      fails if the exit stops flushing or the restore stops running.
- [ ] **[PR 3]** `test/e2e/test_session_reclaim.py::test_retirement_leaves_the_profile_prefs_alone`:
      `session.restore_on_startup` is absent from `Default/Preferences` after a
      retirement and relaunch (option G was not used).
- [ ] **[PR 4]** `test/e2e/test_tab_cap_reclaim.py::test_cap_of_one_reclaims_by_retiring_the_session`:
      `max_tabs=1`, one idle tab — today stuck; after the change the
      server-level retry opens a tab in a fresh Chrome.
- [ ] **[PR 4]** `test/e2e/test_resource_caps.py::test_the_session_cap_reclaims_an_ended_profile`.
- [ ] **[PR 1–4]** `test/e2e/test_list_tabs_h2.py::test_the_last_tab_cannot_be_closed_but_is_never_listed`
      (`:67-80`) still passes as is: the H2 last tab is kept and stays tracked.
      Update its error type if it asserts one (PR 1 narrows `list_tabs`'s
      close `except`).

## Benchmark (manual, owned by #234)

- [ ] **[after PR 4; #234 PR 3]** After this plan merges, #234 re-runs
      `perf_benchmark/mem_profile.py` and expects `browsers = 0` at `settle`
      and zero refused closes
      ([234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md),
      "After #233 merges"). A non-zero result there is a finding against this
      change.

## Live-server behavioural checks (after deploy)

Run these through the browden MCP tools against the deployed service, with a
throwaway `/tmp` profile. Let `PID=$(systemctl --user show -p MainPID --value
browden.service)`.

- [ ] **[PR 2]** **Baseline.** Record `ls /proc/$PID/fd | wc -l` and
      `ps --ppid $PID --no-headers | wc -l`.
- [ ] **[PR 2]** **#233 repro.** Run
      `new_blank_tab(profile_dir="/tmp/reclaim-probe")`, then
      `close_tab(<that id>)`. The result contains `"session_ended": true`.
      Within 15 s:
  - `pgrep -fc -- '--user-data-dir=/tmp/reclaim-probe'` prints `0`;
  - the FD count and the child count are back to baseline (within ±1 FD for
    pooled connections);
  - `list_profiles` has no `/tmp/reclaim-probe` entry.
- [ ] **[PR 2]** **Reuse.** `new_blank_tab(profile_dir="/tmp/reclaim-probe")`
      again returns an id, and a fresh Chrome for that profile appears.
- [ ] **[PR 2]** **Old id.** Any tool call with the pre-close id returns the
      tab-gone or the unknown-id envelope. It never returns a stack trace, and
      no extra Chrome is launched.
- [ ] **[PR 4]** **Session cap.** With `infra.max_browser_sessions: 2` in a
      test allowlist, open and then close the last tab of 5 distinct `/tmp`
      profiles in sequence. Every `new_blank_tab` succeeds.
- [ ] **[after PR 4; #234 PR 3]** **Benchmark.** #234's re-run of
      `perf_benchmark/mem_profile.py` shows `browsers = 0` at `settle` and zero
      refused closes.
- [ ] **[PR 2 + PR 3]** **Cookies on the real headful service.** On a
      configured test profile, log into a site that uses a session cookie, or
      have a local page set one persistent cookie and one session cookie. Then
      `close_tab` the last tab; `session_ended` is true. Call `new_blank_tab`
      on the same profile and navigate back: the site is still logged in, and
      both cookies are present. (PR 2.) Repeat with a temporary
      `infra.reap_interval_seconds` of 60 and the tab left idle past
      `IDLE_TTL_SECONDS`, so that the reaper does the retirement. (PR 3.) The
      server log shows the cookie snapshot count and no `SIGKILL` warning.
      This is the headful re-check the design's risk 3 calls for (the measured
      facts and CI are headless).
- [ ] **[PR 3]** **Default profile retires and comes back.** With no human
      window open, leave the default profile idle past the TTL plus one reap
      interval. `pgrep -fc -- '--user-data-dir=<default profile path>'` prints
      `0`. The next `new_blank_tab` brings a visible window back, still signed
      in to a site that was logged in before.
- [ ] **[PR 3]** **Human-window guard on the default profile.** Repeat the
      previous check with a window opened by hand in that Chrome. After the
      same wait, Chrome is still running and the hand-opened window is
      untouched.

## Non-regression

- [ ] **[PR 3]** A profile with `idle_retire: false` is **not** ended by the
      reaper. Leave its tab idle for more than an hour plus one reap interval.
      It is still running, and the tab is still listed by `list_tabs`.
- [ ] **[PR 2]** Closing a non-last tab returns `session_ended: false`, and the
      other tabs keep working.
- [ ] **[PR 3]** The Chrome-update and WebGL restarts still keep the manager in
      the store (`test_reaper_restarts_an_updated_chrome_and_forgets_its_tabs`
      and the `*webgl*` tests in `test_session.py` pass unchanged).
- [ ] **[PR 2]** Incognito: `test/e2e/test_incognito_tabs.py` passes. Closing
      the last incognito tab next to a plain tab still disposes only the
      context.
- [ ] **[PR 1]** Gate atomicity: `test/unit/mcp/test_gate_races.py` and
      `test_gated_page_guard.py` pass, with no new backend content method.
- [ ] **[PR 2]** `test/e2e/test_sigterm_reaps_chrome.py` passes: exit still
      reaps every remaining session.

## Docs

- [ ] **[PR 4]** The design doc
      ([../design/233-session-reclaim.md](../design/233-session-reclaim.md))
      says **Status:** implemented and has an "Invariants for new code"
      section.
- [ ] **[PR 2]** The `README.md` `close_tab` row says that closing the last tab
      ends the session and mentions `session_ended`.
- [ ] **[PR 2]** The `close_tab` tool docstring in `server.py` says the same
      thing.
- [ ] **[PR 1–4]** `CHANGELOG.md` `[Unreleased]` has the entries listed in the
      PR docs: one each for PR 1 and PR 4, two each for PR 2 and PR 3. The PR 3
      entry says that every profile, the default one included, is idle-retired
      with its cookies preserved.
- [ ] **[PR 3]** `README.md` and the sample allowlist comments document
      `profiles.<dir>.idle_retire`.
- [ ] **[PR 4, or whichever PR changes the mechanism]** The design doc's
      "Cookies across a retirement" section matches what shipped. If the final
      mechanism differs (for example `Browser.close` was added because SIGKILL
      showed up), it is updated in the same PR.
- [ ] **[PR 2–4]** `test/e2e/README.md` has rows for `test_session_reclaim.py`
      (PR 2) and the updated `test_idle_reaper.py` (PR 3),
      `test_tab_cap_reclaim.py` and `test_resource_caps.py` (PR 4).
- [ ] **[by PR 4's merge; an issue, not code]** A separate issue has been
      filed for `_run_driver` releasing the lock on cancel while its thread
      still drives (out of scope here, see "Cancellation" in the design doc).
