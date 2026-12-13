# Perf benchmark: honest teardown, checked results, concurrent load

**Status:** planned · **Issue:** #234 · **Depends on (part 2 only):** #233
(session retirement, store eviction and `close_tab`'s `session_ended` are all
provided by #233, see [233-session-reclaim](../design/233-session-reclaim.md);
merge PR 1 here before #233 PR 2 so the pre-fix acceptance run exists, then
re-run (PR 3 here) after #233 PR 4) ·
**Applies to:** `perf_benchmark/mem_profile.py`, `perf_benchmark/README.md`,
`pyproject.toml` (docs only, see below)

Part of the resource-reclaim master plan: [../README.md](../README.md).
Related plans: [233-session-reclaim](../design/233-session-reclaim.md),
[235-dev-env-lifecycle-and-scripts](../design/235-dev-env-lifecycle-and-scripts.md),
[236-profile-storage-sweep](../design/236-profile-storage-sweep.md).

## Context

`perf_benchmark/mem_profile.py` profiles the browden server process (and only
that process: Chrome and chromedriver are separate PIDs and are not sampled). It
starts the real server through the e2e `McpServerHarness`, serves a 40-row page
from an in-process `ThreadingHTTPServer`, and drives a fixed sequence of phases
through one MCP `ClientSession`:

```
idle → sessions → tabs → navigate → screenshot → dom → close → settle → churn → churn_settle
```

A background `Sampler` thread tags every psutil sample with the current phase.
At the end, `Sampler.summarize` prints per-phase medians and a **teardown
residual**: `settle` minus `idle`, for USS and FDs
(`mem_profile.py:244-251`). `write_results_md` writes the same numbers into a
committed `perf_benchmark/results/<date>_<host>.md`, with the note that "a large
positive residual points at Python-side retention … worth a `memray` look"
(`mem_profile.py:397-403`).

Two facts about the server decide what the close phase can actually do:

- **`close_tab` refuses a session's last tab.** `SeleniumChromeBackend.close_tab`
  switches to the handle and then raises `ValueError("Cannot close the last tab")`
  when `len(drv.window_handles) == 1` (`browden/web_navigator/selenium_chrome/backend.py:1016-1018`).
  `BrowserSessionManager._close_in_hold` lets it propagate
  (`browden/mcp/session_management/browser_session_manager.py:386-399`), and
  `_mcp_tool` turns any exception into a `ToolError`
  (`browden/mcp/server.py:247-268`). The client sees a result with
  `is_error=True` and the text `Cannot close the last tab`.
- **There is no way to end a session short of stopping the server.** The store
  never removes an entry from `_sessions`; the only teardown is the `atexit`
  hook `BrowserSessionStore._shutdown`
  (`browden/mcp/session_management/browser_session_store.py:112-128`). #233
  tracks this on the server side.

And two facts about how errors reach a client, which decide what "check the
result" has to mean:

- **A raised error** arrives as `CallToolResult.is_error == True` (mcp 2.x
  spells the field `is_error` in Python, `isError` on the wire). This covers the
  last-tab refusal, an off-allowlist navigate, and every unmapped driver error.
- **An error envelope** arrives as an *ordinary* result: `is_error` is false and
  the text is JSON with an `"error"` key. This covers `browser session busy`
  (`SessionBusyError.envelope`, `browden/mcp/validator/errors.py:4-25`, returned
  by `_tool` at `server.py:239-243`), a tab that is gone (`tab_gone_envelope`,
  `errors.py:28-35`), an unknown id (`browser_session_store.py:37`), the session
  cap from `new_blank_tab` (`server.py:400-401`), an off-list landing bounce
  (`gated_page.py:93`) and an invalid CSS selector
  (`browser_session_manager.py:522`, `:540`).

So a check on `is_error` alone misses the busy envelope, which is the one error
the concurrent mode in part 4 exists to count.

## Problem

### 1. The close phase silently fails, so the residual measures live sessions

Phase 7 is commented "close every tab (ends each session when its last tab
closes)" (`mem_profile.py:320-324`) and calls `close_tab` on every id in `ids`
without reading the result. What actually happens, per session:

