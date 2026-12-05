# Tests differing only in a value are one parametrized test

If two tests run the same calls to the same assertion and differ only in which
selector, key, element type, URL or flag they pass, they are one
`@pytest.mark.parametrize`, not two tests.

And the converse, which is where the cost actually sat: a parameter that drives
the **same code path to the same assertion** is not a case. Delete it.

## Why

**In `test/e2e/` every case is a Chrome launch.** The fixtures are
function-scoped, so each near-twin pays a full browser start, and the suite
gates every deploy. Four label-activation tests launched four Chromes for one
page. Nine `software_webgl` tests re-asserted a `/proc` cmdline that three
could.

The second half of the rule is the one reviewers miss, because a parametrize
*looks* like economy. These parameters all ran identical code to an identical
assertion:

- `test_parent_moved_cross_origin_loses_the_frame[plain]` -- the test's own
  docstring said the outcome was identical to `[wide]`; `plain` only added a
  weaker second reason to refuse, for a real click plus a 2s settle.
- `test_a_cross_domain_embed_is_ignored[#chat-hidden]` -- hidden-ness is
  irrelevant once the origin check has refused.
- `test_a_frame_that_moves_cross_domain_after_entry_is_refused[True]` -- the
  `check_landed` path is profile-independent, and this parameter polled 10s.
- `test_insert_text_with_webdriver_special_code_points_is_refused[x]` -- the
  same value check on a second code point.

A parameter earns its place by reaching a **different branch**. `srcdoc` versus
script-written `about:blank` are genuinely distinct Chrome behaviours, so those
are two cases. `display:none` versus `left:-9999px` are not, because browden
clicks the `<label>` either way.

## How to comply

- Merge twins: parametrize over the tuple that differs, with `ids=[...]` naming
  the *reason* each case exists (`ids=["offscreen-radio", "display-none-checkbox"]`).
- For each parameter you keep, write the branch it reaches in a comment beside
  the decorator. If you cannot name one, drop the parameter.
- When dropping a parameter, say in the comment where the dropped verdict is
  still pinned (usually a unit test), so the next reader does not restore it.
- Where the twins share a whole setup rather than a value, merge them into one
  test with a second act-and-assert block instead -- cheaper than a parametrize,
  since it reuses the tab.
