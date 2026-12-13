# Test plan and acceptance spec: per-profile storage sweep (#236)

**Design:** [../design/236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)
· **Master plan:** [../README.md](../README.md)
· **PRs:** [PR 1](../prs/236-pr1-lock-aware-singletons.md),
[PR 2](../prs/236-pr2-sweep-engine.md),
[PR 3](../prs/236-pr3-config-launch-trigger.md),
[PR 4](../prs/236-pr4-post-session-trigger.md)

Everything below must hold before #236 closes. Commands run from the repository
root. Each item is tagged with the PR that delivers it: **[PR 1]**, **[PR 2]**,
**[PR 3]**, **[PR 4]**, **[all]** (holds after every PR), or **[operator]**.

## Test approach

Unit tests fake only external boundaries: the filesystem is a real `tmp_path`
tree, and the Chrome launch uses the existing `FakeChromeOS`
(`test/unit/web_navigator/selenium_chrome/test_backend.py:38-80`, which fakes
`Popen`, `urlopen` and the port and runs `_launch_chrome` for real) plus the
`mock_webdriver` fixture. PIDs are real. No private method is stubbed.

**The fake-profile fixture** (`test_profile_storage.py`) builds a fake profile
containing `Cookies`, `Cookies-journal`, `Network/Cookies`,
`Network/Cookies-journal`, `Network/TransportSecurity`, `Login Data`,
`Sessions/Session_13300000000000000`, `Sessions/Tabs_...`, `Current Session`,
`Last Session`, `Secure Preferences`, `Local Storage/leveldb/000003.log`,
`Session Storage/...`, `Preferences`,
`Default/IndexedDB/https_www.tiktok.com_0.indexeddb.leveldb/...`,
`..._0.indexeddb.blob/1/00/a`, `https_www.youtube.com_0.indexeddb.blob/...`, and
each cache dir with files. A helper snapshots `{relpath: sha256}` of everything
outside the swept set.

Every test runs on a `tmp_path` fake profile, never a real one. Symlink,
`os.kill` and `chmod` tests are skipped on Windows (`unit.yml` runs Linux, macOS
and Windows).

## Suites and lint [all]

- [ ] `uv run --extra dev pytest test/unit/ -q` passes. In CI, `unit.yml`
      passes on Linux, macOS and Windows.
- [ ] `uv run --extra dev ruff check .` is clean.
- [ ] `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` passes, and
      `e2e.yml` is green.
- [ ] There is no type checker to run: the repo configures none (`pyproject.toml`
      dev extras are pytest, pytest-asyncio, ruff and psutil). Annotations
      follow the surrounding style. Don't add a checker in this work.

## Unit tests

### `test/unit/web_navigator/selenium_chrome/test_profile_storage.py`

The file is new. The `test_profile_in_use_*` tests come from PR 1; the
`test_sweep_*` tests come from PR 2.

