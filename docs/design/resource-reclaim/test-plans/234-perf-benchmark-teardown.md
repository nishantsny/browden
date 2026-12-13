# #234 test plan and acceptance spec: perf benchmark teardown

**Issue:** #234 · **Design:** [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md) ·
**Master plan:** [../README.md](../README.md) ·
**PRs:** [PR 1](../prs/234-pr1-honest-teardown.md),
[PR 2](../prs/234-pr2-concurrent-load.md),
[PR 3](../prs/234-pr3-rerun-after-reclaim.md)

Every item is tagged with the PR that delivers it. Every box must be ticked
before #234 closes. Commands run from the repo root of the PR's worktree.
"Exit 0" means `echo $?` prints `0` right after.

## Approach

- The benchmark has no tests today. New unit tests go under
  `test/unit/perf_benchmark/`. CI already installs `--extra dev`, so psutil and
  mcp are importable.
- Unit tests import the benchmark modules the way
  `test/unit/test_e2e_progress.py:11` imports the e2e helpers, by putting
  `perf_benchmark/` on `sys.path`. No `__init__.py` and no packaging change.
- Per `review_rules/fake-only-external-boundaries`, the fakes sit at the MCP
  transport and the clock, never at a helper of the code under test.
- Per `review_rules/offline-and-deterministic-tests`, nothing launches Chrome
  or opens a socket.
- **`classify` fakes** are real `mcp.types.CallToolResult` objects, built the
  way the server builds them, not stand-ins. The busy expectation is built
  from `SessionBusyError(10).envelope` itself, so the wording cannot drift.
- **`drive()` end to end** runs against a fake `ClientSession` that implements
  only `initialize()` and `call_tool(name, args)`, the MCP client API, and
  scripts responses to mirror the server's contract (pre-#233: last tab per
  profile refused, other tabs closed; post-#233: every close succeeds).
  `hold` is set to 0, so there is no sleeping.
- **`Sampler.summarize`**: step 4 makes the computation a free function,
  `summarize(rows, phase_order, expected_sessions)`, which `Sampler.summarize`
  calls with its own rows. The tests pass rows to it directly and never set
  `Sampler._rows`.
- **`count_browsers`**: the test spawns a real short-lived child process
  (`subprocess.Popen` of `sys.executable` running a sleeping script file from
  `tmp_path`) and asserts the probe's name filter excludes it. A positive
  match is left to the calibration check at run time, since faking psutil
  would test the fake.
- **psutil guard**: the guard is the script's first third-party import, so it
  is tested by running the script under `sys.executable -S`, which leaves out
  site-packages. Nothing installed is hidden or patched.
- **PR 2 worker loop**: the fake `ClientSession.call_tool` advances an
  injected fake clock and returns a scripted busy envelope every k-th call.
  The duration loop takes the clock as a parameter, so there is no real
  `asyncio.sleep`.

## Repo-wide checks (every PR: PR 1, PR 2, PR 3)

- [ ] `uv sync --locked --extra dev` succeeds. `pyproject.toml` and `uv.lock`
      are unchanged by PRs 1–3, so `git diff --stat origin/main -- pyproject.toml uv.lock`
      prints nothing.
- [ ] `uv run --extra dev ruff check .` exits 0.
- [ ] `uv run --extra dev pytest test/unit/ -q` exits 0, with no new skips
      (`-rs` lists none under `test/unit/perf_benchmark/`).
- [ ] `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` exits 0. PRs
      1–2 don't touch the server, so this is a non-regression check on the
      shared `test/e2e/mcp_harness.py` import path.
- [ ] No type checker is configured in this repo (none in `pyproject.toml`
      or `.github/workflows/`), so there is no type-check gate to pass. None is
      added by this work.
- [ ] CI's `unit` and `e2e` workflows are green on the PR.
- [ ] `git diff --stat origin/main -- browden/` prints nothing (no server
      change in PRs 1–3).
- [ ] `CHANGELOG.md` has the PR's entry, verbatim in substance, under
      `## [Unreleased]`.

## PR 1: unit tests (`test/unit/perf_benchmark/`)

All delivered by [PR 1](../prs/234-pr1-honest-teardown.md).

