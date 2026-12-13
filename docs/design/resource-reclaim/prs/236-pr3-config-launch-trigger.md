# #236 PR 3: config key, launch-time trigger, docs, e2e

**Issue:** #236 (per-profile storage sweep) · **Design:**
[../design/236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)
· **Test plan:**
[../test-plans/236-profile-storage-sweep.md](../test-plans/236-profile-storage-sweep.md)
· **Master plan:** [../README.md](../README.md)

## Goal

The user-visible PR: add the `profiles.<dir>.storage_sweep` config key, carry it
to the backend as a getter, and sweep before every launch of that profile's
Chrome. Also adds the public `sweep_storage()` that #233's retirement will call
in PR 4. Implementation steps 2, 3, 5, 6 and 8 of the design.

## Scope

- `schema.py`:
  - add `_check_storage_sweep`;
  - add a `storage_sweep` branch in `_check_profiles` (`:459-474`);
  - add a named refusal in `_check_section` (`:477-513`) ("only allowed inside
    a profiles entry", the way it refuses `allow_all`);
  - document the key in the module docstring shape block (`:47-51`).
- `runtime_configuration.py`: `_storage_sweeps` and `storage_sweep_for`,
  canonicalized like `access_rules_for` (`runtime_configuration.py:147-173`,
  its unusable-path fallback means None here).
- `backend.py`:
  - a `storage_sweep` getter parameter on `SeleniumChromeBackend.__init__`
    (default `lambda: None`);
  - `_launch_chrome` takes `profile_lock` and calls `sweep` before
    `_clear_stale_singletons`, inside `try/except Exception`; order under the
    lock: sweep (if configured) → `_clear_stale_singletons` → `Popen` →
    `_wait_for_devtools`;
  - a public `sweep_storage()`.
- `interface.py`: `WebNavigatorBackend.sweep_storage()` with a no-op default.
- `server.py:_backend_for` (`:210-222`): wire the getter,
  `storage_sweep=lambda: _refresher.runtime_configuration.storage_sweep_for(path)`.
- `test/unit/mcp/test_gated_page_guard.py`: add `sweep_storage` to
  `LIFECYCLE`.
- Schema and docs:
  - The new `storage_sweep` key.
  - In README "Scoping rules to a profile" (`README.md:509-560`), a
    `storage_sweep` subsection: shape, hard limits, when it runs, the log line,
    and the IndexedDB caveat from Risks.
  - A commented example in `configs/samples/profile_scoped_rules.yaml`.
  - A `test/e2e/README.md` table row for `test_profile_storage_sweep.py`.
  - The design doc's **Status** becomes "implemented (launch trigger);
    post-session trigger pending #233".

## Tests

All in the [test plan](../test-plans/236-profile-storage-sweep.md):

- `test_backend.py`: `test_launch_sweeps_before_spawn`,
  `test_launch_checks_lock_before_clearing_singletons`,
  `test_launch_skips_sweep_when_lock_live_and_still_launches`,
  `test_launch_proceeds_when_sweep_fails`, `test_relaunch_sweeps_again`,
  `test_launch_without_storage_sweep_config_sweeps_nothing`,
  `test_launch_waits_for_profile_lock`,
  `test_sweep_storage_refuses_while_driver_alive`,
  `test_sweep_storage_sweeps_after_shutdown`.
- `test/unit/configs/test_loader.py`: `test_storage_sweep_top_level_refused`,
  `test_storage_sweep_unknown_key_refused`,
  `test_storage_sweep_rejects_non_hostname`,
  `test_storage_sweep_chrome_caches_must_be_bool`,
  `test_storage_sweep_empty_spec_refused`,
  `test_storage_sweep_empty_blob_list_refused`.
- `test/unit/mcp/validator/test_storage_sweep_config.py`:
  `test_storage_sweep_for_matches_tilde_key`,
  `test_storage_sweep_for_unlisted_profile_is_none`,
  `test_storage_sweep_does_not_change_access_rules`.
- The e2e file `test/e2e/test_profile_storage_sweep.py`:
  `test_relaunch_sweeps_caches_and_configured_blob_keeps_login`,
  `test_profile_without_storage_sweep_is_untouched`.

## CHANGELOG `[Unreleased]`

Under `### Added`:

> **`profiles.<dir>.storage_sweep`: reclaim a profile's Chrome caches and named
> sites' IndexedDB blobs while its Chrome is stopped.**

The entry then:

- says that it runs before every launch of that profile's Chrome, never while
  one is running (browden's own or another);
- lists the hard limits: cookies, logins, Local/Session Storage, Preferences
  and IndexedDB `.leveldb` are never removed, and neither is anything outside
  the profile;
- gives the log line, and notes that a profile without the key is never
  touched.

## Depends on / blocks

- **Depends on:** [236-pr2-sweep-engine.md](236-pr2-sweep-engine.md).
  - Rebase onto #233 PR 1
    ([233-pr1-backend-groundwork.md](233-pr1-backend-groundwork.md)) if it
    merged first: both edit `interface.py`, `test_gated_page_guard.py`
    `LIFECYCLE` (this PR adds only `sweep_storage`; #233 PR 1 adds
    `unused_launch_window`, `export_cookies` and `restore_cookies_on_launch`) and `backend.py`.
  - #234 (perf-benchmark teardown,
    [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md))
    is not a dependency. Once it lands, `perf_benchmark/mem_profile.py` can
    measure launch latency with a configured sweep, which is optional evidence
    for option E.
  - #235 (scripting the guides, uv editable sweep,
    [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md))
    is unrelated. It is a different cache (`uv`'s) and different files
    (`scripts/builder/uv_editable_sweep.py`; browden has no
    `scripts/dev-worktree.sh`), with no shared code. Don't merge the two
    concepts. Its PR 5 ([#235 PR 5](235-pr5-operator-maintainer-scripts.md)) rewrites `README.md:507`, the line just
    above this PR's README section, so whichever lands second rebases.
- **Blocks:** [236-pr4-post-session-trigger.md](236-pr4-post-session-trigger.md);
  the operator's live check (run after this PR deploys, recorded as a comment
  on this PR).

## Size

M to L, about 150 lines of code, 250 lines of unit tests, 150 lines of e2e, and
60 lines of docs.

## Done when

- [ ] Every test listed above passes.
- [ ] `test/unit/configs/test_sample_configs_load.py` passes with the new
      commented example in `profile_scoped_rules.yaml`.
- [ ] `test/unit/mcp/test_gated_page_guard.py` passes with `sweep_storage` in
      `LIFECYCLE`.
- [ ] Suites and lint: `uv run --extra dev pytest test/unit/ -q` (CI
      `unit.yml` on Linux, macOS, Windows), `uv run --extra dev ruff check .`,
      `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` (`e2e.yml`
      green). No type checker is added.
- [ ] Log line: a sweep that ran, a refused sweep, and a removal error each log
      as the test plan's "Log line" section specifies.
- [ ] Non-regression: a profile without `storage_sweep`, including the default
      profile, logs no `storage sweep` line on launch and its tree is unchanged;
      configs without the key load as before (`test_sample_configs_load.py`,
      `test/e2e/test_sample_configs_boot.py`); `list_profiles` output is
      unchanged (`test/unit/mcp/test_server.py`);
      `test/e2e/test_navigate_latency_budget.py` and
      `test/e2e/test_incognito_tabs.py` pass.
- [ ] Docs present: the README `storage_sweep` subsection (shape, hard limits,
      when it runs, log line, IndexedDB caveat); the `schema.py` module
      docstring lists `storage_sweep` under `profiles`; the commented example in
      `configs/samples/profile_scoped_rules.yaml`; the `test/e2e/README.md` row;
      the design doc's Status reads "implemented (launch trigger)".
- [ ] The CHANGELOG `[Unreleased]` Added entry above is present.
- [ ] After deploy, the operator's live check (test plan, "Live check") is
      recorded as a comment on this PR. #236 stays open until it is.
