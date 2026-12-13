# #235 PR 2: `scripts/{builder,maintainer,operator}/` layout and inventory test

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Put the three-folder `scripts/` layout in place and add the checks that keep
each folder's README and the guides in step with the scripts, so every later
scripting PR is held to them.

## Scope

**Creates:**
- `scripts/maintainer/README.md`, `scripts/operator/README.md` (empty listings).
- `test/unit/scripts/test_scripts_inventory.py`: README listing, `--help` and
  guide cross-reference checks.
- A `shellcheck` step in `.github/workflows/unit.yml`'s lint job.

**Rewrites guide text:** none.

Conventions the tests enforce (from the design's *The three folders*): every
script answers `--help` (exit 0, usage on stdout) and exits non-zero on failure;
each folder's `README.md` lists every script in it, one line of what it does
and the guide section it replaces.

## Tests it adds

What each asserts is in the
[test plan, inventory and guide cross-reference](../test-plans/235-dev-env-lifecycle-and-scripts.md#inventory-and-guide-cross-reference-pr-2).

- `test/unit/scripts/test_scripts_inventory.py`:
  `test_every_script_listed_in_its_readme`, `test_every_readme_entry_exists`,
  `test_every_script_answers_help`, `test_guides_call_scripts_not_commands`.
- CI: `shellcheck` over `scripts/**/*.sh`.

## CHANGELOG `[Unreleased]`

> Added the `scripts/{builder,maintainer,operator}/` layout and a test that
> keeps each folder's README and the guides in step with the scripts.

## Depends on / blocks

**Depends on:** [#235 PR 1](235-pr1-uv-editable-sweep.md).

**Blocks:**
- [#235 PR 3a](235-pr3a-worktree-lifecycle-scripts.md) (depends on 1, 2).
- [#235 PR 3b](235-pr3b-builder-guide-scripts.md).
- [#235 PR 4](235-pr4-move-release-script.md).
- [#235 PR 6](235-pr6-perf-mem-wrapper.md) (also needs [#234 PR 1](234-pr1-honest-teardown.md)).

## Size

S.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- `test_every_script_listed_in_its_readme` and `test_every_readme_entry_exists`
  pass.
- `test_every_script_answers_help`: each script run with `--help` exits 0 and
  prints a line starting `usage:` (bash scripts skipped on Windows, as the
  release tests already are).
- `test_guides_call_scripts_not_commands` passes.
- CI lint job: `shellcheck scripts/builder/*.sh scripts/maintainer/*.sh` exits
  0; `uv run --extra dev ruff check .` exits 0.
- `scripts/maintainer/README.md` and `scripts/operator/README.md` exist.
- Unit (Linux, macOS, Windows) and headless e2e suites green; CHANGELOG entry
  present.