- [ ] **[PR 1]** `test_classify.py::test_raised_last_tab_refusal_is_raised`:
      `CallToolResult(is_error=True, content=[TextContent("Cannot close the last tab")])`
      → `(Outcome.raised, "Cannot close the last tab")`.
- [ ] **[PR 1]** `test_classify.py::test_busy_envelope_is_busy`: a result whose
      text is `json.dumps(SessionBusyError(10).envelope)` → `Outcome.busy`. The
      expectation is built from the real class, so a server rewording fails
      here.
- [ ] **[PR 1]** `test_classify.py::test_busy_envelope_with_id_is_busy`: the
      same with `"id"` merged in (the `_tool` shape, `server.py:243`) →
      `Outcome.busy`.
- [ ] **[PR 1]** `test_classify.py::test_tab_gone_envelope_is_tab_gone`:
      `tab_gone_envelope("ns-h")` → `Outcome.tab_gone`.
- [ ] **[PR 1]** `test_classify.py::test_other_envelope_is_envelope_error`:
      `{"error": "invalid CSS selector: x", "id": "ns-h"}` and the unknown-id
      envelope → `Outcome.envelope_error`, with the error text returned.
- [ ] **[PR 1]** `test_classify.py::test_success_shapes_are_ok` (parametrized):
      a JSON dict without `"error"`, a JSON list (the `list_tabs` shape), an
      `ImageContent`, and `{"closed": id, "session_ended": true}` (the post-#233
      shape) → `Outcome.ok`.
- [ ] **[PR 1]** `test_classify.py::test_non_json_text_is_ok_not_crash`: plain
      text with `is_error=False` → `Outcome.ok`, no exception.
- [ ] **[PR 1]** `test_outcome_log.py::test_last_tab_refusal_tolerated_in_close_and_churn`
      (parametrized over both phases): one refusal per profile → verdict
      passes, and `render()` shows the refusal count.
- [ ] **[PR 1]** `test_outcome_log.py::test_second_refusal_same_profile_fails`:
      two last-tab refusals on one profile in `close` → verdict fails.
- [ ] **[PR 1]** `test_outcome_log.py::test_envelope_in_close_fails`: one
      `envelope_error` in `close` → verdict fails, and its text is named.
