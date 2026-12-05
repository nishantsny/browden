# Measuring the e2e suite's runtime

The e2e suite gates every push and PR ([`e2e` workflow](../.github/workflows/e2e.yml)),
so its wall-clock is a cost everyone pays. This is how to measure it, so a claim
about the runtime can be re-checked later rather than believed.

It exists because the test-reconciliation change
([ADR 0001](./adr/0001-e2e-test-reconciliation-and-review-rules.md)) claims a
specific saving. Without a written procedure, "the suite got faster" is not a
checkable statement.

## The one-line measurement

```bash
cd <repo root>
uv run --extra dev pytest test/e2e/ -q --durations=25
```

pytest prints the total on its last line (`101 passed in 643.21s (0:10:43)`).
That total **is** the number to quote. `--durations=25` additionally lists the 25
slowest tests, which is what you want when the total moved and you need to know
which test moved it.

Do not use `time`: it adds interpreter startup and collection, which are not the
thing under discussion, and it hides the per-test breakdown.

## Rules for a comparable number

A runtime figure is meaningless without the conditions. Record all of these
alongside it, and keep them identical between a before and an after.

- **One host, one session.** Chrome launch time dominates many tests and varies
  several-fold between a developer box and a loaded CI runner. Never compare a
  local "after" against a CI "before".
- **Nothing else running.** No other browden session, no other Chrome, no other
  test run. The suite launches many real browsers; a loaded box inflates
  everything and can flip a timing-sensitive test.
- **The whole suite, serially.** Do not pass `-n` / `-p xdist`. The suite is not
  written for parallel execution (shared session-scoped server fixtures, real
  ports, a per-profile browser session lock), and a parallel number is not
  comparable to a serial one.
- **No `TMPDIR` override.** Setting `TMPDIR` for this suite makes Chrome exit
  with status 21. Let pytest use its default (`/tmp/pytest-of-<user>/`).
- **Headless or headed, but say which.** On a box with no display, use
  `BROWDEN_HEADLESS=1`. Headed and headless do not cost the same.
- **Count the tests.** Quote the collected count beside the time
  (`101 tests, 643s`). A faster suite that silently stopped collecting a file is
  not a saving. `uv run --extra dev pytest test/e2e/ --collect-only -q | tail -1`
  gives the count in about two seconds, with no browser.
- **Measure once, at the end.** A full run is minutes of real Chrome. While
  iterating, run the files you touched, not the suite.

## Recorded measurements

| Date | Commit / state | Host | Tests | Wall clock |
| --- | --- | --- | --- | --- |
| 2026-12-05 | `f239636` (before reconciliation) | deploy box, headless, idle | 210 | 1346.57s (22:26) |
| 2026-12-05 | test reconciliation (#230) | deploy box, headless, idle | 101 | 752.44s (12:32) |

That is **594.13s saved (9m54s, -44.1%)** for 109 fewer cases, on the same host
under the same conditions. Both runs were serial, headless and otherwise idle.

Add a row when you change the suite's shape — delete a file, add a real-time
wait, change a fixture's scope. A row without the host and the test count is not
worth adding.

## Reading the result

The total is dominated by two things, in this order:

1. **Chrome launches.** The e2e fixtures are function-scoped, so most tests pay
   a browser start. This is why collapsing near-twin tests into one
   parametrized test with one tab saves real time, and why a test that never
   loads a page is almost pure overhead — see
   [`review_rules/`](../review_rules/README.md).
2. **Real-time waits.** Config-poller deadlines, page-load bounds, process-death
   polls. `--durations` surfaces these immediately: a test near the top of that
   list that is not *about* timing is usually waiting on an interval it could
   have tightened (`review_rules/no-unconditional-sleeps`).

A total that grows without the test count growing means a new wait, not new
coverage. Check `--durations=25` against the previous run's list.

## Keeping the suite honest, not just fast

Two checks are worth running in the same sitting, because a fast suite that has
stopped testing anything is the failure mode this doc could otherwise encourage:

```bash
uv run --extra dev pytest test/unit/ -q      # must stay green: the e2e deletions
                                             # assume the unit twins still exist
uv run --extra dev ruff check .
```

The reconciliation moved coverage *down* a layer rather than dropping it. If a
unit twin is ever deleted, the e2e suite will not notice — so the unit suite
going red is the signal that a deletion made here is no longer safe.
