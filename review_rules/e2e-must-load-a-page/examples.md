# Examples

## Bad — the whole test is a pure-function verdict

`test/e2e/test_psl_read_gate.py` (deleted in the test-reconciliation change).
Its own docstring conceded the refusals happen "in `validate_url` before any
page load": a real MCP server subprocess and a real Chrome were started, and
the browser was never used.

```python
@pytest.mark.asyncio
async def test_psl_refuses_public_suffix_and_lookalike_subdomains(psl_mcp_server, ...):
    async with mcp_client_session(psl_mcp_server) as mcp:
        handle = await _new_tab_id(mcp)
        assert await _navigate_refused(mcp, "https://pages.github.io/", handle)
        assert await _navigate_refused(mcp, "https://google.com.evil-xyz.test/", handle)
```

Nothing about the two assertions depends on Chrome. The equivalent lives in
`test/unit/mcp/validator/test_popularity.py`, over the same reduction logic and
the same on-disk snapshot layout, with no browser.

## Bad — the tautological tail

`test/e2e/test_upload_file.py::test_the_real_gate_refuses_a_file_outside_the_allowed_upload_locations`
(pattern, pre-reconciliation):

```python
with pytest.raises(ValueError, match="not under any allowed upload location"):
    await session.upload_file("#cv", id=page["id"], gate=gate)
# ... and nothing was attached:
assert await _state(session, page["id"]) == "none"
```

The second assertion cannot fail: `upload_file_gate.check_page` raised before
the DOM was read, so no code path existed that could have attached a file.

## Good — the assertion needs the real browser

`test/e2e/test_read_scheme_gate.py::test_file_scheme_opt_in_allows_scoped_path_and_reads_it`.
The grant is *exercised*, not merely adjudicated: Chrome actually loads the
`file://` page and the DOM tools read its content back.

```python
msg = await _nav_msg(mcp, f"file://{page}", handle)
...
hdr = await mcp.call_tool("query_selector", {"css_selector": "#hdr", "id": handle})
assert json.loads(_text(hdr))["element"]["text"] == "FILE_READ_OK"
```

`FILE_READ_OK` can only come out of a document Chrome parsed, so the assertion
fails if the scheme opt-in, the load, or the read path breaks.

## Good — a refusal that only a live browser can reach

`test/e2e/test_gdocs_suggestions.py::test_menu_entries_the_gates_refuse`, the
closed-menu case: clicking an entry inside a `display:none` menu is refused by
the **live visibility** check. No parse of the served HTML yields that verdict —
computed style does — so this one belongs in e2e even though its siblings
(aria-disabled, label miss, decoy) do not.