- [ ] **[PR 1]** `test_outcome_log.py::test_any_error_outside_close_fails`
      (parametrized over `sessions`, `tabs`, `navigate`, `screenshot`, `dom` ×
      `raised`, `busy`, `tab_gone`, `envelope_error`) → verdict fails. (Covers
      the design's "the same refusal in `navigate` fails; a busy envelope in
      `dom` fails".)
- [ ] **[PR 1]** `test_outcome_log.py::test_first_error_text_kept_per_bucket`:
      three different errors in one `(phase, tool, outcome)` bucket →
      `render()` shows the first, with count 3.
- [ ] **[PR 1]** `test_drive.py::test_pre_233_contract_counts_one_refusal_per_session`:
      a fake `ClientSession` (`initialize`, `call_tool` only) that refuses the
      last tab per profile, run with `--sessions 3 --tabs 2 --churn 0 --hold 0`
      → `sessions` refusals in `close`, verdict passes, every phase's tool
      calls recorded.
- [ ] **[PR 1]** `test_drive.py::test_post_233_contract_has_no_refusals`: a
      fake that closes every tab and returns `session_ended: true` on each
      profile's last → zero refusals, verdict passes.
- [ ] **[PR 1]** `test_drive.py::test_inject_bad_close_fails_the_run`: pre-233
      fake, `--inject-bad-close` → one `envelope_error` in `close`, verdict
      fails.
- [ ] **[PR 1]** `test_drive.py::test_busy_in_dom_fails_the_run`: the fake
      returns the busy envelope for one `query_selector_all` → verdict fails.
- [ ] **[PR 1]** `test_drive.py::test_churn_session_mode_uses_distinct_profiles`:
      `--churn 4 --churn-mode session` → the fake sees 4 distinct
      `profile_dir`s in churn's `new_blank_tab` calls. `--churn-mode tab` → 1.
- [ ] **[PR 1]** `test_drive.py::test_every_call_goes_through_the_log`: the
      number of `call_tool` calls the fake received equals `OutcomeLog`'s
      total.
- [ ] **[PR 1]** `test_summarize.py::test_sessions_open_labels_residual`: rows
      with `browsers` 3 at `settle` and `sessions`, `expected_sessions=3` → the
      residual text contains `(3 sessions still open — not a retention signal)`,
      `residual_vs_sessions` is present, and the memray hint follows only the
      `retention vs sessions phase` line.
- [ ] **[PR 1]** `test_summarize.py::test_no_sessions_open_is_plain_teardown_residual`:
      `browsers` 0 at `settle` → text contains `teardown residual vs idle` and
      the memray hint, and no `retention vs sessions phase` line.
- [ ] **[PR 1]** `test_summarize.py::test_calibration_mismatch_is_unreliable`:
      `browsers` 2 at `sessions` with `expected_sessions=3` → `unreliable on
      this host`, and neither residual is labelled from `browsers`.
- [ ] **[PR 1]** `test_summarize.py::test_missing_browsers_column_is_unreliable`:
      `browsers` `None` throughout (probe failed) → `unreliable on this host`,
      no exception.
- [ ] **[PR 1]** `test_summarize.py::test_results_md_invalid_run_header`:
      `write_results_md` to `tmp_path` with a failed verdict → the file's first
      heading line is `# INVALID RUN — …`, and the outcome table is present.
- [ ] **[PR 1]** `test_count_browsers.py::test_non_chrome_child_not_counted`:
      the test spawns `sys.executable <tmp_path>/sleeper.py` as its own child →
      `count_browsers(os.getpid()) == 0`. The child is reaped in `finally`.
- [ ] **[PR 1]** `test_count_browsers.py::test_dead_pid_returns_none`: the pid
      of a child that has already exited and been waited on → `None`.
- [ ] **[PR 1]** `test_psutil_guard.py::test_missing_psutil_prints_uv_command`:
      `subprocess.run([sys.executable, "-S", "perf_benchmark/mem_profile.py"])`
      → exit code 2. Stderr contains
      `uv run --extra dev python perf_benchmark/mem_profile.py`, and contains
      no `Traceback`.

## PR 1: benchmark runs (manual, before #233; paste the output into the PR)

All delivered by [PR 1](../prs/234-pr1-honest-teardown.md).

- [ ] **[PR 1] Normal run.** `uv run --extra dev python perf_benchmark/mem_profile.py --sessions 3 --tabs 5 --churn 4`
      exits 0. Its output:
  - [ ] shows an outcome table with `close_tab … raised 3` (one per
        session), `verdict: PASS`, and no other non-ok cell;
  - [ ] has a `browsers` column reading `3` at `sessions`, `settle` and
        `close`, and `7` at `churn_settle` (3 + 4 churn profiles);
  - [ ] prints `teardown residual vs idle: USS … MB   FDs … (3 sessions still open — not a retention signal)`;
  - [ ] prints, on the next line, `retention vs sessions phase: USS … MB   FDs …`,
        followed by the memray hint;
  - [ ] prints `churn exercised tab lifecycles only (sessions are not ended by close_tab on this server)`.
- [ ] **[PR 1] Deliberately failing close.** The same command plus
      `--inject-bad-close` exits 1. Output shows `close_tab … envelope_error 1`
      with the `unknown id` text and `verdict: FAIL`. The results file
      `perf_benchmark/results/<date>_<host>.md` begins with `# INVALID RUN`,
      and `perf_benchmark/mem_samples.csv` is still written.
- [ ] **[PR 1] psutil missing.** `uv run --isolated python perf_benchmark/mem_profile.py`
      (a throwaway env with the project's runtime dependencies and no `dev`
      extra) exits 2 and prints the `uv run --extra dev …` instruction, with
      no `Traceback`.
- [ ] **[PR 1] Old churn still available.** `--churn-mode tab --churn 4` →
      `browsers` at `churn_settle` is `4` (3 + the one churn profile).

## PR 2: unit tests (`test/unit/perf_benchmark/`)

All delivered by [PR 2](../prs/234-pr2-concurrent-load.md).

- [ ] **[PR 2]** `test_load_mix.py::test_parse_mix_weights`:
      `"navigate=1,query_selector_all=3"` → those weights. An unknown tool
      name, a zero or negative weight, or an empty mix raises `SystemExit`
      naming the problem.
- [ ] **[PR 2]** `test_load_mix.py::test_seeded_choice_is_reproducible`: the
      same seed → the same tool sequence over 100 draws, and the frequencies
      are within ±10% of the weights over 10 000 draws.
- [ ] **[PR 2]** `test_load_assignment.py::test_round_robin_pinning`: P=2,
      T=2, W=5 → workers pinned to `(p0,t0),(p0,t1),(p1,t0),(p1,t1),(p0,t0)`.
- [ ] **[PR 2]** `test_load_assignment.py::test_more_workers_than_profiles_share_a_lock`:
      W > P → some profile has ≥ 2 workers. W ≤ P×T → no tab has 2 workers.
- [ ] **[PR 2]** `test_latency_log.py::test_percentiles_on_fixed_samples`:
      samples 1…100 ms → p50 50.5, p90 90.1, p95 95.05, p99 99.01, max 100
      (`statistics.quantiles(n=100, method="inclusive")`), so p95 is reported.
- [ ] **[PR 2]** `test_latency_log.py::test_single_sample_and_empty_tool`: one
      sample → every percentile equals it. No samples → the row renders `n=0`
      and `–`, with no exception.
- [ ] **[PR 2]** `test_latency_log.py::test_busy_counted_per_profile`: records
      with `Outcome.busy` on two profiles → `busy_by_profile` matches, and the
      overall busy rate equals busy ÷ total.
- [ ] **[PR 2]** `test_load_worker.py::test_worker_stops_at_deadline_with_fake_clock`:
      a fake clock that the fake `ClientSession.call_tool` advances by 0.25 s
      per call, with a 10 s deadline → exactly 40 calls, and latencies are all
      250 ms. No real `asyncio.sleep`.
- [ ] **[PR 2]** `test_load_worker.py::test_busy_every_kth_call_is_reported`:
      the fake returns the real busy envelope on every 4th call → the report's
      busy count is `calls // 4`, and those calls are not in the ok latencies.
- [ ] **[PR 2]** `test_load_worker.py::test_setup_failure_stops_before_load`:
      the fake refuses one setup `navigate` → `main` exits 1 before any worker
      starts, and the report says which setup call failed.
- [ ] **[PR 2]** `test_slow_route.py::test_slow_ms_parsing_and_cap`: the public
      `slow_ms(query)` used by `_Handler` → `"ms=200"` gives 200,
      `"ms=999999"` gives 30000, and a missing or non-integer `ms` gives 0.
- [ ] **[PR 2]** `test_slow_route.py::test_slow_route_delays`: `_Handler`
      served on `127.0.0.1:0` in-process. `/slow?ms=200` responds after ≥ 0.2 s
      with the bench page. `/` responds immediately with the unchanged page.

## PR 2: benchmark run (manual; paste the output into the PR)

All delivered by [PR 2](../prs/234-pr2-concurrent-load.md).

- [ ] **[PR 2] Contention without busy.** `uv run --extra dev python perf_benchmark/load_test.py --profiles 2 --tabs-per-profile 2 --workers 8 --duration 30`
      exits 0. Its report:
  - [ ] has a per-tool row with `n`, `ok`, `busy`, `err`, `p50`, `p90`,
        `p95`, `p99` and `max`;
  - [ ] shows overall throughput in calls/s;
  - [ ] shows `busy: 0` for both profiles;
  - [ ] has a `load` phase row from the sampler.
- [ ] **[PR 2] Busy path reached.** `… --profiles 1 --tabs-per-profile 4 --workers 4 --mix navigate_slow=1 --slow-ms 4000 --duration 40`
      reports `busy` > 0 on that profile. The `navigate_slow` p95 is ≥ 4000
      ms. The run exits 0, because busy is a measured outcome in load mode,
      not a broken run. (The design's shorter form of this check was
      `load_test.py --profiles 1 --workers 4 --mix navigate_slow=1 --slow-ms 4000 --duration 30`,
      showing non-zero busy.)
- [ ] **[PR 2]** `perf_benchmark/results/<date>_<host>_load.md` is written.
      `perf_benchmark/load_samples.csv` is written and is ignored by git
      (`git status --porcelain` doesn't list it).

## PR 3: benchmark runs after #233 (manual)

All delivered by [PR 3](../prs/234-pr3-rerun-after-reclaim.md). This re-run
is also #233's manual acceptance.

- [ ] **[PR 3]** `uv run --extra dev python perf_benchmark/mem_profile.py --sessions 3 --tabs 5 --churn 4`
      exits 0. Its output:
  - [ ] shows the `close_tab` row as all `ok` (0 refusals);
  - [ ] shows `browsers` `0` at `settle` and `churn_settle`;
  - [ ] prints `teardown residual vs idle: USS … MB   FDs …` with no
        "sessions still open" text and no `retention vs sessions phase` line;
  - [ ] does not print the "churn exercised tab lifecycles only" line.
- [ ] **[PR 3]** The residual FD delta is within ±2 of idle. Anything larger
      is reported on #233, not patched here.
- [ ] **[PR 3]** The same `--sessions 20 --tabs 50` configuration as the
      issue's 2026-12-07 run: `browsers` 0 at `settle`, and the USS residual
      is recorded in the PR for comparison with the issue's +7.3 MB.

## Non-regression (PRs 1–2)

- [ ] **[PR 1, PR 2]** With default arguments, `mem_profile.py` keeps its
      phase names and order (`PHASE_ORDER`), its CSV columns (`t, phase,
      uss_mb, rss_mb, cpu_pct, threads, fds, conns`), with `browsers` added at
      the end, and its results filename pattern `<UTC-date>_<hostname>.md`.
- [ ] **[PR 1, PR 2]** The defaults for `--sessions`, `--tabs`, `--churn`,
      `--hold`, `--interval`, `--csv` and `--results-dir` are unchanged.
- [ ] **[PR 1, PR 2]** `mem_profile.py` still runs against the e2e harness
      unmodified: `git diff --stat origin/main -- test/e2e/` prints nothing.
- [ ] **[PR 1]** The committed 2026-07-19 results file keeps its numbers. Only
      the appended note differs (`git diff` shows additions only).
- [ ] **[PR 1, PR 2]** No new runtime or dev dependency: `pyproject.toml` is
      unchanged.

## Docs that must be present

- [ ] **[PR 1]** `perf_benchmark/README.md` *Run* and the `mem_profile.py`
      docstring both say `uv run --extra dev python perf_benchmark/mem_profile.py`,
      with one line giving `uv run --no-sync --with psutil …` as the escape
      hatch. `grep -n "no-sync python perf_benchmark" perf_benchmark/` finds no
      other spelling. Once #235 PR 6 lands, the *Run* block leads with
      `scripts/builder/perf-mem.sh` and keeps this command as the line saying
      what it runs, so this check still holds.
- [ ] **[PR 1]** README *Output* explains the outcome table, the verdict,
      INVALID RUN, the exit codes (0 pass, 1 failed verdict, 2 psutil missing)
      and the `browsers` column.
- [ ] **[PR 1]** README *Output*/*Leak signal* say which residual is the
      retention signal while sessions are open, and that `settle − idle`
      becomes the teardown residual once sessions end (#233).
- [ ] **[PR 1]** README *Phases* describes churn's `session` and `tab` modes
      truthfully. No sentence claims `close` ends sessions.
- [ ] **[PR 1]** README documents `--inject-bad-close` as a self-test of the
      check.
- [ ] **[PR 2]** README has a *Concurrent load* section: the arguments, the
      `/slow` route, how to reach the busy path, and what p50/p95 and busy
      counts mean. *Limitations* no longer says there is no latency load
      testing.
- [ ] **[PR 3]** README *Leak signal* has a sentence noting that
      `settle − idle` is a true teardown residual from PR 3's result on.
- [ ] **[PR 2, PR 3]** The design doc's **Status** reads `implemented` once
      PR 2 merges, and its *After #233 merges* section links PR 3's results
      file.
