# #234 PR 1: `perf: make mem_profile's self-check and teardown residual honest`

**Issue:** #234 (asks 1–3) · **Design:** [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md) ·
**Test plan:** [../test-plans/234-perf-benchmark-teardown.md](../test-plans/234-perf-benchmark-teardown.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Make `perf_benchmark/mem_profile.py` check every tool result (raised errors and
`{"error": …}` envelopes alike), fail a broken run, measure live browsers from
the server's process tree, label the teardown residual honestly while sessions
are still open, give churn one profile per iteration, and fix the documented
run command (`uv run --extra dev …`) with a psutil import guard. No server
change: this PR does not touch `browden/`.

## Scope

Implementation steps (from the design's "PR 1: teardown, checked results,
psutil"):

1. **`perf_benchmark/_bench.py` (new).** Move `BENCH_ALLOWLIST`, `PAGE_HTML`,
   `_Handler`, `_cpu_model`, `_mem_type`, `machine_info` and `Sampler` out of
   `mem_profile.py` unchanged. Add:
   - `Outcome` (an enum) and `classify(result) -> tuple[Outcome, str | None]`.
   - `OutcomeLog`, which counts `(phase, tool, outcome)`, keeps the first error
     text per bucket and renders the self-check table.
   - `count_browsers(pid) -> int | None`, the direct-children probe.
     `psutil.Error` returns `None`.
   - A `_import_psutil()` guard that exits with the `uv run --extra dev`
     instruction.
2. **`Sampler._run`.** Add the `browsers` column from `count_browsers`.
   `write_csv` picks it up from the row keys.
3. **`mem_profile.drive`.**
   - Route every `call_tool` through `call(s, log, phase, tool, args)`.
   - Replace the `nav_errors` / `dom_found` bookkeeping with `OutcomeLog`,
     keeping `dom_found` as the content check it is.
   - Give churn per-iteration profile dirs under `--churn-mode session`.
   - Return the `OutcomeLog` in the workload dict.
4. **`Sampler.summarize`.** Move the computation into a free function,
   `summarize(rows, phase_order, expected_sessions)`, so it can be tested on
   plain rows. `Sampler.summarize` calls it. Compute `browsers_at_settle`; the
   calibration check against `--sessions` at the `sessions` phase;
   `residual_vs_idle`, plus `residual_vs_sessions` when browsers are still
   open. Change the printed lines and the memray hint as described in the
   design's Recommended design. Return all of it in the summary dict.
5. **`write_results_md`.** Render the outcome table in place of the one-line
   workload check; add a `browsers` column to the per-phase table; write the
   residual paragraph from the new summary fields; add an "INVALID RUN"
   heading when the self-check failed.
6. **`main`.** Size `max_browser_sessions` for the churn sessions. Exit
   non-zero on a failed self-check, after writing the CSV and results file, so
   a broken run still leaves its evidence.
7. **`perf_benchmark/README.md`.** Change the Run command to `--extra dev`.
   Rewrite the *Output* residual bullet (`:27-29`), the *Phases* churn sentence
   (`:45-47`) and the *Leak signal* bullet (`:57-59`) to say what is measured
   while sessions cannot be ended, and what changes after #233. Document the
   outcome table and the `browsers` column.
8. **`perf_benchmark/results/2026-07-19_buddy-Virtual-Machine.md`.** Leave the
   numbers alone. Append one sentence noting that its residual was taken with
   all 3 sessions still open (#234). A committed result should not keep
   pointing at memray for a non-leak.
9. **`CHANGELOG.md`.** An `[Unreleased]` entry under *Fixed* (below).

### Files and functions

| File | Change |
|---|---|
| `perf_benchmark/_bench.py` (new) | `_import_psutil()` guard. Moved unchanged: `BENCH_ALLOWLIST` (now takes `max_sessions` for `--sessions + --churn + 2`), `PAGE_HTML`, `_Handler`, `_cpu_model`, `_mem_type`, `machine_info`, `Sampler` (gains the `browsers` column in `_run`). New: `Outcome`, `classify`, `OutcomeLog` (`record`, `verdict`, `render`), `count_browsers`, `summarize(rows, phase_order, expected_sessions)`. |
| `perf_benchmark/mem_profile.py` | The guard runs before any third-party import. Imports from `_bench`. `drive()` gains `call()`, routes every tool call through it, adds per-iteration churn profiles, and takes `--churn-mode`. `--inject-bad-close` added. `Sampler.summarize` delegates to `summarize()`. `write_results_md` gets the outcome table, `browsers` column, two-line residual and INVALID RUN header. `main` exits 1 on a failed verdict (after writing the files) and exits 2 from the psutil guard. Docstring run command updated. |
| `perf_benchmark/README.md` | Run command, Output, Phases, Leak signal, Limitations (see the test plan's docs checks). |
| `perf_benchmark/results/2026-07-19_buddy-Virtual-Machine.md` | One appended note: residual taken with 3 sessions open (#234). |
| `test/unit/perf_benchmark/test_classify.py`, `test_outcome_log.py`, `test_drive.py`, `test_summarize.py`, `test_count_browsers.py`, `test_psutil_guard.py` (new) | See Tests below. |
| `CHANGELOG.md` | Entry below. |

Unit tests import the benchmark modules the way
`test/unit/test_e2e_progress.py:11` imports the e2e helpers, by putting
`perf_benchmark/` on `sys.path`. No `__init__.py` and no packaging change.

## Tests it adds

All under `test/unit/perf_benchmark/`; what each asserts is in the
[test plan, PR 1 unit tests](../test-plans/234-perf-benchmark-teardown.md#pr-1-unit-tests-testunitperf_benchmark).

- `test_classify.py`: `test_raised_last_tab_refusal_is_raised`,
  `test_busy_envelope_is_busy`, `test_busy_envelope_with_id_is_busy`,
  `test_tab_gone_envelope_is_tab_gone`, `test_other_envelope_is_envelope_error`,
  `test_success_shapes_are_ok`, `test_non_json_text_is_ok_not_crash`.
- `test_outcome_log.py`: `test_last_tab_refusal_tolerated_in_close_and_churn`,
  `test_second_refusal_same_profile_fails`, `test_envelope_in_close_fails`,
  `test_any_error_outside_close_fails`, `test_first_error_text_kept_per_bucket`.
- `test_drive.py`: `test_pre_233_contract_counts_one_refusal_per_session`,
  `test_post_233_contract_has_no_refusals`, `test_inject_bad_close_fails_the_run`,
  `test_busy_in_dom_fails_the_run`, `test_churn_session_mode_uses_distinct_profiles`,
  `test_every_call_goes_through_the_log`.
- `test_summarize.py`: `test_sessions_open_labels_residual`,
  `test_no_sessions_open_is_plain_teardown_residual`,
  `test_calibration_mismatch_is_unreliable`,
  `test_missing_browsers_column_is_unreliable`,
  `test_results_md_invalid_run_header`.
- `test_count_browsers.py`: `test_non_chrome_child_not_counted`,
  `test_dead_pid_returns_none`.
- `test_psutil_guard.py`: `test_missing_psutil_prints_uv_command`.

Plus the manual benchmark runs before #233 (normal run, deliberately failing
close, psutil missing, old churn still available).

## CHANGELOG `[Unreleased]`, under *Fixed*

> **`perf_benchmark/mem_profile.py` no longer reports live sessions as a
> teardown residual.** Its close phase relied on `close_tab` ending each
> session, but the last tab of a session is refused, so `settle` measured N
> open Chromes. The benchmark now checks every tool result (raised errors and
> `{"error": …}` envelopes alike) and fails a broken run with an "INVALID RUN"
> results file. It counts live browsers from the server's process tree, and
> labels the residual "N sessions still open" next to a settle-vs-sessions
> retention line. Churn uses one profile per iteration. The documented command
> is now `uv run --extra dev …`, and a missing `psutil` prints that command
> instead of a traceback. (#234)

## Depends on / blocks

**Depends on:** nothing. Branch from `main`.

**Blocks:**
- [#234 PR 2](234-pr2-concurrent-load.md) (needs `_bench.py`, `classify`,
  `OutcomeLog`).
- [#234 PR 3](234-pr3-rerun-after-reclaim.md).
- [#235 PR 6](235-pr6-perf-mem-wrapper.md) depends on this PR.

Cross-plan:
- **#233 (session reclaim):** merge this **before
  [#233 PR 2](../prs/233-pr2-retire-primitive.md)** (the first #233
  PR that changes close behaviour), as
  [233-session-reclaim](../design/233-session-reclaim.md) asks, so the pre-fix
  acceptance run exists. No code coupling. The classifier ignores #233's new
  `session_ended` field.
- **#235 (scripting the guides, uv editable sweep):**
  [#235 PR 6](235-pr6-perf-mem-wrapper.md) depends on this
  PR. It adds `scripts/builder/perf-mem.sh` (which runs exactly this PR's
  `uv run --extra dev python perf_benchmark/mem_profile.py "$@"`) and makes it
  the lead line of the README *Run* block. This PR owns the command's spelling,
  the module docstring and the psutil guard's message; #235 PR 6 leaves those
  and the escape-hatch line as they are. Otherwise independent.
- **#236 (profile-storage sweep):** independent. The bench allowlist has no
  `profiles:` section, so no `storage_sweep` runs on the bench's `/tmp`
  profiles. No ordering needed.

## Size

Medium. About 300 lines of benchmark code (≈150 of it moved, not new), about
250 lines of tests, and about 60 lines of README/CHANGELOG. One reviewer pass.

## Done when

From the [test plan](../test-plans/234-perf-benchmark-teardown.md):

- All repo-wide checks pass (lock unchanged, ruff, unit with no new skips, e2e
  headless, CI `unit` and `e2e` green, no `browden/` diff, CHANGELOG entry
  present).
- Every PR 1 unit test above is present and passes.
- The four PR 1 manual benchmark runs (before #233) are pasted into the PR and
  match: normal run exits 0 with 3 refused closes, `browsers` 3 at
  `sessions`/`close`/`settle` and 7 at `churn_settle`, the "sessions still
  open" and `retention vs sessions phase` lines, and the churn line;
  `--inject-bad-close` exits 1 with an INVALID RUN results file and the CSV
  still written; `uv run --isolated` exits 2 with the instruction and no
  `Traceback`; `--churn-mode tab --churn 4` gives `browsers` 4 at
  `churn_settle`.
- Non-regression items hold (phase names/order, CSV columns with `browsers`
  added at the end, results filename pattern, unchanged defaults, no
  `test/e2e/` diff, 2026-07-19 results file additions only, `pyproject.toml`
  unchanged).
- Docs checks for PR 1 hold: README *Run* and docstring command plus escape
  hatch, *Output* (outcome table, verdict, INVALID RUN, exit codes 0/1/2,
  `browsers`), *Output*/*Leak signal* residual wording, *Phases* churn modes,
  `--inject-bad-close` documented.
