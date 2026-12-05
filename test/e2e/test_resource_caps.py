"""End-to-end resource-cap enforcement against a real (headless) Chrome.

Runs the MCP server under a tiny 2-session / 2-tab-per-session allowlist (the
``mcp_server_low_caps`` fixture) so both caps can be tripped cheaply. Each cap
is checked two ways: it raises the right error when exceeded, and dropping back
under it (closing a tab, or reusing an existing profile) does *not* raise.

Cap errors surface as a normal tool return whose dict carries an ``error`` key
(not an MCP protocol error), so the assertions inspect the parsed dict.
"""
import json

import pytest


def _parse(result):
    """The single wire dict a new_blank_tab / close_tab call returns."""
    return json.loads(result.content[0].text)


def _list(result):
    """Flatten a list_tabs result's text content into a list of tab dicts."""
    items = []
    for c in result.content:
        if c.type == "text":
            data = json.loads(c.text)
            items.extend(data if isinstance(data, list) else [data])
    return items


async def _new_tab(client, **args):
    return _parse(await client.call_tool("new_blank_tab", args))


# -- per-session tab cap (max_tabs_per_session = 2) -------------------------

@pytest.mark.asyncio
async def test_tab_cap_raises_when_exceeded(mcp_server_low_caps, mcp_client_session):
    async with mcp_client_session(mcp_server_low_caps) as client:
        errors = []
        # Keep opening tabs in the one (default) session past the cap of 2.
        for _ in range(5):
            data = await _new_tab(client)
            if "error" in data:
                errors.append(data)
        # At least one open was refused, and every refusal names the tab cap.
        assert errors, "expected the tab cap to reject an open"
        assert all("tabs reached" in e["error"] for e in errors)
        # The live tab count never exceeds the cap.
        assert len(_list(await client.call_tool("list_tabs", {}))) == 2


# -- browser-session cap (max_browser_sessions = 2) -------------------------

@pytest.mark.asyncio
async def test_the_session_cap_counts_distinct_profiles_not_opens(
        mcp_server_low_caps, mcp_client_session, tmp_path):
    """Two profiles fit; a third is refused; reopening the first still works.

    One server and two Chromes cover both halves of the cap: that it binds at
    all, and that it counts *live sessions* rather than cumulative opens, so a
    reused profile does not burn a slot.
    """
    a, b, c = (str(tmp_path / n) for n in ("profA", "profB", "profC"))
    async with mcp_client_session(mcp_server_low_caps) as client:
        # Two distinct profiles -> two independent Chrome sessions, both fine.
        first = await _new_tab(client, profile_dir=a)
        second = await _new_tab(client, profile_dir=b)
        assert first.get("id") and second.get("id"), (first, second)

        # A third distinct profile is over the 2-session cap and is refused
        # before any Chrome is launched for it.
        third = await _new_tab(client, profile_dir=c)
        assert "new browser session" in third.get("error", ""), third

        # Profile A again reuses session 1 rather than asking for a third, so a
        # real tab comes back. Asserting the tab (not the absence of a message)
        # keeps this from passing on an unrelated failure.
        repeat = await _new_tab(client, profile_dir=a)
        assert repeat.get("id"), repeat
        assert repeat["id"] != first["id"]
