# An assertion must be able to fail from a browden change

Every assertion in a test has to be sensitive to the code this repo ships. If
the only way to break it is to change the fixture page's own JavaScript, the
browser's own semantics, or the standard library, it is not testing browden.

The mechanical check: name the commit that would turn this assertion red. If the
answer is "an edit to the 479-line mock page" or "a change in how Chrome
implements radio groups", delete the assertion.

## Why

**A test that cannot regress costs runtime forever and buys nothing.** Worse, it
reads like coverage. Reviewers saw a file of 19 gdocs tests and believed the
suggestion workflow was pinned, when a large share of the assertions checked
that the mock rendered `del.sugg`/`ins.sugg`, that its sidebar card said
"Replace:", and that its `#a11y-mirror` echoed text -- all behaviour the test
fixture itself defines. A browden regression that stopped delivering keys
entirely would have been caught; one that delivered them to the wrong element
while the mock still rendered something would not.

The same shape appeared three more times: a test asserting that Chrome
deselects the first radio when the second is picked (browden does nothing
per-group), that Chrome persists a cookie inside one profile, and -- the worst
case -- a test named `test_screenshot_captures_the_focused_tab` whose two tabs
rendered the *same* page, so it could not detect capturing the wrong tab, which
is the only thing its name claims.

A fixture assertion is still legitimate as a **precondition**: `assert
state == "none"` before acting proves the echo channel works, so the
post-action assertion means something. The rule is about assertions that are
the test's *subject*.

## How to comply

- For each assertion ask: which line under `browden/` could change this? If
  none, drop it.
- Assert the narrowest thing browden produced: the tool's result envelope, the
  value that reached the element, the refusal phrase, the process's argv.
- Where a page echo is the only observation channel, assert the part that moved
  *because browden acted* -- not the markup the page chose to render around it.
- A test whose name claims a discrimination (captures *the focused* tab, judges
  by *the frame's* URL) must set up two cases that actually differ, so the wrong
  behaviour produces a different answer.
