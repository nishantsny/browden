# ADR 0001 — Reconcile the e2e suite against the unit suite, and write the review rules down

- **Status:** accepted
- **Date:** 2026-12-05
- **Supersedes / superseded by:** —

## Context

The e2e suite had grown to **210 collected cases taking 1346.57s (22:26)** on the
deploy box. It gates every push and PR, so that is a cost paid on every change,
forever.

A five-way review of the suite — one reviewer per group, no tests executed —
inventoried every test function and tagged it. The headline finding:

> **~85 of ~200 cases (42%) were duplicates of unit tests, or needed no browser
> at all.**

The cause is structural rather than careless. A gate decision is a pure function
of `(rules, url, node)`. Once a node has been captured, real Chrome contributes
nothing to the verdict — but the e2e suite re-ran much of the decision table
through a browser anyway. `test/unit/mcp/validator/test_write_gates.py` alone
holds 131 tests over the same real rules, and the review found verbatim twins
for most e2e refusals.

Three further findings mattered independently of runtime:

1. **Some negative assertions could pass while the behaviour was broken.** Tests
   asserting a refusal as `assert "cross-origin" not in msg` or
   `assert not await _navigate_refused(...)` are satisfied by *any* unrelated
   failure — a renamed tool, a missing selector, a server that died at startup.
   These were security gates whose tests reported that a frame-origin check, a
   scheme check and a PSL reduction held, when all they had observed was that
   something went wrong in a different way.
2. **`test/e2e/README.md` claimed "All tests are offline and deterministic."
   That was false.** `test_setup_script.py` downloaded
   `https://publicsuffix.org/list/public_suffix_list.dat` and asserted its
   checksum, so it hard-failed with no network.
3. **A build-gating wall-clock assert was set about 2x above the noisiest
   measurement in the suite** — an 8.0s budget covering a full Chrome launch.

The mechanical tell that unified most of the waste turned out to be a single
question: **if a test's assertion path never loads a page, it is not an e2e
test.** That one rule caught 9 gating tests, 7 upload refusals, a 12-way
sample-config boot, and several write-gate refusals.

## Decision

### 1. Reconcile the suite, by value over effort

Delete, merge or relocate the duplicated and browser-free tests; fix the weak
assertions regardless of their cost. Coverage moves **down** a layer rather than
away: where a deleted e2e test asserted something the unit suite did not already
cover, a unit test was written at the named boundary first.

The standard for what stays in `test/e2e/` is what only a real browser can
establish: live visibility and layout, real origin boundaries and frame-context
resets, `send_keys` into a non-displayed file input, `multiple`-input append
semantics, ChromeDriver's own error wording and classes, Chrome's last-window
guard, real cookie jars, real `/proc` argv, real orphan processes after a
signal, real PNG pixels, the per-session driver lock's content cross-talk, and
the page-load-abort timing fields.

### 2. Write the review rules down, in the repo

Add [`review_rules/`](../../review_rules/README.md): one folder per rule, each
holding `rule.md` (the requirement and the concrete failure it prevents),
`examples.md` (a good and a bad case from this repo) and `for.md` (the globs it
applies to). Seven rules, each earned by a finding in this review:

| Rule | Requires |
| --- | --- |
| `e2e-must-load-a-page` | An e2e test's assertion path must depend on a page that really loaded |
| `assert-refusals-positively` | A refusal is asserted by its own phrase, never as `"x" not in msg` |
| `assert-browdens-behaviour-not-the-fixtures` | Assertions must be able to fail from a browden change |
| `no-unconditional-sleeps` | Tighten the interval and poll to a deadline; never sleep a fixed wait |
| `offline-and-deterministic-tests` | No test reaches the real network |
| `parametrize-near-twin-tests` | Tests differing only in a value are one parametrized test |
| `fake-only-external-boundaries` | Fake the driver, network and clock — never private methods or module state |

A reviewer reads every `rule.md` once at the start of a review, then reads the
diff with all of them in hand.

### 3. Record how the runtime is measured

