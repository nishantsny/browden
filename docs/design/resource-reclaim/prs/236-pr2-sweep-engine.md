# #236 PR 2: the sweep engine (no wiring)

**Issue:** #236 (per-profile storage sweep) · **Design:**
[../design/236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)
· **Test plan:**
[../test-plans/236-profile-storage-sweep.md](../test-plans/236-profile-storage-sweep.md)
· **Master plan:** [../README.md](../README.md)

## Goal

Build the sweep itself, the only code that removes anything from a profile,
with all its guards (fixed target list, protected set, containment walk, lock
re-check, platform gate) and its log line, but call it from nowhere yet.
Implementation steps 1 and 4 of the design.

## Scope

- New `browden/common/storage_sweep.py`: the frozen dataclass
  `StorageSweep(chrome_caches: bool, indexeddb_blob_hosts: tuple[str, ...])`
  and `is_plain_hostname(host: str) -> bool` (lowercase ASCII DNS labels,
  `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`, dot-separated, ≤ 253 chars; no scheme,
  port, path, wildcard, upper case or trailing dot; do not reuse
  `canonical_host`).
- `profile_storage.py` gains:
  - the layout constants `CHROME_CACHE_DIRS` and `INDEXEDDB_BLOB_TEMPLATE`,
    plus the never-list `PROTECTED_NAMES` (design, "What is swept");
  - `profile_lock(root) -> threading.Lock` (a module-level dict keyed by the
    canonical path);
  - `sweep(root: Path, spec: StorageSweep) -> SweepReport`, which runs the
    containment walk, the `st_blocks` byte count, `shutil.rmtree` with
    `onerror`, the platform gate on `shutil.rmtree.avoids_symlink_attacks`, a
    `profile_in_use` re-check before each target, and the log line.
- Nothing calls `sweep` yet.
- Schema and docs: none yet.

## Tests

All in the [test plan](../test-plans/236-profile-storage-sweep.md):

- New `test/unit/web_navigator/selenium_chrome/test_profile_storage.py`
  (created in PR 1) gains every `test_sweep_*` test:
  `test_sweep_removes_exactly_configured_targets`,
  `test_sweep_never_touches_login_state`,
  `test_protected_paths_are_disjoint_from_sweep_targets`,
  `test_sweep_refuses_target_containing_protected_name`,
  `test_sweep_leaves_unconfigured_host_blob_dir`,
  `test_sweep_without_spec_removes_nothing`,
  `test_sweep_refuses_symlinked_parent`,
  `test_sweep_removes_symlink_not_its_target`,
  `test_sweep_missing_dirs_frees_zero_bytes`,
  `test_sweep_logs_removal_error_and_continues`,
  `test_sweep_reports_freed_bytes_from_st_blocks`,
  `test_sweep_refuses_illegal_host_without_schema`,
  `test_sweep_rechecks_lock_before_each_target`,
  `test_sweep_refuses_without_safe_rmtree`,
  `test_sweep_log_line_format`.
- New `test/unit/common/test_storage_sweep.py` holding the
  `is_plain_hostname` tests: `test_is_plain_hostname_accepts`,
  `test_is_plain_hostname_rejects`.

## CHANGELOG `[Unreleased]`

Under `### Changed`, an internal note:

> Internal: a Chrome-profile storage sweep (`profile_storage.sweep`), not yet
> wired to anything. Removes only a fixed list of cache directories and named
> origins' IndexedDB blob directories, refuses symlinked paths and profiles a
> live Chrome holds. See
> docs/design/resource-reclaim/design/236-profile-storage-sweep.md.

(The source plan pointed this at docs/design/profile-storage-sweep.md; the
design doc now lives at the path above.)

## Depends on / blocks

- **Depends on:** [236-pr1-lock-aware-singletons.md](236-pr1-lock-aware-singletons.md)
  (`profile_in_use`).
- **Blocks:** [236-pr3-config-launch-trigger.md](236-pr3-config-launch-trigger.md).

## Size

M, about 200 lines of code and 300 lines of tests.

## Done when

- [ ] Every `test_sweep_*` test above and both `test_is_plain_hostname_*`
      tests pass; the `test_profile_in_use_*` tests from PR 1 still pass.
- [ ] The log-line format (test plan, "Log line") holds for a sweep that ran, a
      refused sweep, and a removal error.
- [ ] `uv run --extra dev pytest test/unit/ -q` passes (CI `unit.yml` on
      Linux, macOS and Windows); `uv run --extra dev ruff check .` is clean;
      `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` passes and
      `e2e.yml` is green.
- [ ] Non-regression: every pre-existing test passes unchanged.
- [ ] The CHANGELOG `[Unreleased]` internal entry above is present.
