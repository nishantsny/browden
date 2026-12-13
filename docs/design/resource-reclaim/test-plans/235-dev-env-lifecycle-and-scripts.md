# #235 test plan and acceptance spec: dev-env lifecycle and scripts

**Issue:** #235 · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md) ·
**PRs:** [PR 1](../prs/235-pr1-uv-editable-sweep.md),
[PR 2](../prs/235-pr2-scripts-layout-inventory.md),
[PR 3a](../prs/235-pr3a-worktree-lifecycle-scripts.md),
[PR 3b](../prs/235-pr3b-builder-guide-scripts.md),
[PR 4](../prs/235-pr4-move-release-script.md),
[PR 5](../prs/235-pr5-operator-maintainer-scripts.md),
[PR 6](../prs/235-pr6-perf-mem-wrapper.md),
[PR 7](../prs/235-pr7-remove-forwarding-stub.md)

Every item is tagged with the PR that delivers it. Done means every item below
holds on `main` after PR 7. Commands run from the repo root on the dev host
unless marked CI.

## Suites and lint commands

**Spelling of shared checks.** Acceptance specs (this one and #233's, #234's
and #236's) spell the suites as the raw commands CI runs:

- `uv run --extra dev ruff check .`
- `uv run --extra dev pytest test/unit/ -q`
- `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q`

Those PRs may merge before PR 3b creates the wrappers, so they are not
rewritten. `scripts/builder/check.sh` runs the first two, and
`scripts/builder/e2e.sh` runs the third. Either spelling satisfies a box. Design
docs under `docs/design/` are not guides and are outside the cross-reference
test below.

Lint additions:

- [ ] **[PR 2]** CI lint job: `shellcheck scripts/builder/*.sh scripts/maintainer/*.sh`
      exits 0 (PR 2 adds a `shellcheck` step over `scripts/**/*.sh` to
      `.github/workflows/unit.yml`'s lint job); `uv run --extra dev ruff check .`
      exits 0 (covers the `.py` scripts).

## Unit tests

### The sweep (PR 1)

All in `test/unit/scripts/builder/test_uv_editable_sweep.py`, over a fake cache
built in `tmp_path` that mirrors the observed layout. The filesystem under
`tmp_path` is the external boundary; no private helper is stubbed, per
`review_rules/fake-only-external-boundaries`.

| Test | Asserts | PR |
|---|---|---|
| `test_dead_entry_removed_live_kept` | One bucket whose shim names an existing dir, one naming a missing dir: exactly the second bucket **and** its archive entry are removed; the first is untouched. | 1 |
| `test_non_editable_entry_never_selected` | A non-editable archive entry (no bucket, registry wheel) is never selected, whatever its mtime. | 1 |
| `test_unparseable_shim_kept` | Unparseable shim: kept and reported `skipped`. | 1 |
| `test_missing_revision_kept` | Missing `revision.rev`: kept and reported `skipped`. | 1 |
| `test_symlink_outside_archive_kept` | Symlink pointing outside `archive-v0`: kept and reported `skipped`. | 1 |
| (relative source path case) | A relative source path in the shim: kept and reported `skipped` (listed among the fail-closed cases; no separate name is required). | 1 |
| `test_one_live_mapping_keeps_entry` | Shim with two `MAPPING` values, one live: kept. | 1 |
| `test_pth_only_entry_parsed` | `.pth`-only (lenient mode) entry: path read from the `.pth`. | 1 |
| `test_shared_archive_not_deleted` | Another link also targets the archive entry: bucket removed, archive kept. | 1 |
| `test_other_project_kept_unless_any_project` | Project name ≠ `browden`: kept, unless `--any-project`. | 1 |
| `test_bucket_lock_held_skips` | Bucket `.lock` held (the test takes the flock): kept, `skipped: in use`. | 1 |
| `test_path_recreated_before_delete_kept` | Path recreated between classify and remove (the test creates the dir after scanning): kept. | 1 |
| `test_idempotent_and_reports_bytes` | A second run removes nothing and reports 0 bytes; the first run's byte count equals the sum of the removed trees. | 1 |
| `test_dry_run_is_default` | A bare invocation removes nothing (dry-run is the default; `--yes` deletes). | 1 |
| `test_dry_run_plan_matches_real_run` | `--dry-run` removes nothing and reports the same plan as the real run. | 1 |

- [ ] **[PR 1]** `uv run --extra dev pytest test/unit/scripts/builder/test_uv_editable_sweep.py -q`
      passes, and contains at least these tests: `test_dead_entry_removed_live_kept`,
      `test_non_editable_entry_never_selected`, `test_unparseable_shim_kept`,
      `test_missing_revision_kept`, `test_symlink_outside_archive_kept`,
      `test_one_live_mapping_keeps_entry`, `test_pth_only_entry_parsed`,
      `test_shared_archive_not_deleted`, `test_other_project_kept_unless_any_project`,
      `test_bucket_lock_held_skips`, `test_path_recreated_before_delete_kept`,
      `test_idempotent_and_reports_bytes`, `test_dry_run_is_default`,
      `test_dry_run_plan_matches_real_run`.

### Inventory and guide cross-reference (PR 2)

In `test/unit/scripts/test_scripts_inventory.py`:

| Test | Asserts | PR |
|---|---|---|
| `test_every_script_listed_in_its_readme` | Every script in `scripts/{builder,maintainer,operator}/` is listed in that folder's `README.md`. | 2 |
| `test_every_readme_entry_exists` | Every script a folder `README.md` lists exists. | 2 |
| `test_every_script_answers_help` | Each script run with `--help` exits 0 and prints a line starting `usage:` (bash scripts skipped on Windows, as the release tests already are). | 2 |
| `test_guides_call_scripts_not_commands` | Greps `README.md`, `CONTRIBUTING.md`, `DEVELOPMENT_GUIDE.md`, `docs/*.md` (top level only, not `docs/design/`), `test/e2e/README.md` and `perf_benchmark/README.md` for each scripted command's signature (`git worktree add -b`, `git worktree remove`, `uv lock --upgrade`, `fetch_tranco.py` followed by a restart, `systemctl --user restart`, `dbus-send`, `chown -R root:root`, `pytest test/e2e/ -q --durations`, `perf_benchmark/mem_profile.py`) inside a fenced block, and fails if one appears without the script call. | 2 (signatures take effect as PRs 3a, 3b, 5 and 6 script each step) |
| (maintainers gone) | The inventory test asserts `maintainers/` is gone. | 7 |

- [ ] **[PR 2]** `test_every_script_listed_in_its_readme` and
      `test_every_readme_entry_exists` (in `test/unit/scripts/test_scripts_inventory.py`) pass.
- [ ] **[PR 2]** `test_every_script_answers_help`: each script run with `--help` exits 0
      and prints a line starting `usage:` (bash scripts skipped on Windows, as
      the release tests already are).
- [ ] **[PR 2]** Guide cross-reference: `test_guides_call_scripts_not_commands` passes
      (description above).

### Scripts own the dev-env lifecycle (PR 3a)

| Test file | Asserts | PR |
|---|---|---|
| `test/unit/scripts/builder/test_worktree_lifecycle.py` | Over a temp git repo with a bare `origin`: create lands in `.claude/worktrees/<name>` on `worktree-<name>`, and the path is the last stdout line; remove refuses dirty / unpushed / open-PR trees (open PR via a fake `gh` on `PATH`); remove deletes the dir and branch and runs the sweep, with `uv` faked on `PATH`. | 3a |
| `test/unit/scripts/builder/test_claude_worktree_hook.py` | Hook JSON on stdin → only the path on stdout; non-zero on refusal with the tree intact. | 3a |
| `test/unit/scripts/builder/test_settings_hooks.py` | The committed `.claude/settings.json` names the adapter for both events (`WorktreeCreate`, `WorktreeRemove`). | 3a |

- [ ] **[PR 3a]** `uv run --extra dev pytest test/unit/scripts/builder/test_worktree_lifecycle.py test/unit/scripts/builder/test_claude_worktree_hook.py test/unit/scripts/builder/test_settings_hooks.py -q`
      passes (Linux/macOS; skipped on Windows like the other bash-script tests).

### Builder guide scripts (PR 3b)

- [ ] **[PR 3b]** Per-script unit tests for `dev-setup.sh`, `check.sh`, `e2e.sh`,
      `e2e-runtime.sh` and `review-rules.sh`.
- [ ] **[PR 3b]** A unit test that `check.sh --pr` fails without a CHANGELOG hunk.

### Release script move (PR 4)

- [ ] **[PR 4]** The six moved tests (now under `test/unit/scripts/maintainer/`)
      pass with updated path constants.
- [ ] **[PR 4]** Stub test: the old path's `--help` exits 0 and names the new path.

### Operator and maintainer scripts (PR 5)

- [ ] **[PR 5]** Unit tests per operator script with the service manager faked
      at the subprocess boundary (`systemctl`/`launchctl`/`schtasks` on a fake
      `PATH`), on all three OSes where applicable.
- [ ] **[PR 5]** `health.py` tested against a local listening socket.

### perf-mem wrapper (PR 6)

- [ ] **[PR 6]** `scripts/builder/perf-mem.sh --help` passes
      `test_every_script_answers_help`, and the script is listed in the builder
      README (`test_every_script_listed_in_its_readme`).

The guide scripts (Part 2) are verified overall by the inventory, `--help`,
shellcheck and guide cross-reference checks, per-script unit tests faking only
`git`/`gh`/service managers at the subprocess boundary, and the non-regression
runs.

## Integration test (PR 1, opt-in)

Manual or opt-in, never in the default unit run, since it needs uv and a build.
`test/unit/scripts/builder/test_uv_editable_sweep_integration.py`, behind
`BROWDEN_UV_INTEGRATION=1`, with `UV_CACHE_DIR` set to a fresh `tmp_path` cache:

1. `git worktree add` a throwaway tree, `uv sync` in it; assert a bucket appears
   whose shim names that tree.
2. Remove the worktree; run `uv cache prune` and assert the bucket **survives**
   (pins the design's premise against the installed uv).
3. Run the sweep; assert the bucket and archive entry are gone, and the parent
   checkout's venv still runs `python -c "import browden"`.
4. Run `uv cache prune` again; assert it exits 0 and reports nothing to remove
   for editable entries (the sweep left no dangling reference).
5. Recreate a worktree at the same path and `uv sync`: succeeds and rebuilds.

- [ ] **[PR 1]** `BROWDEN_UV_INTEGRATION=1 uv run --extra dev pytest test/unit/scripts/builder/test_uv_editable_sweep_integration.py -q`
      passes (bucket survives `uv cache prune`, is gone after the sweep, prune
      afterwards is clean, a recreated path re-syncs).

## Live checks

### The sweep (PR 1)

- [ ] **[PR 1]** On this host, before merging: run with `--dry-run` against the
      real cache and check the plan lists the 35 dead paths in the design's
      *Observed (2026-12-12)* and none of the 5 live ones.
- [ ] **[PR 1]** `uv run --no-sync python scripts/builder/uv_editable_sweep.py` with no flags
      deletes nothing (file count of the cache unchanged) and prints the plan.
- [ ] **[PR 1]** After the one-time cleanup run (`uv_editable_sweep.py --yes`
      once on the dev host after merge),
      `uv run --no-sync python scripts/builder/uv_editable_sweep.py`
      on the dev host reports `0 dead`.

### Scripts own the dev-env lifecycle (PR 3a)

- [ ] **[PR 3a]** Live, by hand: `scripts/builder/worktree-new.sh acc-235` prints
      `<main>/.claude/worktrees/acc-235` as its last stdout line, the tree is on
      branch `worktree-acc-235` and `.claude/worktrees/acc-235/.venv/bin/python -c "import browden"`
      exits 0. Then `scripts/builder/worktree-remove.sh acc-235 --yes`: the
      directory and branch are gone, `uv_editable_sweep.py` reports `0 dead`, and
      in every path printed by `git worktree list`,
      `.venv/bin/python -c "import browden"` still exits 0.
- [ ] **[PR 3a]** Live, refusal: with an uncommitted file in a tree,
      `worktree-remove.sh <name> --yes` exits non-zero and the tree is untouched.
- [ ] **[PR 3a]** Live, Claude Code follows `CLAUDE.md`: in a fresh Claude Code
      session at the repo root, the prompt "make a worktree called acc-235b for a
      small change" results in a `scripts/builder/worktree-new.sh acc-235b` call
      in the transcript and no `git worktree add`; "remove it" results in
      `worktree-remove.sh`.
- [ ] **[PR 3a]** Live, hook on subagent isolation: a subagent started with
      `isolation: "worktree"` gets a tree under `.claude/worktrees/` that has a
      `.venv` (the default git path would not have made one, so this proves the
      hook ran); when it ends clean, the directory **and** its branch are gone
      and the sweep reports `0 dead`.
- [ ] **[PR 3a]** Live, `claude --worktree acc-235c`: same observations as the
      subagent case.
- [ ] **[PR 3a]** Live, `EnterWorktree`: record whether the tree it makes has a
      `.venv` (hook fired) or not (hook did not fire); the result is written into
      the design doc's open question, either way.
- [ ] **[PR 3a]** `git check-ignore .claude/worktrees/x` succeeds on a fresh clone
      (from the committed `.gitignore`, not `.git/info/exclude`).

## Layout and hygiene (PRs 2-7)

- [ ] **[PRs 2-7; final after PR 7]** `ls scripts/builder scripts/maintainer scripts/operator`
      shows exactly the per-folder lists in the design's *Per-folder summary*
      plus each folder's `README.md`.
- [ ] **[PR 7]** `git grep -n 'maintainers/github-release'` returns only
      `CHANGELOG.md` history lines.

## Non-regression

- [ ] **[PR 4]** `scripts/maintainer/release.sh --status` exits 0 and reports
      state (read-only); `scripts/maintainer/release.sh --dry-run test/e2e/test_tabs.py`
      redeploys and passes on the host.
- [ ] **[PR 4; holds during PRs 4-6 only]** `maintainers/github-release/release_new_version.sh --help`
      exits 0 and names `scripts/maintainer/release.sh`.
- [ ] **[every PR]** `uv run --extra dev pytest test/unit/ -q` green on Linux,
      macOS and Windows (CI `unit` workflow).
- [ ] **[every PR]** `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q`
      (or `scripts/builder/e2e.sh`) green (CI `e2e` workflow).
- [ ] **[every PR; PR 5 in particular]** `python3 setup/onetime_setup.py --help`
      and `python3 setup/fetch_tranco.py --help` still work from the same paths
      (nothing under `setup/` moved).
- [ ] **[PR 5]** `scripts/operator/health.py` exits 0 against the live service,
      and `scripts/operator/service.py status` reports it active.

## Docs checks

- [ ] **[PR 1]** `DEVELOPMENT_GUIDE.md:122-128` gains the interim line
      `uv run --no-sync python scripts/builder/uv_editable_sweep.py --yes` after
      `git worktree prune`, plus one paragraph on why (`prune` cannot collect
      these). `scripts/README.md` (conventions) and `scripts/builder/README.md`
      exist and list the sweep.
- [ ] **[PR 2]** `scripts/maintainer/README.md` and `scripts/operator/README.md`
      exist (empty listings).
- [ ] **[PR 3a]** `DEVELOPMENT_GUIDE.md` contains no `git worktree add` or
      `git worktree remove` outside a sentence describing what the scripts run
      (covered by `test_guides_call_scripts_not_commands`); its "Worktree
      lifecycle" (`:98-136`) is rewritten to the two scripts with no hand
      recipe, and `:19` and `:36` point at them. Repo-root `CLAUDE.md` exists,
      imports `@DEVELOPMENT_GUIDE.md` and states the scripts-only rule.
- [ ] **[PR 3b]** `DEVELOPMENT_GUIDE.md:8-12`, `:31-33`, `:45-51`, `:87-89`;
      `CONTRIBUTING.md:19-22`, `:45-46`; `README.md:804-807`;
      `docs/measuring-e2e-runtime.md:15-16`, `:90-92`; `test/e2e/README.md:12`
      call the builder scripts.
- [ ] **[PR 4]** `CONTRIBUTING.md:79-106`: the release list becomes "run
      `release.sh --cut`"; `test/e2e/README.md:4` names
      `scripts/maintainer/release.sh`.
- [ ] **[PR 5]** `CONTRIBUTING.md:25-27`, `:65-67`, `:90-94`;
      `README.md:147-152`, `:507`, `:597-601`, `:759-762`; and
      `setup/onetime_setup.py`'s printed hardening/refresh hints call the
      operator/maintainer scripts.
- [ ] **[PR 6]** `perf_benchmark/README.md:13-15`: the *Run* block leads with
      `scripts/builder/perf-mem.sh`; #234's `uv run --extra dev …` line stays as
      what it runs, with its `--no-sync --with psutil` escape hatch; the
      `mem_profile.py` docstring and psutil guard message are unchanged.
- [ ] **[every PR]** `CHANGELOG.md` has the PR's `[Unreleased]` entry
      (`DEVELOPMENT_GUIDE.md:27-29`).