Add [`docs/measuring-e2e-runtime.md`](../measuring-e2e-runtime.md), with the
command, the conditions a comparable number requires, and a table of recorded
measurements. It lives in this repo because it documents this repo's suite.

## Why these, and not the alternatives

**Why not just run the e2e suite in parallel?** It would hide the problem rather
than fix it, and the suite is not written for it: shared session-scoped server
fixtures, real ports, and a per-profile browser-session lock. It would also keep
paying for tests that assert nothing a unit test does not already assert, and
the duplicated tests would still be read as coverage.

**Why not keep the duplicates "for defence in depth"?** Two reasons. The weak
negative assertions show that an e2e copy can be *worse* than no copy: it
reported a security gate as holding when it had only observed an unrelated
failure. And a duplicate's cost is not neutral — it is minutes on every push,
which pushes people toward skipping the suite, which is the real coverage loss.

**Why rules in the repo rather than in a reviewer's head or a CLAUDE.md?** Every
one of these findings had already been made at least once and then
re-discovered. `for.md` makes a rule addressable to a diff, and `rule.md`'s
**Why** section is what makes a finding reportable as a failure rather than a
preference. Keeping them next to the code means they are versioned with it, and
a new rule has to justify itself against the same bar (step 1 of
`review_rules/README.md`: start from a real finding).

**Why not delete the latency-budget test instead of loosening it?** Its intent
is sound and unique: it is the only test that catches the order-of-magnitude
regressions that actually shipped (#182's 25s portal stall, #180's missing
`page_load_strategy`, #181's 500ms title wait), all invisible to every
outcome-asserting test. The fix is to set the cold budget where it catches those
and nothing else, keep the tight warm/cached budgets as hard asserts, and keep
printing the timing report so gradual drift stays visible.

## Consequences

**Good.**

- The suite collects **101 cases instead of 210** and runs in **752.44s (12:32)
  instead of 1346.57s (22:26)** — 594s saved, -44%, measured on the same host
  under the same conditions and recorded in `docs/measuring-e2e-runtime.md`.
- Eight files are gone and one was relocated — `test_fetch_tranco_pipeline.py`
  faked `urlopen` and never touched Chrome, a server or the network, so it was a
  unit test misfiled in `test/e2e/` and now lives in `test/unit/setup/`.
- Five security-gate assertions that could pass on an unrelated failure now
  assert the positive refusal phrase, or the positive success outcome.
- The README's offline claim is now true.
- The build-gating timing assert is no longer ~2x the cost of the thing it
  measures.

**Costs and risks, stated plainly.**

- **This trades confidence for wall-clock.** Every deletion rests on a unit twin
  existing. All 54 twins the review named were checked to exist before anything
  was deleted, and the four facts with no twin got unit tests written first —
  but a *future* deletion of a unit twin will not make the e2e suite go red.
  `docs/measuring-e2e-runtime.md` says to run the unit suite in the same
  sitting for exactly this reason.
- **A merged test is a worse bisect target.** Where two tests became one with a
  second act-and-assert block, a failure now names a larger test. This was
  accepted only where the two shared a whole setup.
- **Dropping a parametrize case assumes the branch analysis is right.** Each
  dropped parameter carries a comment naming why it reached no new branch and
  where its verdict is still pinned, so the reasoning is reviewable rather than
  implicit.
- **The review itself was five independent readings with nothing executed.** It
  was treated as a specification to verify, not to trust: the duplicate claims
  were checked, and one — that the `accept:`/`max_bytes:` loader round-trip had
  no unit twin — turned out to be wrong, so no test was added for it.

## References

- `review_rules/README.md` — the rules and how to add one
- `docs/measuring-e2e-runtime.md` — the measurement procedure
- `DEVELOPMENT_GUIDE.md` — where the review-rules pass sits in the workflow
- `test/e2e/README.md` — what the suite covers and what it guarantees
- `docs/design/gate-atomicity.md` — why the one-script page snapshot is
  load-bearing, and so stays in e2e
