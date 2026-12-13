# #234 PR 3: `perf: re-run mem_profile after session reclaim`

**Issue:** #234 (closes #234) · **Design:** [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md) ·
**Test plan:** [../test-plans/234-perf-benchmark-teardown.md](../test-plans/234-perf-benchmark-teardown.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Once #233 has made sessions end on their last `close_tab`, re-run
`mem_profile.py` and commit a fresh result showing `browsers = 0` at `settle`
and zero refused closes, so `settle − idle` is a true teardown residual. No
code change is required (design: "After #233 merges"). If either number is
non-zero, that is a finding against #233, not the benchmark.

## Scope

**Files:** a new `perf_benchmark/results/<date>_<host>.md` from a post-#233
run, and a README sentence under *Leak signal* noting that `settle − idle` is a
true teardown residual from that result on. No code.

The design doc's *After #233 merges* section is updated to link this PR's
results file (see the test plan's docs checks).

## Tests it adds

None. The acceptance runs are the check: see the
[test plan, PR 3 benchmark runs after #233](../test-plans/234-perf-benchmark-teardown.md#pr-3-benchmark-runs-after-233-manual).
#233's own test plan names this benchmark re-run as its manual acceptance.

## CHANGELOG `[Unreleased]`, under *Changed*

> **Benchmark results re-taken after session reclaim (#233).** With sessions
> now ending on their last `close_tab`, `mem_profile.py`'s teardown residual
> is measured against a server with no sessions open. (#234)

## Depends on / blocks

**Depends on:** [#234 PR 1](234-pr1-honest-teardown.md) and all of #233
merged to `main` ([#233 PR 4](../prs/233-pr4-session-cap-reclaim.md), the
last of its four; see
[233-session-reclaim](../design/233-session-reclaim.md)).

Cross-plan:
- Independent of #235.
- If #236 has merged too, the run is unaffected: no `storage_sweep` is
  configured.

**Blocks:** nothing; closes #234.

## Size

Small. One results file and two docs lines.

## Done when

From the [test plan](../test-plans/234-perf-benchmark-teardown.md):

- All repo-wide checks pass (lock unchanged, ruff, unit with no new skips, e2e
  headless, CI `unit` and `e2e` green, no `browden/` diff, CHANGELOG entry
  present).
- `uv run --extra dev python perf_benchmark/mem_profile.py --sessions 3 --tabs 5 --churn 4`
  exits 0, with the `close_tab` row all `ok` (0 refusals), `browsers` `0` at
  `settle` and `churn_settle`, `teardown residual vs idle: USS … MB   FDs …`
  with no "sessions still open" text and no `retention vs sessions phase`
  line, and no "churn exercised tab lifecycles only" line.
- The residual FD delta is within ±2 of idle. Anything larger is reported on
  #233, not patched here.
- The `--sessions 20 --tabs 50` configuration (as in the issue's 2026-12-07
  run) gives `browsers` 0 at `settle`, and the USS residual is recorded in the
  PR for comparison with the issue's +7.3 MB.
- The design doc's *After #233 merges* section links this PR's results file.
