# #233 PR 4 — session-cap reclaim, tab-cap retry, doc flip

**Issue:** #233 · **Design:** [../design/233-session-reclaim.md](../design/233-session-reclaim.md) ·
**Test plan:** [../test-plans/233-session-reclaim.md](../test-plans/233-session-reclaim.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Hitting `infra.max_browser_sessions` sweeps every session for idle ones and
retries once, so the session cap no longer wedges permanently after N distinct
profiles have been used; the tab cap at 1 reclaims by retiring the session.
Flip the design doc to implemented.

## Scope

- `browser_session_store.py`: `_AtSessionCap` (a `RuntimeError` subclass) and
  `reclaim_idle_sessions()` (`asyncio.gather` of every session's
  `_sweep_idle_locked()` with `return_exceptions=True`, as
  `_converge_sessions_to_reloaded_config` fans out, `server.py:71-78`).
- `server.py`: `new_blank_tab` catches `_AtSessionCap`, reclaims, and retries
  once. The final error keeps today's wording.
- The design doc ([../design/233-session-reclaim.md](../design/233-session-reclaim.md)):
  **Status: implemented**, plus an "Invariants for new code" section:
  - a retired manager never drives;
  - every retirement goes through `_begin_retirement`;
  - store lookups never return a retired manager.
- [../design/234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md):
  no change (#234 owns it).

## Tests

See the [test plan](../test-plans/233-session-reclaim.md) for what each asserts.

- `test/unit/mcp/test_server.py`: the session-cap reclaim succeeds when the
  sessions are idle and fails with today's message when they are in use
  (`test_session_cap_reclaims_idle_sessions_and_retries`,
  `test_session_cap_still_refuses_when_every_session_is_in_use`).
- `test/e2e/test_tab_cap_reclaim.py`:
  `test_cap_of_one_reclaims_by_retiring_the_session`.
- `test/e2e/test_resource_caps.py`:
  `test_the_session_cap_reclaims_an_ended_profile`.

## CHANGELOG `[Unreleased]`

Under `Fixed`: "Hitting `infra.max_browser_sessions` now sweeps every session
for idle ones and retries once, so the cap no longer wedges permanently after
N distinct profiles have been used (#233)."

## Depends on / blocks

- **Depends on:** [PR 3](233-pr3-idle-sweep-retires.md).
- **Blocks:** [#234 PR 3](234-pr3-rerun-after-reclaim.md) (the benchmark re-run of
  `perf_benchmark/mem_profile.py` happens after this PR, once the whole plan
  is on `main`).

## Size

M, ~80 LOC + ~150 test + docs.

## Done when

Every box in the [test plan](../test-plans/233-session-reclaim.md) is ticked
on this PR's final merge commit. In particular, for this PR:

- `ruff check`, unit and e2e suites exit 0; `unit.yml` and `e2e.yml` green on
  each of the four PRs.
- The two `test_server.py` tests and two e2e tests above pass (the refusal
  message is `Cannot start a new browser session (limit of 2 reached)`).
- Docs: the design doc says **Status:** implemented and has the "Invariants for
  new code" section; `test/e2e/README.md` rows for `test_tab_cap_reclaim.py`
  and `test_resource_caps.py`; `CHANGELOG.md` `[Unreleased]` has one entry each
  for PR 1 and PR 4 and two each for PR 2 and PR 3; the design doc's "Cookies
  across a retirement" section matches what shipped.
- A separate issue has been filed for `_run_driver` releasing the lock on
  cancel while its thread still drives.
- Live checks after deploy all pass, including the session-cap check (5
  distinct `/tmp` profiles under `infra.max_browser_sessions: 2`) and #234's
  benchmark re-run showing `browsers = 0` at `settle` and zero refused closes.
