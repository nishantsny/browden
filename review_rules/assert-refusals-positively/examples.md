# Examples

## Good — the refusal's own phrase, with the message in the assert

`test/e2e/test_iframe_gates.py::test_a_frame_whose_url_is_denied_is_refused`:

```python
refused = await _switch(mcp, tab, "#child")
# The read override covers /frames/*, so only the denylist refuses it (the
# read gate words that "not on allowlist").
assert "frame_url" not in refused and "allowlist" in refused.lower(), refused
await _assert_at_top(mcp, tab)
```

The positive `"allowlist" in refused` pins *which* gate refused; the `not in`
beside it rules out the frame having been entered anyway. A tool rename or a
crash fails this test instead of passing it.

## Bad — separated from its neighbour only by an absent substring

`test/e2e/test_iframe_gates.py::test_frame_whose_src_is_not_readable_is_refused`,
before the fix:

```python
refused = (await _switch(mcp, tab, "#child")).lower()
assert "frame_url" not in refused
assert "cross-origin" not in refused
await _assert_at_top(mcp, tab)
```

Both assertions are negatives. The test's subject — "the declared `src` is
gated against the read allowlist before the switch" — was never asserted, and
any error whose text lacked both substrings satisfied it. Fixed to assert
`"allowlist" in refused`.

## Bad — a vacuous negative on a reworded message

`test/e2e/test_resource_caps.py::test_reusing_a_profile_does_not_consume_a_session_slot`:

```python
repeat = await _new_tab(client, profile_dir=a)
assert "new browser session" not in repeat.get("error", "")
```

If the session-cap message is ever reworded, this assertion silently stops
checking anything — while still passing. (Note the test's third step, "profile B
still fits as session 2", *is* a positive assertion of the same property, and is
what carries the test.)

## Bad — "was not refused" standing in for "was allowed"

`test/e2e/test_psl_read_gate.py::test_psl_allows_subdomain_of_listed_registrable_domain`:

```python
assert not await _navigate_refused(mcp, "https://sub.example-listed-xyz.com/", handle)
```

The host does not resolve, so the navigation fails anyway; the test passes on a
DNS error, a dead tab, or a refusal worded differently. The positive form
asserts the tool's success envelope:

```python
res = await mcp.call_tool("navigate", {"url": url, "id": handle})
assert json.loads(_text(res))["url"] == url   # navigated, landing gate passed
```