- [ ] **[PR 1]** `test_profile_in_use_live_lock_refuses`: `SingletonLock` is a
      symlink to `f"{socket.gethostname()}-{os.getpid()}"` (a live PID: the
      test's own). It returns a reason, and `sweep` removes nothing.
- [ ] **[PR 1]** `test_profile_in_use_stale_lock_allows`: the lock names the PID
      of a reaped `subprocess.Popen` (`["true"]`, dead). It returns None, and
      `sweep` removes the configured targets.
- [ ] **[PR 1]** `test_profile_in_use_foreign_host_refuses`: a lock naming
      `other-host-1` refuses, even with a dead PID.
- [ ] **[PR 1]** `test_profile_in_use_regular_file_lock_refuses`: a lock that is
      a regular file, not a symlink, refuses.
- [ ] **[PR 1]** `test_profile_in_use_unparseable_target_refuses`: a lock
      pointing at `garbage` refuses.
- [ ] **[PR 1]** `test_profile_in_use_absent_lock_allows`: with no lock, it
      returns None.
- [ ] **[PR 2]** `test_sweep_removes_exactly_configured_targets`: with
      `chrome_caches=True` and hosts `("www.tiktok.com",)`, the four cache dirs
      and `https_www.tiktok.com_0.indexeddb.blob` are gone, and nothing else
      under the profile changed (the snapshot of everything else is
      byte-for-byte equal, the YouTube blob dir and the TikTok `.leveldb`
      included).
- [ ] **[PR 2]** `test_sweep_never_touches_login_state`: a `{relpath: sha256}`
      snapshot of these paths is equal before and after a sweep with every
      switch on: `Cookies`, `Cookies-journal`, `Network/**` (explicitly
      including `Network/Cookies` and `Network/Cookies-journal`), `Login Data`,
      `Local Storage/**`, `Session Storage/**`, `Sessions/**`,
      `Current Session`, `Last Session`, `Preferences`, `Secure Preferences`
      and `https_www.tiktok.com_0.indexeddb.leveldb/**`.
- [ ] **[PR 2]** `test_protected_paths_are_disjoint_from_sweep_targets`: for
      every entry in `CHROME_CACHE_DIRS` and for `INDEXEDDB_BLOB_TEMPLATE`
      (filled in with a sample host), no component of the path is in
      `PROTECTED_NAMES`, and no protected path is an ancestor or a descendant
      of the target. In particular, nothing lies under `Default/Network/` or
      `Default/Sessions/`. Adding such a target later fails CI.
- [ ] **[PR 2]** `test_sweep_refuses_target_containing_protected_name`: a file
      named `Cookies` planted inside `Default/Cache/Cache_Data/`. The whole
      `Cache_Data` target is refused and logged and is byte-identical
      afterwards. The other targets are still swept.
- [ ] **[PR 2]** `test_sweep_leaves_unconfigured_host_blob_dir`:
      `https_www.youtube.com_0.indexeddb.blob` and
      `http_www.tiktok.com_0.indexeddb.blob` are byte-identical after a sweep
      that names only `www.tiktok.com`.
- [ ] **[PR 2]** `test_sweep_without_spec_removes_nothing`: with `spec=None`
      the whole-tree snapshot is unchanged and nothing is logged.
- [ ] **[PR 2]** `test_sweep_refuses_symlinked_parent`: `Default/IndexedDB` is
      a symlink to an outside dir holding a TikTok blob dir
      (`https_www.tiktok.com_0.indexeddb.blob`). The outside tree is unchanged
      and the refusal is logged (`caplog`).
- [ ] **[PR 2]** `test_sweep_removes_symlink_not_its_target`: a symlink inside
      `Default/Code Cache` points at an outside file (outside
      `tmp_path/profile`). The link is gone and the outside file is
      byte-identical.
- [ ] **[PR 2]** `test_sweep_missing_dirs_frees_zero_bytes`: on an empty
      profile it returns `bytes_freed == 0` and doesn't raise.
- [ ] **[PR 2]** `test_sweep_logs_removal_error_and_continues`: one cache dir
      sits under a parent with mode `0o500` (skipped when running as root). A
      warning names that path, the other targets are still removed, and nothing
      raises.
- [ ] **[PR 2]** `test_sweep_reports_freed_bytes_from_st_blocks`: the reported
      total equals the sum of `st_blocks * 512` over the files created.
- [ ] **[PR 2]** `test_sweep_refuses_illegal_host_without_schema`: `sweep`
      called directly (bypassing the schema) with the host `"../Cookies"`
      refuses that target via the re-check and leaves `Cookies` unchanged.
- [ ] **[PR 2]** `test_sweep_rechecks_lock_before_each_target`: a lock that
      becomes live between targets stops the sweep. The test fakes only the OS
      boundary: it wraps `os.readlink` so the first call reports no lock and
      later calls return a live `<host>-<own pid>` target. The first target is
      removed, the rest are untouched, and a `skipped` line is logged. No
      private function is stubbed.
- [ ] **[PR 2]** `test_sweep_refuses_without_safe_rmtree`: with
      `shutil.rmtree.avoids_symlink_attacks` False (monkeypatched on the stdlib
      attribute, the platform boundary), nothing is removed and one skip line
      is logged. This runs on every OS; on Windows it is the real behaviour.
- [ ] **[PR 2]** `test_sweep_log_line_format`: the single info record matches
      the format in [Log line](#log-line) below.

### `test/unit/common/test_storage_sweep.py` [PR 2]

- [ ] **[PR 2]** `test_is_plain_hostname_accepts`: accepts `www.tiktok.com`,
      `xn--bcher-kva.example` and `localhost`.
- [ ] **[PR 2]** `test_is_plain_hostname_rejects`: rejects
      `https://www.tiktok.com`, `www.tiktok.com:443`, `*.tiktok.com`,
      `WWW.TikTok.com`, `www.tiktok.com.`, `""`, `a/../b`, `a..b`, and a
      254-character name.

### `test/unit/web_navigator/selenium_chrome/test_backend.py` (PR 1 and PR 3)

These use `FakeChromeOS` and `mock_webdriver`.

PR 1 changes to existing tests:

- [ ] **[PR 1]** Rewrite `test_clear_stale_singletons_removes_files`
      (`test_backend.py:147-157`) to use real symlinks shaped the way Chrome
      makes them. (Today's tests write regular files, `:147-161` and
      `:286-298`, so they don't notice the `exists()` bug.)
- [ ] **[PR 1]** `test_clear_stale_singletons_noop_when_absent` still passes.
- [ ] **[PR 1]** `test_launch_chrome_clears_singletons_before_spawning` still
      passes, switched to stale symlinks.

New tests:

- [ ] **[PR 1]** `test_clear_stale_singletons_removes_stale_symlink_lock`: a
      symlink lock with a dead PID is removed, along with `SingletonCookie` and
      `SingletonSocket`.
- [ ] **[PR 1]** `test_clear_stale_singletons_keeps_live_lock`: a symlink lock
      with a live PID: all three `Singleton*` entries remain, and the refusal
      is logged.
- [ ] **[PR 3]** `test_launch_sweeps_before_spawn`: with a sweep getter
      configured, `chrome_os.on_spawn` records that the configured blob dir no
      longer exists at the moment of `Popen`. This pins "sweep before Chrome
      starts".
- [ ] **[PR 3]** `test_launch_checks_lock_before_clearing_singletons`: with a
      stale lock (dead PID) present, the sweep runs, and only then are the
      singletons cleared. This is observed through the filesystem state
      recorded at spawn plus the order of the two log records (from a
      `profile_storage` log or report, not by stubbing).
- [ ] **[PR 3]** `test_launch_skips_sweep_when_lock_live_and_still_launches`:
      with a live lock (own PID), the blob dir is still present at spawn, and
      `Popen` was called once (the launch proceeds as today).
- [ ] **[PR 3]** `test_launch_proceeds_when_sweep_fails`: with an unremovable
      cache dir, `_drv()` returns the driver, and a warning is logged.
- [ ] **[PR 3]** `test_relaunch_sweeps_again`: after `set_software_webgl(True)`
      on a running backend, the next `_drv()` sweeps again, giving two sweep
      records for two launches.
- [ ] **[PR 3]** `test_launch_without_storage_sweep_config_sweeps_nothing`: with
      a getter returning None, the tree is unchanged and no `storage sweep`
      record is logged.
- [ ] **[PR 3]** `test_launch_waits_for_profile_lock`: while a test thread
      holds `profile_lock(root)`, `_launch_chrome` doesn't reach `Popen`. After
      release, it does. (This is the source plan's "a second session's launch
      on the same profile waits while `profile_lock` is held" check, listed
      there under "after #233": the test holds the public `profile_lock` itself
      from a real thread and asserts that the launch, through `FakeChromeOS`,
      does not spawn until it is released.)
- [ ] **[PR 3]** `test_sweep_storage_refuses_while_driver_alive`:
      `sweep_storage()` on a backend with a live driver refuses.
- [ ] **[PR 3]** `test_sweep_storage_sweeps_after_shutdown`: after
      `shutdown()`, `sweep_storage()` sweeps.

### Config validation: `test/unit/configs/test_loader.py` [PR 3]

- [ ] **[PR 3]** `test_storage_sweep_top_level_refused`: `ConfigError` whose
      message contains `storage_sweep` and `inside a profiles entry`.
- [ ] **[PR 3]** `test_storage_sweep_unknown_key_refused`:
      `{chrome_caches: true, localstorage: true}` fails, and the message names
      `localstorage` and the allowed keys.
- [ ] **[PR 3]** `test_storage_sweep_rejects_non_hostname`: parametrized over
      the rejects list above (`https://www.tiktok.com`, `www.tiktok.com:443`,
      `*.tiktok.com`, `WWW.TikTok.com`, `www.tiktok.com.`, `""`, `a/../b`, ...).
      The message names `indexeddb_blobs` and the value.
- [ ] **[PR 3]** `test_storage_sweep_chrome_caches_must_be_bool`: a non-bool
      `chrome_caches` fails.
- [ ] **[PR 3]** `test_storage_sweep_empty_spec_refused`: `{}` is refused, and
      so is `{chrome_caches: false}`.
- [ ] **[PR 3]** `test_storage_sweep_empty_blob_list_refused`.

### `test/unit/mcp/validator/test_storage_sweep_config.py` [PR 3]

- [ ] **[PR 3]** `test_storage_sweep_for_matches_tilde_key`: a key spelled with
      `~` matches the resolved path.
- [ ] **[PR 3]** `test_storage_sweep_for_unlisted_profile_is_none`.
- [ ] **[PR 3]** `test_storage_sweep_does_not_change_access_rules`: the
      `access_rules_for` decisions of a profile with the key equal those
      without it.

### Other suites

- [ ] **[PR 3]** `test/unit/configs/test_sample_configs_load.py` passes with the
      new commented example in `profile_scoped_rules.yaml`.
- [ ] **[PR 3]** `test/unit/mcp/test_gated_page_guard.py` passes with
      `sweep_storage` in `LIFECYCLE`.
- [ ] **[PR 4]** After #233, in `test/unit/web_navigator/test_session.py`
      (using `FakeBackend`, `:30`, which records calls, extended with a
      recording `sweep_storage`; a fake of the backend boundary, no private
      method stubbed):
  - [ ] `test_retire_sweeps_after_shutdown`: ending a session,
        `FakeBackend.calls` shows `shutdown` before `sweep_storage`.
  - [ ] `test_retire_sweep_failure_still_evicts`: `sweep_storage` raises, the
        session is still evicted, and a warning is logged.
  - [ ] `test_reaper_retirement_sweeps_a_configured_profile` (needs #233
        PR 3): a session whose profile has `storage_sweep`, idle past
        `IDLE_TTL_SECONDS` on the fake clock. One reaper tick records
        `shutdown` then `sweep_storage`, and the session is evicted.

## E2E on a throwaway profile

The test file is `test/e2e/test_profile_storage_sweep.py`. It uses real headless
Chrome on a `tmp_path` profile (the e2e autouse `_headless_isolated_chrome`
fixture), and never a real profile. The relaunch is forced by toggling
`infra.software_webgl` through the allowlist hot reload, as
`test_software_webgl.py` does. The IndexedDB-blob part can't be exercised with a
real site locally, because the local origin is `http_127.0.0.1_<port>` and the
sweep admits only `https` default-port hosts by design; blob dirs are therefore
planted, and the real-site part is covered by the live check.

- [ ] **[PR 3]** `test_relaunch_sweeps_caches_and_configured_blob_keeps_login`:
  1. A local `ThreadingHTTPServer` fixture site (the `site` pattern in
     `test/e2e/test_software_webgl.py`) serves `/login`, which sets a
     persistent cookie, `/whoami`, which reports "signed in" when the cookie
     is present, and a few cacheable assets.
  2. Load them to fill `Default/Cache/Cache_Data`, and record its size.
  3. Plant `Default/IndexedDB/https_fixture.test_0.indexeddb.blob/1/00/a`
     (5 MB) and `https_other.test_0.indexeddb.blob/1/00/a` while Chrome is
     stopped. They are planted because an `https` default-port origin can't be
     served locally. The sweep is meant to accept only such origins.
  4. Configure `storage_sweep: {chrome_caches: true, indexeddb_blobs:
     [fixture.test]}` for the temp profile, and force a relaunch by toggling
     `software_webgl`.
  5. Assert:
     - `Cache_Data` is gone or smaller than the recorded size;
     - the `fixture.test` blob dir is gone;
     - the `other.test` blob dir is byte-identical;
     - `/whoami` still reports "signed in";
     - the cookie store (`Default/Network/Cookies` or `Default/Cookies`,
       whichever this Chrome writes) still exists, with the same set of cookie
       rows: `name` and `host_key`, read with `sqlite3` in `mode=ro` after
       Chrome has exited;
     - one `storage sweep` log line was emitted.
- [ ] **[PR 4]** `test_persistent_cookie_survives_idle_retirement_sweep_and_relaunch`
      (after #233 PRs 2 and 3):
  1. Through a real `BrowserSessionManager` with the reaper running, `/login`
     on the fixture site sets a persistent cookie (`Max-Age=86400`). Then
     wait for Chrome's cookie flush, polling with `sqlite3` in `mode=ro` until
     the row is on disk; a fixed sleep doesn't count.
  2. Plant the `fixture.test` blob dir. Advance the manager's clock past
     `IDLE_TTL_SECONDS` and let a reaper tick retire the session.
  3. Assert:
     - the retirement ran `sweep_storage`, and the `storage sweep` log line
       follows the retirement;
     - the blob dir is gone;
     - `Network/**`, `Cookies*` and `Sessions/**` are byte-identical to a
       snapshot taken after Chrome exited and before the sweep.
  4. Open a new tab on the same profile, which relaunches Chrome. That launch
     sweeps again, as a no-op.
  5. Assert that `/whoami` reports "signed in" without visiting `/login`
     again.

  This checks a cookie written well before retirement. A cookie written in the
  last instant before a SIGTERM/SIGKILL is #233's to test (design, Risks,
  "Cookie flush on retirement").
- [ ] **[PR 3]** `test_profile_without_storage_sweep_is_untouched`: same setup
      with no key. After the relaunch, both planted blob dirs are
      byte-identical, and no `storage sweep` line is logged.

## Log line

Delivered by PR 2 (`sweep`), exercised on the launch path by PR 3.

- [ ] **[PR 2]** A sweep that ran logs exactly one INFO record matching this
      regex:

      ```
      ^storage sweep (?P<profile>/.+): freed (?P<total>\d+\.\d) (B|kB|MB|GB) in (?P<secs>\d+\.\d+)s \((?P<parts>(indexeddb_blobs \S+ \d+\.\d (B|kB|MB|GB)|chrome_caches \d+\.\d (B|kB|MB|GB))(, (indexeddb_blobs \S+ \d+\.\d (B|kB|MB|GB)|chrome_caches \d+\.\d (B|kB|MB|GB)))*)\)$
      ```

      Units are decimal (1 MB = 1,000,000 bytes) with one decimal place. Each
      configured host gets its own `indexeddb_blobs <host>` part, including
      `0.0 B` when nothing was found. Example:
      `storage sweep <profile>: freed 412.3 MB in 0.8s (indexeddb_blobs www.tiktok.com 398.1 MB, chrome_caches 14.2 MB)`.
- [ ] **[PR 2]** A refused sweep logs exactly one INFO record matching
      `^storage sweep (/.+): skipped: (.+)$`. The reason names the lock target
      or the platform (e.g. `skipped: SingletonLock held by <host>-<pid>`).
- [ ] **[PR 2]** A removal error adds a WARNING naming the path and the OS
      error, and the sweep line still follows.

## Non-regression

- [ ] **[all]** Every pre-existing test in `test/unit/` and `test/e2e/` passes
      unchanged, apart from the PR 1 rewrite of the two singleton tests to real
      symlinks.
- [ ] **[PR 3]** A profile without `storage_sweep`, including the default
      profile, logs no `storage sweep` line on launch, and its tree is
      unchanged. This is covered by
      `test_launch_without_storage_sweep_config_sweeps_nothing` and
      `test_profile_without_storage_sweep_is_untouched`.
- [ ] **[PR 3]** Configs without the key load exactly as before:
      `test_sample_configs_load.py` and `test/e2e/test_sample_configs_boot.py`
      pass.
- [ ] **[PR 3]** `list_profiles` output is unchanged; the `list_profiles` tests
      in `test/unit/mcp/test_server.py` pass.
- [ ] **[PR 3]** `test/e2e/test_navigate_latency_budget.py` still passes, so an
      unconfigured profile's launch isn't slower.
- [ ] **[PR 3]** Incognito tabs are unaffected; `test/e2e/test_incognito_tabs.py`
      passes.

## Docs present

- [ ] **[PR 3]** `README.md` "Scoping rules to a profile"
      (`README.md:509-560`) has a `storage_sweep` subsection covering its
      shape, the hard limits (what is never removed), when it runs, the log
      line, and the IndexedDB caveat.
- [ ] **[PR 4]** The README "when it runs" paragraph says idle retirement is
      the main trigger for a configured profile and launch is the backstop.
- [ ] **[PR 3]** The `schema.py` module docstring lists `storage_sweep` under
      `profiles`.
- [ ] **[PR 3]** `configs/samples/profile_scoped_rules.yaml` has a commented
      example.
- [ ] **[PR 3]** `test/e2e/README.md` has a row for
      `test_profile_storage_sweep.py`.
- [ ] **[PR 1-4]** CHANGELOG `[Unreleased]` has the PR 1 Fixed entry, the PR 2
      internal entry, the PR 3 Added entry, and (after #233) the PR 4 Changed
      entry.
- [ ] **[PR 3, PR 4]** The design doc's **Status** reads "implemented" (or
      "implemented (launch trigger)" until PR 4).

## Live check (operator, on the deployed service, recorded on PR 3) [operator]

Not a PR. Run by the operator after PR 3 deploys and recorded as a comment on
PR 3; #236 stays open until it is. It is the only step that touches a real
profile, and only the `shorts` profile, which has the key.

- [ ] `shorts` profile: after a real TikTok post and a service restart (or a
      #233 session end), the log shows a `storage sweep` line with a non-zero
      `indexeddb_blobs www.tiktok.com` part, and that blob dir is gone or empty.
- [ ] The next TikTok post from `shorts` reaches the upload page signed in and
      publishes.
- [ ] The default profile, which has no key, shows no `storage sweep` line
      across the same restart (its `Default/` file list is unchanged apart from
      Chrome's own churn).
