# #234 PR 2: `perf: add a concurrent-load benchmark`

**Issue:** #234 (ask 4) · **Design:** [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md) ·
**Test plan:** [../test-plans/234-perf-benchmark-teardown.md](../test-plans/234-perf-benchmark-teardown.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Add `perf_benchmark/load_test.py`: N asyncio workers calling tools in parallel
across profiles and tabs for a set duration, reporting per-tool latency
percentiles (p50/p90/p95/p99/max), throughput and `browser session busy`
counts per profile, with the server's CPU and memory sampled alongside (phase
`load`). A `/slow` page route makes the 10 s busy path reachable on demand. It
is the larger piece of #234 and has no dependency on #233, so it does not hold
up the teardown fix. No server change.

## Scope

Implementation steps (from the design's "PR 2: concurrent load mode"):

1. **`perf_benchmark/_bench.py`.** Add the `/slow?ms=` route to `_Handler`,
   with `ms` capped at, for example, 30000. Add `start_server()`.
2. **`perf_benchmark/load_test.py` (new).** Argument parsing, setup, workers,
   a `LatencyLog` (per-tool samples, `percentiles()`), and the report and
   results writer.
3. **`perf_benchmark/README.md`.** Add a *Concurrent load* section. In
   *Limitations*, replace "no sustained-RPS or latency load testing"
   (`README.md:77-78`).
4. **`.gitignore`.** Add the load CSV.
5. **`CHANGELOG.md`.** An `[Unreleased]` entry under *Added* (below).

### Files and functions

| File | Change |
|---|---|
| `perf_benchmark/_bench.py` | `_Handler` serves `/slow?ms=N` (sleep for `slow_ms(query)`, capped at 30000). `BENCH_ALLOWLIST` pins `infra.page_load_timeout_seconds`. New: `start_server()` context manager (harness + page server + allowlist + `BROWDEN_RELOAD_INTERVAL`), which `mem_profile.main` also adopts. |
| `perf_benchmark/load_test.py` (new) | `parse_mix`, `assign_workers(profiles, tabs, workers)`, `LatencyLog` (`record`, `percentiles` → p50/p90/p95/p99/max, `busy_by_profile`), `worker(session, target, mix, rng, deadline, clock, log)`, `setup(...)` (opens and navigates tabs, setup verdict through `OutcomeLog`), `render_report`, `write_results_md` (`<date>_<host>_load.md`), `main`. |
| `perf_benchmark/README.md` | *Concurrent load* section. *Limitations* bullet replaced. |
| `.gitignore` | `perf_benchmark/load_samples.csv`. |
| `test/unit/perf_benchmark/test_load_mix.py`, `test_load_assignment.py`, `test_latency_log.py`, `test_load_worker.py`, `test_slow_route.py` (new) | See Tests below. |
| `CHANGELOG.md` | Entry below. |

Design details this PR implements (shape `--profiles P --tabs-per-profile T
--workers W --duration S --mix …`, round-robin worker pinning, `--clients`
default `min(W, 4)`, seeded `random.Random`, `time.perf_counter()` latencies,
`statistics.quantiles` percentiles, results to
`perf_benchmark/results/<date>_<host>_load.md`, raw records in a gitignored
CSV) are in the design's Recommended design, "Concurrent load".

## Tests it adds

All under `test/unit/perf_benchmark/`; what each asserts is in the
[test plan, PR 2 unit tests](../test-plans/234-perf-benchmark-teardown.md#pr-2-unit-tests-testunitperf_benchmark).

- `test_load_mix.py`: `test_parse_mix_weights`, `test_seeded_choice_is_reproducible`.
- `test_load_assignment.py`: `test_round_robin_pinning`,
  `test_more_workers_than_profiles_share_a_lock`.
- `test_latency_log.py`: `test_percentiles_on_fixed_samples`,
  `test_single_sample_and_empty_tool`, `test_busy_counted_per_profile`.
- `test_load_worker.py`: `test_worker_stops_at_deadline_with_fake_clock`,
  `test_busy_every_kth_call_is_reported`, `test_setup_failure_stops_before_load`.
- `test_slow_route.py`: `test_slow_ms_parsing_and_cap`, `test_slow_route_delays`.

Plus the manual load runs (contention without busy; busy path reached).

## CHANGELOG `[Unreleased]`, under *Added*

> **A concurrent-load benchmark, `perf_benchmark/load_test.py`.** It runs N
> workers calling tools in parallel across profiles and tabs for a set
> duration, and reports per-tool latency percentiles (p50/p90/p95/p99/max),
> throughput and `browser session busy` counts per profile, with the server's
> CPU and memory sampled alongside. A `/slow` page route makes the 10 s busy
> path reachable on demand. (#234)

## Depends on / blocks

**Depends on:** [#234 PR 1](234-pr1-honest-teardown.md) (`_bench.py`,
`classify`, `OutcomeLog`).

**Blocks:** nothing. (Its merge flips the design doc's **Status** to
`implemented`; see the test plan's docs checks.)

Cross-plan:
- **#233:** independent. The load mode never closes tabs, and #233's idle
  retirement needs `IDLE_TTL_SECONDS` (3600 s) of idleness, which a run never
  reaches. If #233 merges first, `SessionEndedError` maps to `tab_gone`, which
  the report already counts.
- **#235, #236:** independent. ([#235 PR 6](235-pr6-perf-mem-wrapper.md) needs only PR 1, and #235 plans no
  wrapper for `load_test.py`.)

## Size

Medium. About 280 lines of code and 200 of tests.

## Done when

From the [test plan](../test-plans/234-perf-benchmark-teardown.md):

- All repo-wide checks pass (lock unchanged, ruff, unit with no new skips, e2e
  headless, CI `unit` and `e2e` green, no `browden/` diff, CHANGELOG entry
  present).
- Every PR 2 unit test above is present and passes.
- The PR 2 manual runs are pasted into the PR and match: `--profiles 2
  --tabs-per-profile 2 --workers 8 --duration 30` exits 0 with the per-tool
  columns, throughput in calls/s, `busy: 0` for both profiles and a `load`
  sampler row; `--profiles 1 --tabs-per-profile 4 --workers 4 --mix
  navigate_slow=1 --slow-ms 4000 --duration 40` reports `busy` > 0, a
  `navigate_slow` p95 ≥ 4000 ms, and exits 0; the `_load.md` results file is
  written and `perf_benchmark/load_samples.csv` is written and ignored by git.
- Non-regression items hold for `mem_profile.py` (PRs 1–2).
- Docs: README has a *Concurrent load* section (arguments, `/slow` route, how
  to reach the busy path, what p50/p95 and busy counts mean) and *Limitations*
  no longer says there is no latency load testing. The design doc's
  **Status** reads `implemented` once this PR merges.
