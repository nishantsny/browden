# #235 PR 1: `scripts/builder/uv_editable_sweep.py`, sweep dead uv editable builds

**Issue:** #235 · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Add a standard-library-only builder tool that finds uv cache editable buckets
whose source path no longer exists and removes each bucket, then its archive
entry. `uv cache prune` cannot collect these (they are reachable), and
`uv cache clean` cannot select on liveness. This is #235 proper (Part 1 of the
design); it does not depend on the guide-scripting work.

## Scope

**Creates:** `scripts/builder/uv_editable_sweep.py`; `scripts/README.md` (the
conventions), `scripts/builder/README.md`.

**Rewrites guide text:** `DEVELOPMENT_GUIDE.md:122-128` gains the interim sweep
line (replaced in PR 3a).

Steps (design, Implementation steps, Part 1):

1. `scripts/builder/uv_editable_sweep.py`:
   - `find_editable_entries(cache_root) -> list[Entry]` (pure scan);
   - `classify(entry, exists=os.path.exists) -> Live | Dead | Skipped(reason)`;
   - `remove(dead, *, dry_run) -> int` (bytes freed);
   - `main()`.

   Cache root from `--cache-dir`, else `uv cache dir` (a subprocess, so it
   honours `UV_CACHE_DIR` and uv's own platform logic), never a hard-coded
   `~/.cache/uv`. Standard library only, Python ≥ 3.11, POSIX `fcntl` for the
   lock (on Windows: skip the lock step and say so; browden's dev workflow is
   Linux/macOS, but the unit suite runs on Windows too, so the import must be
   guarded). Selection, fail-closed rules, `--any-project`, the deletion order
   (non-blocking `flock` on `<bucket>/.lock`, re-check, bucket then archive),
   dry-run default with `--yes`, output and exit codes are as in the design's
   *Recommended design*.
2. Unit tests in `test/unit/scripts/builder/test_uv_editable_sweep.py` over a
   fake cache built in `tmp_path` (the filesystem under `tmp_path` is the
   external boundary; no private helper is stubbed, per
   `review_rules/fake-only-external-boundaries`).
3. `DEVELOPMENT_GUIDE.md` worktree-lifecycle section: the interim line
   `uv run --no-sync python scripts/builder/uv_editable_sweep.py --yes` after
   `git worktree prune`, and one paragraph on why (`prune` cannot collect
   these). PR 3a replaces the section with the two scripts.
4. `CHANGELOG.md` `[Unreleased]` entry (every PR, `DEVELOPMENT_GUIDE.md:27-29`).
5. Correct issue #235 in a comment: there is no `scripts/dev-worktree.sh` in
   browden; the fix is the scripts-own-the-lifecycle design (PR 3a) with the
   sweep run from `worktree-remove.sh`.
6. After merge, run `uv_editable_sweep.py --yes` once on the dev host to collect
   the 35 entries already dead.

(The release-script call planned in an earlier revision is dropped; see the
design's option H.)

## Tests it adds

What each asserts is in the
[test plan, the sweep](../test-plans/235-dev-env-lifecycle-and-scripts.md#the-sweep-pr-1).

- `test/unit/scripts/builder/test_uv_editable_sweep.py`:
  `test_dead_entry_removed_live_kept`, `test_non_editable_entry_never_selected`,
  `test_unparseable_shim_kept`, `test_missing_revision_kept`,
  `test_symlink_outside_archive_kept`, `test_one_live_mapping_keeps_entry`,
  `test_pth_only_entry_parsed`, `test_shared_archive_not_deleted`,
  `test_other_project_kept_unless_any_project`, `test_bucket_lock_held_skips`,
  `test_path_recreated_before_delete_kept`, `test_idempotent_and_reports_bytes`,
  `test_dry_run_is_default`, `test_dry_run_plan_matches_real_run` (plus the
  relative-source-path fail-closed case).
- Opt-in integration test
  `test/unit/scripts/builder/test_uv_editable_sweep_integration.py` behind
  `BROWDEN_UV_INTEGRATION=1` (the five steps in the
  [test plan's integration section](../test-plans/235-dev-env-lifecycle-and-scripts.md#integration-test-pr-1-opt-in)).

## CHANGELOG `[Unreleased]`

> Added `scripts/builder/uv_editable_sweep.py`: removes uv cache entries left by
> deleted dev worktrees, which `uv cache prune` cannot collect (#235).

## Depends on / blocks

**Depends on:** none.

**Blocks:**
- [#235 PR 2](235-pr2-scripts-layout-inventory.md) (depends on 1).
- [#235 PR 3a](235-pr3a-worktree-lifecycle-scripts.md) (depends on 1, 2;
  `worktree-remove.sh` runs the sweep).

Cross-plan: none. #233, #234 and #236 do not touch `maintainers/`, `setup/` or
the worktree recipe.

## Size

M (~300 lines incl. tests).

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- `uv run --extra dev pytest test/unit/scripts/builder/test_uv_editable_sweep.py -q`
  passes and contains every named test above.
- `BROWDEN_UV_INTEGRATION=1 uv run --extra dev pytest test/unit/scripts/builder/test_uv_editable_sweep_integration.py -q`
  passes (bucket survives `uv cache prune`, is gone after the sweep, prune
  afterwards is clean, a recreated path re-syncs).
- Before merging, on this host: `--dry-run` against the real cache lists the 35
  dead paths and none of the 5 live ones.
- `uv run --no-sync python scripts/builder/uv_editable_sweep.py` with no flags
  deletes nothing (cache file count unchanged) and prints the plan.
- After the one-time cleanup run, the same command on the dev host reports
  `0 dead`.
- Suites: `uv run --extra dev ruff check .`, `uv run --extra dev pytest test/unit/ -q`
  (Linux, macOS, Windows) and `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q`
  green.
- Docs: the interim guide line and paragraph; `scripts/README.md` and
  `scripts/builder/README.md` exist; CHANGELOG entry present.
