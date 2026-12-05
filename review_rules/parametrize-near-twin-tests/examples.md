# Examples

## Bad — two tests, one mechanism

`test/e2e/test_label_activation.py`, before the fix: two tests, two Chrome
launches, same page, same assertion shape.

```python
async def test_clicking_a_label_selects_its_hidden_radio(session):
    ...
    await session.click('label[for="stage2"]', id=page["id"], gate=OPEN_GATE)
    assert await _state(session, page["id"]) == "stage2:on"

async def test_clicking_a_label_ticks_its_display_none_checkbox(session):
    ...
    await session.click('label[for="consent"]', id=page["id"], gate=OPEN_GATE)
    assert await _state(session, page["id"]) == "consent:on"
```

The hidden input is never the click target, so `display:none` versus
`left:-9999px` changes nothing about what browden acts on.

## Good — the same two cases as one parametrize

```python
@pytest.mark.parametrize("selector, expected", [
    ('label[for="stage2"]', "stage2:on"),      # radio, hidden at left:-9999px
    ('label[for="consent"]', "consent:on"),    # checkbox, display:none
], ids=["offscreen-radio", "display-none-checkbox"])
async def test_clicking_a_label_activates_its_hidden_input(session, selector, expected):
```

## Bad — a parameter that reaches no new branch

`test/e2e/test_iframe_gates.py`, before the fix:

```python
@pytest.mark.parametrize("profile, readable", [("wide", True), ("plain", False)])
async def test_parent_moved_cross_origin_loses_the_frame(...):
    # wide: the second origin is readable, so only the same-origin rule can keep
    # the agent out of it. plain: it isn't readable either. Same outcome both ways:
```

The docstring concedes it. Fixed to one case, with the reason recorded:

```python
# `wide` only: the second origin IS readable there, so same-origin is the only
# rule that can refuse -- which is the point. The `plain` parameter added a
# second, weaker reason to refuse for an outcome its own docstring called
# identical, at the cost of a real click plus a 2s settle.
@pytest.mark.parametrize("profile, readable", [("wide", True)])
```

## Good — a parameter that does reach a new branch

`test/e2e/test_iframe_gates.py::test_a_frame_the_page_wrote_is_judged_by_that_page`:

```python
# srcdoc, script-written about:blank, and a zero-size script-written
# about:blank: three authoring routes to an inherited origin, one tab each
# instead of a separate test for the hidden case.
@pytest.mark.parametrize("page", ["/frames/srcdoc", "/frames/blank", "/frames/hidden-blank"])
```

`about:srcdoc` and `about:blank` are distinct Chrome behaviours, and the third
adds zero-size layout on top. Three branches, three cases — and the hidden one
was folded in from a standalone test that had its own tab.

## Good — twins sharing a setup, merged rather than parametrized

`test_a_read_after_the_frame_is_removed_errors_instead_of_reading_the_top`
absorbed `test_force_reload_recovers_from_a_removed_frame_in_one_call`, which
had repeated the whole tab + navigate + switch + `#remover` click setup for two
extra calls. One tab now carries both assertions.


## Bad — a new test for one more assertion about a page already loaded

```python
# test/e2e/test_dom_queries.py  (existing, loads the fixture page and queries it)
async def test_query_selector_returns_the_first_match(session):
    tab = await session.new_blank_tab(profile_dir=PROFILE)
    await session.navigate(tab, f"{SERVER}/elements.html")
    el = await session.query_selector(tab, "li")
    assert el["text"] == "first"


# ...and the new test, in the same file, 40 lines down
async def test_query_selector_all_returns_every_match(session):   # a second Chrome
    tab = await session.new_blank_tab(profile_dir=PROFILE)        # same profile
    await session.navigate(tab, f"{SERVER}/elements.html")        # same page
    els = await session.query_selector_all(tab, "li")
    assert [e["text"] for e in els] == ["first", "second", "third"]
```

Identical arrange, 4–7s of every future deploy, for one more claim about the
same snapshot of the same page.

## Good — the second claim rides on the first test's tab

```python
async def test_query_selector_returns_the_first_match_and_all_returns_every_one(session):
    """Both query shapes against one page: `query_selector` narrows to the first
    match, `query_selector_all` returns them in document order.

    One tab on purpose -- these are two properties of the same snapshot, so the
    arrange is shared and the second claim costs an action, not a browser.
    """
    tab = await session.new_blank_tab(profile_dir=PROFILE)
    await session.navigate(tab, f"{SERVER}/elements.html")

    el = await session.query_selector(tab, "li")
    assert el["text"] == "first"

    els = await session.query_selector_all(tab, "li")
    assert [e["text"] for e in els] == ["first", "second", "third"]
```

Same thing, one launch. Both claims are about one snapshot, so the merged name
still says what the test checks.

## Good — a new test, with the reason named

```python
async def test_a_read_after_the_allowlist_reloads_uses_the_new_rules(session, reloaded_allowlist):
    """Not an extension of test_dom_queries: this needs the allowlist rewritten
    and the service's 10s hot reload to have landed, which no test holding an
    open tab on the old rules can do without relaunching anyway.
    """
```

The cost is accepted because the arrange genuinely differs. That sentence is
what the rule asks for — not a new test avoided, a new test justified.

## Bad — extending until the failure stops being readable

```python
async def test_the_dom_tools(session):        # 6 claims, 1 name that says nothing
    ...
    assert el["text"] == "first"              # if this breaks...
    ...
    assert cached is not None                 # ...pytest never reaches here,
    ...
    assert screenshot_bytes[:8] == PNG_MAGIC  # ...or here
```

Extending is not free either. pytest stops at the first failed assertion, so an
early break hides every later claim, and "something among these six is wrong" is
a worse report than four precise failures. Extend for another property of the
same thing; split when the claims are different things that share a setup.

