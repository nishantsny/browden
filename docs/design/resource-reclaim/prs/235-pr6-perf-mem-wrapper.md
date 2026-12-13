# #235 PR 6: `scripts/builder/perf-mem.sh`

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Give the memory benchmark one spelling: a thin wrapper,
`scripts/builder/perf-mem.sh [knobs]`, that runs
`uv run --extra dev python perf_benchmark/mem_profile.py "$@"`.
`perf_benchmark/mem_profile.py` stays beside its committed `results/`.

## Scope

**Creates:** `scripts/builder/perf-mem.sh`.

**Rewrites guide text:** `perf_benchmark/README.md:13-15`: the *Run* block leads
with `scripts/builder/perf-mem.sh`; #234's `uv run --extra dev …` line stays as
what it runs, with its `--no-sync --with psutil` escape hatch. The
`mem_profile.py` docstring and psutil guard message are #234's and unchanged.

## Tests it adds

See the
[test plan, perf-mem wrapper](../test-plans/235-dev-env-lifecycle-and-scripts.md#perf-mem-wrapper-pr-6).

- `--help` (via `test_every_script_answers_help`); listed in the builder README
  (`test_every_script_listed_in_its_readme`).

## CHANGELOG `[Unreleased]`

> Added `scripts/builder/perf-mem.sh`.

## Depends on / blocks

**Depends on:** [#235 PR 2](235-pr2-scripts-layout-inventory.md) and
**[#234 PR 1](../prs/234-pr1-honest-teardown.md)**, which rewrites
`perf_benchmark/README.md:13-15` and owns the command spelling, the
`mem_profile.py` docstring and the psutil guard's message. This PR only adds
the script call above #234's line.

**Blocks:** nothing in this plan.

## Size

S.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- `scripts/builder/perf-mem.sh --help` exits 0 with a `usage:` line, and the
  script is listed in `scripts/builder/README.md`.
- `test_guides_call_scripts_not_commands` passes for `perf_benchmark/README.md`
  (`perf_benchmark/mem_profile.py` appears only with the script call).
- `perf_benchmark/README.md` *Run* block leads with the script; #234's line,
  escape hatch, docstring and guard message unchanged.
- shellcheck and ruff clean; unit and headless e2e green; CHANGELOG entry
  present.