- Session 0 has `1 + --tabs` windows. Its tabs close in id order until one is
  left; that close is refused.
- Sessions 1…N-1 have one window each (the first `new_blank_tab` on a fresh
  browser adopts the launch window rather than opening a second one,
  `browser_session_manager.py:290-297`, `backend.py:932-934`). Each of their
  closes is refused.

So exactly `--sessions` closes fail, every run, and all `--sessions` Chrome
sessions are still running through `close` and `settle`. Nothing notices:

- `call_tool` results are never inspected in the `screenshot` loop
  (`mem_profile.py:300-301`), the `close` loop (`:322-323`) or the churn loop
  (`:335-338`).
- The `dom` loop wraps its parse in `except Exception: pass`
  (`mem_profile.py:309-312`), so an error envelope there just lowers
  `dom_found`.
- The workload self-check (`mem_profile.py:317-318`) counts only
  `navigate`'s `is_error` and DOM elements found. It cannot see an error
  envelope on `navigate`, and does not look at `close_tab` or `screenshot` at
  all.

The result: `settle − idle` is the cost of N live sessions, not retention. In
the 2026-12-07 run (`--sessions 20 --tabs 50`) it reported `USS +7.3 MB, FDs +39`
and pointed at memray. That is about 2 FDs and 0.2–0.4 MB per open session,
which is what `sessions − idle` already showed. The committed 2026-07-19 result
(`perf_benchmark/results/2026-07-19_buddy-Virtual-Machine.md`, 3 sessions)
carries the same misreading: `FDs +4`, `settle` identical to `dom`.

### 2. Churn never exercises session teardown

The churn loop reuses one `profile_dir` (`mem_profile.py:333`). Its first
iteration adopts the launch window and its close is refused; every later
iteration opens a second window and closes it. So churn measures **tab**
open/close on one long-lived session, not "session lifecycles" as its comment
(`:329-330`) and the README's *Leak signal* bullet (`README.md:57-59`) claim.
The browser is launched once, and quit never.

### 3. The documented command fails on a default venv

`psutil` is not a runtime dependency, but it is not missing from the project
either: it is in the `dev` extra (`pyproject.toml:33-34`), and the lock has it
(`uv.lock`, `extra == 'dev'`). The README's command,
`uv run --no-sync python perf_benchmark/mem_profile.py` (`README.md:13-15`,
repeated in the module docstring `mem_profile.py:20-22`), runs against whatever
the venv already holds, so on a venv synced without `--extra dev` it dies at
`import psutil` (`mem_profile.py:45`). Every other dev command in the repo is
spelled `uv run --extra dev …` (`DEVELOPMENT_GUIDE.md:9-15`); this one is the
odd one out.

### 4. Lock contention is never exercised

Every call in `drive()` is awaited one at a time on one `ClientSession`. The
per-session driver lock (`BrowserSessionManager._driver_lock`,
`browser_session_manager.py:150-175`) therefore never has a waiter, and the
`DRIVER_LOCK_TIMEOUT_SECONDS = 10` busy path (`:63`) is never reached. The
benchmark says nothing about latency under load, queueing per profile, or how
often agents would see `browser session busy`.

## Options considered

### Teardown (parts 1 and 2)

