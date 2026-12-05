# Carry a new e2e case in an existing test when one can carry it

Two directions, same cost. **Before adding a test to `test/e2e/`, find the test
that already loads the page you need and ask whether it can carry your case.**
And where two tests already run the same calls to the same assertion, differing
only in which selector, key, element type, URL or flag they pass, they are one
`@pytest.mark.parametrize`, not two tests.

Plus the converse, which is where the cost actually sat: a parameter that drives
the **same code path to the same assertion** is not a case. Delete it.

## Why

**In `test/e2e/` every test and every case is a Chrome launch.** The fixtures
are function-scoped, so each one pays a full browser start, and the suite gates
every deploy. Four label-activation tests launched four Chromes for one page.
Nine `software_webgl` tests re-asserted a `/proc` cmdline that three could.

So a new e2e test is not a free addition — it is roughly 4–7 seconds of every
future deploy, forever. That is affordable when only a real browser can
establish the fact. It is waste when an existing test has already loaded the
page and the new fact is one more `assert` away.

The reconciliation that produced these rules cut 210 cases to 101 largely by
answering this question retroactively. Answering it at review time is cheaper
than answering it again in a year.

## The ladder, cheapest first

1. **One more assertion in a test that already loaded the page.** Free.
2. **A second act-and-assert block in an existing test.** Reuses the tab, so it
   costs the action, not a browser.
3. **A new `parametrize` case on an existing test.** Costs a launch, but shares
   the body.
4. **A new test function.** Costs a launch and a body. Needs a reason.

## When a new test is the right answer

Say which of these applies, in a comment or the PR:

- It needs a **different fixture, config, allowlist or profile** — anything the
  existing test cannot change without re-launching anyway.
- It needs **different service state** (a restart, a reload, a cap already
  consumed).
- It asserts a **failure or teardown path** that would leave the existing test's
  later assertions unreachable — a refusal, a crash, a closed last window.
- The existing test is already **long enough that adding to it would bury the
  new claim**. See the tradeoff below; this is a legitimate answer, not a dodge.

## The tradeoff this rule does not get to ignore

Extending a test makes its failure less precise. A test asserting six things
reports "something among these six broke", and because pytest stops at the first
failed assertion, **an early failure hides every later claim in that test**. One
40-second test asserting everything is worse than four 5-second ones.

So: extend when the new claim is *about the same thing* as the existing
assertions — another property of the same page, gate or snapshot. Add a test
when it is a different claim that happens to share a setup. If extending would
leave you unable to name the test after what it checks, it is a different claim.

A parameter earns its place by reaching a **different branch**. `srcdoc` versus
script-written `about:blank` are genuinely distinct Chrome behaviours, so those
are two cases. `display:none` versus `left:-9999px` are not, because browden
clicks the `<label>` either way.

Parameters that ran identical code to an identical assertion, and were dropped:

- `test_parent_moved_cross_origin_loses_the_frame[plain]` -- the test's own
  docstring said the outcome was identical to `[wide]`; `plain` only added a
  weaker second reason to refuse, for a real click plus a 2s settle.
- `test_a_cross_domain_embed_is_ignored[#chat-hidden]` -- hidden-ness is
  irrelevant once the origin check has refused.
- `test_a_frame_that_moves_cross_domain_after_entry_is_refused[True]` -- the
  `check_landed` path is profile-independent, and this parameter polled 10s.
- `test_insert_text_with_webdriver_special_code_points_is_refused[x]` -- the
  same value check on a second code point.

## How to comply

- **Before adding an e2e test, name the test you considered extending** and why
  it could not carry the case. `grep` the suite for the URL or fixture you were
  about to use; `test/e2e/README.md` is an inventory of what each file covers.
- Merge twins: parametrize over the tuple that differs, with `ids=[...]` naming
  the *reason* each case exists (`ids=["offscreen-radio", "display-none-checkbox"]`).
- For each parameter you keep, write the branch it reaches in a comment beside
  the decorator. If you cannot name one, drop the parameter.
- When dropping a parameter, say in the comment where the dropped verdict is
  still pinned (usually a unit test), so the next reader does not restore it.
- Where the twins share a whole setup rather than a value, merge them into one
  test with a second act-and-assert block instead -- cheaper than a parametrize,
  since it reuses the tab.
- **First ask whether the case belongs in `test/unit/` at all.** If the new fact
  is a decision about `(rules, url, node)`, no rung of this ladder applies — see
  `review_rules/e2e-must-load-a-page`.
