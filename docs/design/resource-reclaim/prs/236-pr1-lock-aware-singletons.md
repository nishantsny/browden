# #236 PR 1: lock-aware `_clear_stale_singletons` (ships first)

**Issue:** #236 (per-profile storage sweep) · **Design:**
[../design/236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)
· **Test plan:**
[../test-plans/236-profile-storage-sweep.md](../test-plans/236-profile-storage-sweep.md)
· **Master plan:** [../README.md](../README.md)

## Goal

Fix the existing bug that `_clear_stale_singletons` can never see a
`SingletonLock` (design, Problem 3), and introduce the liveness check,
`profile_in_use`, that every later PR builds on. This ships first because it is
an existing bug, it is the smallest change, and it introduces that check. On its
own it changes no sweeping behaviour. It is implementation step 7 of the design.

## Scope

- New `browden/web_navigator/selenium_chrome/profile_storage.py` containing
  only `profile_in_use(root: Path) -> str | None`. It returns the reason the
  profile is held, or None. It uses `os.readlink` and parses
  `<hostname>-<pid>`, then checks the host with `socket.gethostname()` and the
  process with `os.kill(pid, 0)` (rules: design, "When the profile's Chrome
  counts as stopped", item 2).
- `backend.py:_clear_stale_singletons` (`:539-553`): if `profile_in_use`
  returns a reason, it logs the reason and removes nothing. Otherwise it
  removes each `Singleton*` entry that `os.path.lexists` reports, which also
  covers dangling symlinks. It must not be a bare `lexists` swap, which would
  delete a live foreign Chrome's lock.
- `_launch_chrome` is unchanged: it still calls `_clear_stale_singletons`
  before `Popen`.
- Schema and docs: none.

## Tests

All in the [test plan](../test-plans/236-profile-storage-sweep.md):

- Rewrite `test_clear_stale_singletons_removes_files`
  (`test_backend.py:147-157`) to use real symlinks shaped the way Chrome
  makes them.
- Add `test_clear_stale_singletons_removes_stale_symlink_lock` and
  `test_clear_stale_singletons_keeps_live_lock` (in `test_backend.py`).
- Keep `test_clear_stale_singletons_noop_when_absent` and
  `test_launch_chrome_clears_singletons_before_spawning` passing. The latter
  should switch to stale symlinks.
- Add the six `test_profile_in_use_*` tests (in the new
  `test/unit/web_navigator/selenium_chrome/test_profile_storage.py`):
  `..._live_lock_refuses`, `..._stale_lock_allows`,
  `..._foreign_host_refuses`, `..._regular_file_lock_refuses`,
  `..._unparseable_target_refuses`, `..._absent_lock_allows`.
- Tests that need symlinks or `os.kill` are skipped on Windows
  (`unit.yml` runs Linux, macOS and Windows).

## CHANGELOG `[Unreleased]`

Under `### Fixed`:

> **A stale `SingletonLock` left by a crashed Chrome is now cleared before
> launch.** `_clear_stale_singletons` tested `Path.exists()`, which follows the
> lock symlink to a target that never exists, so it skipped the lock every
> time. It now reads the link, clears only a lock whose PID is dead on this
> host, and leaves a live Chrome's lock alone.

## Depends on / blocks

- **Depends on:** nothing. It touches only `backend.py`. #233 edits
  `backend.py:close_tab` and the session manager
  ([233-pr1-backend-groundwork.md](233-pr1-backend-groundwork.md),
  [233-pr2-retire-primitive.md](233-pr2-retire-primitive.md)), so the two may
  need a trivial rebase but do not conflict in logic.
- **Blocks:** [236-pr2-sweep-engine.md](236-pr2-sweep-engine.md) (needs
  `profile_in_use`).

## Size

S, about 60 lines of code and 120 lines of tests.

## Done when

- [ ] The six `test_profile_in_use_*` tests and the two new
      `test_clear_stale_singletons_*` tests pass; the rewritten
      `test_clear_stale_singletons_removes_files`,
      `test_clear_stale_singletons_noop_when_absent` and
      `test_launch_chrome_clears_singletons_before_spawning` pass.
- [ ] `uv run --extra dev pytest test/unit/ -q` passes (CI `unit.yml` on
      Linux, macOS and Windows); `uv run --extra dev ruff check .` is clean;
      `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` passes and
      `e2e.yml` is green.
- [ ] Non-regression: every pre-existing test passes unchanged, apart from this
      PR's rewrite of the two singleton tests to real symlinks.
- [ ] The CHANGELOG `[Unreleased]` Fixed entry above is present.