| Option | What it buys | Why not (alone) |
|---|---|---|
| **A. Count and print failures, change nothing else** | Ask 1, trivially. The 20 refused closes become visible. | The residual line still says "retention" and still suggests memray. A reader of the results file sees a number and a misleading caption. |
| **B. Report "sessions still open: N" next to the residual** | Ask 2's first branch. The number is then interpretable. | Only as good as how N is measured. Counting refused closes infers N from the API's behaviour, which #233 is about to change. |
| **C. Measure live sessions from the process tree** | A ground-truth N, independent of what `close_tab` does or returns: browden launches Chrome itself (`backend.py:511`, `subprocess.Popen`) and selenium's `Service` launches chromedriver, both as direct children of the server PID the sampler already holds. | Needs calibration (process names differ by platform and Chrome build). Mitigated by checking it against the `sessions` phase, where N is known. |
| **D. Compare `settle` against `sessions`, not `idle`, while sessions are alive** | A valid retention signal today. After the close phase, the topology is again "N sessions, one tab each", the same as the `sessions` phase. So `settle − sessions` isolates what the tabs, navigations, screenshots and DOM reads left behind. | Only valid when the two topologies really match, which C has to confirm. |
| **E. End sessions properly (wait for #233)** | Ask 2's second branch. `settle − idle` becomes the true teardown residual, and churn can exercise a session lifecycle. | Blocked on a server change. And no tool ends a session today, so there is nothing for the benchmark to call. |
| **F. Restart the server between phases** | A clean baseline. | Measures a fresh process, not teardown. It hides exactly the retention the residual is meant to catch. |

### psutil (part 3)

| Option | Trade-off |
|---|---|
| **G. Document `uv run --extra dev python perf_benchmark/mem_profile.py`** | Matches every other dev command. psutil is already in `dev`, pinned in `uv.lock`. The cost: `uv run --extra dev` syncs the venv, unlike `--no-sync`. |
| **H. Add a separate `bench` extra (or a PEP 735 `[dependency-groups]` entry)** | Names the purpose. But psutil is also needed by `test/e2e/test_sigterm_reaps_chrome.py:26`, so it would sit in two places, and a new extra means a `uv.lock` change and a new spelling for contributors to learn. |
| **I. Document `uv run --no-sync --with psutil …`** | Works on any venv without touching it. But it resolves psutil outside `uv.lock`, so the version measured with is unpinned. |
| **J. Catch the `ImportError` and print the right command** | Cheap, and turns a traceback into an instruction. Complements G; not a fix on its own. |

### Concurrent load (part 4)

| Option | Trade-off |
|---|---|
| **K. A `--load` mode in `mem_profile.py`** | Reuses the harness, page server, allowlist and sampler. But `drive()` is already one long function, and phase timing and load timing want different reports. |
| **L. A separate `perf_benchmark/load_test.py` sharing helpers** | Keeps each script's report focused. Shared pieces (harness start, page server, allowlist, `Sampler`, result classification) move to a small module both import. |
| **M. Use an external load tool (locust, k6)** | Mature percentile reporting. But MCP over SSE is not HTTP request/response, so it needs a custom client anyway, plus a new dependency. |

## Recommended design

**Teardown: C + B + D now, and E as soon as #233 lands, with no code change
needed on the benchmark side when it does.**

1. **One classifier for every tool result.** A function
   `classify(result) -> Outcome` returns one of `ok`, `busy`, `tab_gone`,
   `envelope_error` or `raised`. `raised` means `result.is_error`. The others
   parse the first text content as JSON and look at a top-level `"error"`
   key. `busy` matches `SessionBusyError`'s fixed wording ("browser session
   busy"). `tab_gone` matches `tab_gone_envelope`'s ("is no longer open").
   Screenshot results whose content is an image are `ok`. Every `call_tool` in
   `drive()` goes through one wrapper, `call(s, name, args)`, which records the
   outcome against `(phase, tool)` and keeps the first error text per bucket.
   Nothing else in the script calls `s.call_tool` directly.

2. **The workload self-check covers every tool and both error channels.** It
   prints a per-phase, per-tool table of outcomes. It **fails the run**
   (non-zero exit, results file still written but headed "INVALID RUN") if any
   phase other than `close` and `churn` has a non-`ok` outcome. That is ask 1's
   "fail" branch, applied where an error can only mean a broken run.
   `close` and `churn` are the two phases where a refusal is expected behaviour
   today. The tolerance is narrow: only a `raised` result whose text is
   `Cannot close the last tab`, and at most one per profile. Those refusals are
   counted and printed, never fatal, so the benchmark keeps running before and
   after #233. Any other non-`ok` close (an envelope, a second refusal on the
   same profile, a different raised error) fails the run like any other
   phase. `--inject-bad-close` adds one `close_tab` on a fabricated id at the
   end of the close phase. The server answers it with the unknown-id envelope
   (`browser_session_store.py:37`), so this is how to check, on a real server,
   that the check fails a run.

3. **Live sessions measured, not inferred.** The sampler records one more
   column, `browsers`: the number of direct children of the server PID whose
   process name identifies Chrome's root process. The run calibrates the probe
   at the `sessions` phase: if the median there is not `--sessions`, the probe
   is reported as `unreliable on this host` and the column is shown but not
   used for any verdict.

4. **The residual reports what it is measuring.**
   - If `browsers` at `settle` is 0: the residual line is `settle − idle`,
     labelled "teardown residual", with the memray hint as today.
   - If it is N > 0: the line reads `teardown residual vs idle: USS +x MB, FDs
     +y (N sessions still open — not a retention signal)`. A second line,
     `retention vs sessions phase: USS +x MB, FDs +y`, is `settle − sessions`
     (option D). The memray hint attaches only to that second line.
   - The same three facts (sessions still open, both residuals, which one is
     the retention signal) go into the results markdown.

5. **Churn says which lifecycle it exercised.** The churn loop gives each
   iteration its own `profile_dir` (`browden-bench-churn-<i>`), so that once
   #233 lets the last close end the session, churn exercises a whole
   launch → use → quit cycle per iteration. Today each iteration's close is
   refused, so the browsers accumulate. Two things keep that honest and safe:
   - The allowlist's `max_browser_sessions` (`mem_profile.py:430`) is sized for
     `--sessions + --churn + 2`, so the churn cannot hit the session cap.
   - The report prints `browsers` at `churn_settle`, plus the count of refused
     churn closes, with the line "churn exercised tab lifecycles only
     (sessions are not ended by close_tab on this server)" when they are
     non-zero.

   `--churn-mode tab|session` (default `session`) keeps the old single-profile
   loop available. That loop is still a useful tab-lifecycle leak probe.

When #233 ships, steps 3–5 flip automatically: `browsers` drops to 0 at
`settle`, refused closes drop to 0, and the primary residual becomes the real
teardown residual. #233 plans `close_tab` to return `{"closed", "session_ended",
"profile_dir"}` ([233-session-reclaim](../design/233-session-reclaim.md),
Trigger 1); the classifier can record `session_ended`, but nothing here depends
on that field's name.

**psutil: G + J.** The README and the module docstring say
`uv run --extra dev python perf_benchmark/mem_profile.py`, with one line noting
the `--no-sync --with psutil` escape hatch for a venv that must not be synced.
`import psutil` is wrapped to exit with that instruction instead of a
traceback. No new extra: psutil is already a locked `dev` dependency, which
the e2e suite needs too.

**Concurrent load: L, as a separate follow-up PR.** It is the larger piece
and has no dependency on #233, so it should not hold up the teardown fix.
`perf_benchmark/load_test.py`:

- **Shape.** `--profiles P --tabs-per-profile T --workers W --duration S
  --mix navigate=1,query_selector_all=3,screenshot=1`. P sessions with T tabs
  each are opened and navigated up front (checked through the classifier, so a
  broken setup fails before load starts). Then W asyncio workers run for S
  seconds. Each worker is pinned to one `(profile, tab)`, assigned round-robin,
  so `W > P` guarantees several waiters per lock. Each worker loops: pick a
  tool by weight from a seeded `random.Random`, call it, record
  `(tool, outcome, latency)` with `time.perf_counter()`.
- **Transport.** Workers share **C client sessions** (`--clients`, default
  `min(W, 4)`), each its own `sse_client`. One `ClientSession` already
  multiplexes concurrent requests, and the server dispatches each with
  `tg.start_soon` (`test/e2e/test_concurrent_requests_one_session.py:5-7`), so
  C only controls whether contention is shown through one connection or
  several.
- **Reaching the busy path.** The local page serves in milliseconds. At that
  speed, a queue only waits past the 10 s `DRIVER_LOCK_TIMEOUT_SECONDS` with
  hundreds of waiters per profile. The page server therefore gets a `/slow`
  route that sleeps `--slow-ms` before responding. Navigations to it hold the
  driver lock for that long (bounded by `infra.page_load_timeout_seconds`,
  which the bench allowlist pins), so `--slow-ms 4000` with 4 workers on one
  profile reliably queues past 10 s. The `/slow` route is opt-in through the
  mix (`navigate_slow=…`).
- **Report.** Per tool: count, ok, busy, other errors, latency p50/p90/p95/p99/max
  (from the raw list with `statistics.quantiles`, no new dependency).
  Overall: throughput, busy count and rate, and per-profile busy counts. The
  existing `Sampler` runs alongside, with phase `load`, so the same run gives
  server CPU, USS and FDs under load. Results go to
  `perf_benchmark/results/<date>_<host>_load.md`, with the raw per-call
  records in a gitignored CSV.
- **Shared module.** `perf_benchmark/_bench.py` takes the pieces both scripts
  need: `BENCH_ALLOWLIST`, the page handler (now with `/slow`), `machine_info`,
  `Sampler`, `classify`, and a `start_server()` context manager around
  `McpServerHarness`. `mem_profile.py` imports them. Its behaviour does not
  change beyond the teardown work above.

## Implementation steps

### PR 1: teardown, checked results, psutil (no server change)

1. **`perf_benchmark/_bench.py` (new).** Move `BENCH_ALLOWLIST`, `PAGE_HTML`,
   `_Handler`, `_cpu_model`, `_mem_type`, `machine_info` and `Sampler` out of
   `mem_profile.py` unchanged. Add:
   - `Outcome` (an enum) and `classify(result) -> tuple[Outcome, str | None]`,
     as described above.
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
   plain rows. `Sampler.summarize` calls it. Compute:
   - `browsers_at_settle`;
   - the calibration check against `--sessions` at the `sessions` phase;
   - `residual_vs_idle`, plus `residual_vs_sessions` when browsers are still
     open.

   Change the printed lines and the memray hint as described in the
   Recommended design. Return all of it in the summary dict.
5. **`write_results_md`.**
   - Render the outcome table in place of the one-line workload check.
   - Add a `browsers` column to the per-phase table.
   - Write the residual paragraph from the new summary fields.
   - Add an "INVALID RUN" heading when the self-check failed.
6. **`main`.**
   - Size `max_browser_sessions` for the churn sessions.
   - Exit non-zero on a failed self-check, after writing the CSV and results
     file, so a broken run still leaves its evidence.
7. **`perf_benchmark/README.md`.**
   - Change the Run command to `--extra dev`.
   - Rewrite the *Output* residual bullet (`:27-29`), the *Phases* churn
     sentence (`:45-47`) and the *Leak signal* bullet (`:57-59`) to say what
     is measured while sessions cannot be ended, and what changes after #233.
   - Document the outcome table and the `browsers` column.
8. **`perf_benchmark/results/2026-07-19_buddy-Virtual-Machine.md`.** Leave the
   numbers alone. Append one sentence noting that its residual was taken with
   all 3 sessions still open (#234). A committed result should not keep
   pointing at memray for a non-leak.
9. **`CHANGELOG.md`.** An `[Unreleased]` entry under *Fixed*.

### PR 2: concurrent load mode

1. **`perf_benchmark/_bench.py`.** Add the `/slow?ms=` route to `_Handler`,
   with `ms` capped at, for example, 30000. Add `start_server()`.
2. **`perf_benchmark/load_test.py` (new).** Argument parsing, setup, workers,
   a `LatencyLog` (per-tool samples, `percentiles()`), and the report and
   results writer.
3. **`perf_benchmark/README.md`.** Add a *Concurrent load* section. In
   *Limitations*, replace "no sustained-RPS or latency load testing"
   (`README.md:77-78`).
4. **`.gitignore`.** Add the load CSV.
5. **`CHANGELOG.md`.** An `[Unreleased]` entry under *Added*.

### After #233 merges

No code change is required. Re-run `mem_profile.py` and commit a fresh result
showing `browsers = 0` at `settle` and zero refused closes. If either is
non-zero, that is a finding against #233, not the benchmark. (This is
[PR 3](../prs/234-pr3-rerun-after-reclaim.md).)

## Risks / open questions

- **The process-name probe is platform-dependent.** Chrome's root process may
  be `chrome`, `google-chrome`, `chromium` or `Google Chrome`, and chromedriver
  is its own child. The calibration check keeps a wrong probe from producing a
  wrong verdict, but the first implementation run has to confirm the filter
  (root Chrome vs chromedriver) on Linux. Counting chromedriver children is an
  equally valid signal (one per session) and may be simpler. Which to use is
  open until observed.
- **What #233 returns.** Store removal is provided by #233 (its `_evict`, see
  [233-session-reclaim](../design/233-session-reclaim.md)), so a retired
  session leaves no `BrowserSessionManager` entry. #233 keeps only the
  per-profile digest memo (`_digests`), a few bytes per profile ever used; with
  per-iteration churn profiles that is the one entry the residual may still
  include. #233's test plan names this benchmark re-run as its manual
  acceptance.
- **Per-iteration churn profiles accumulate today.** With `--churn 8` that is 8
  extra headless Chromes until the server stops, which is real memory on a
  small VM. That is bounded and stopped by `harness.stop()`. The
  `--churn-mode tab` fallback exists for hosts that cannot afford it.
- **Failing the run is a behaviour change.** A run that used to "succeed" with
  quiet errors will now exit non-zero. That is the point, but anyone scripting
  the benchmark should know. The results file is still written, headed
  INVALID RUN.
- **`uv run --extra dev` syncs the venv.** The old `--no-sync` presumably
  avoided touching an environment someone was relying on. Is there a known
  reason for `--no-sync` (for example, running from the deployed release
  worktree)? If so, the README should lead with `--no-sync --with psutil`
  instead, and accept the unpinned psutil.
- **Busy is wording-matched.** `classify` recognises busy by
  `SessionBusyError`'s message. The unit test builds the expectation from the
  real class, so a rewording fails the test rather than silently zeroing the
  busy count. A structured `"code": "busy"` field in the envelope would be
  sturdier, but that is a server API change outside this issue.
- **Load-mode numbers are host-bound.** Latency percentiles on a 4-vCPU VM
  mostly measure Chrome, not browden. The report should say so. Like the
  memory results, the load results are for comparing one host over time, not
  for a single headline figure.

## Delivery

Three PRs, in this order. None of them touches `browden/`: this issue is
benchmark-only, and every server change it relies on belongs to #233.

| PR | Doc | Size | Depends on |
|---|---|---|---|
| 1 | [`perf: make mem_profile's self-check and teardown residual honest`](../prs/234-pr1-honest-teardown.md) (#234 asks 1–3) | medium | nothing; merge before #233 PR 2 |
| 2 | [`perf: add a concurrent-load benchmark`](../prs/234-pr2-concurrent-load.md) (#234 ask 4) | medium | PR 1 |
| 3 | [`perf: re-run mem_profile after session reclaim`](../prs/234-pr3-rerun-after-reclaim.md) (closes #234) | small | PR 1 and all of #233 (#233 PR 4) |

Tests, manual benchmark runs and the acceptance spec are in the test plan:
[../test-plans/234-perf-benchmark-teardown.md](../test-plans/234-perf-benchmark-teardown.md).
