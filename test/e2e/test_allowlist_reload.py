"""E2e: editing the allowlist hot-reloads into the running server and flips the gate.

A real server process (with ``BROWDEN_RELOAD_INTERVAL`` tightened so the poller
ticks fast) whose config allows ``website-reload-xyz.com`` via a local Tranco
snapshot. The first ``navigate`` passes the read gate; the config is then edited
so the host is no longer listed, and within a few poller ticks the same
``navigate`` must be refused — proving the reloaded policy answers fresh and no
memoized allow (``PopularityAllowlist.contains``) survives the swap. The test
then loosens the file again, and finally corrupts it, so one server covers every
direction the poller can be driven in.

Offline & deterministic: the allowed navigation targets a made-up listed domain,
so Chrome's load fails at DNS without touching a live site — and that DNS error
is what positively proves the gate admitted the URL.
"""
import asyncio
import gzip
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

# A made-up registrable domain standing in for the reviewer's "website.com" —
# fictitious so the allowed navigation never resolves (the suite stays offline).
_HOST = "website-reload-xyz.com"
_URL = f"https://{_HOST}/"

# top_n: 10 covers both lines; the tightened edit (top_n: 1) keeps only the
# first, so _HOST falls off the allowlist without touching the snapshot file
# (the refresher watches the config file, not the snapshot).
_SNAPSHOT = ["anchor-xyz.com", _HOST]
_ALLOWED_CFG = "read:\n  enabled: true\n  tranco: {enabled: true, top_n: 10}\n"
_DISALLOWED_CFG = "read:\n  enabled: true\n  tranco: {enabled: true, top_n: 1}\n# tightened\n"
# The interval the ``reload_mcp_server`` fixture tightens the config poller to,
# so the whole three-phase cycle below costs ~1s instead of ~30s of real polls.
_RELOAD_INTERVAL_S = 0.2


def _reload_config_dir(tmp_path: Path) -> Path:
    """allowlist.yaml + Tranco snapshot + PSL, the layout the read gate loads."""
    import publicsuffix2

    d = tmp_path / "reload_cfg"
    d.mkdir()
    (d / "allowlist.yaml").write_text(_ALLOWED_CFG)
    with gzip.open(d / "tranco-top-400k.txt.gz", "wt", encoding="utf-8") as fh:
        fh.write("\n".join(_SNAPSHOT) + "\n")
    shutil.copy(Path(publicsuffix2.__file__).resolve().parent / "public_suffix_list.dat",
                d / "public_suffix_list.dat")
    return d


@pytest.fixture
def reload_mcp_server(tmp_path, monkeypatch):
    """A fresh MCP server watching the config above, polling every 0.2s."""
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness

    cfg = _reload_config_dir(tmp_path)
    monkeypatch.setenv("BROWDEN_RELOAD_INTERVAL", str(_RELOAD_INTERVAL_S))
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    harness = McpServerHarness(cache_dir, allowlist_path=cfg / "allowlist.yaml")
    harness.start()
    yield harness, cfg / "allowlist.yaml"
    harness.stop()


async def _new_tab_id(mcp) -> str:
    res = await mcp.call_tool("new_blank_tab", {})
    return json.loads(res.content[0].text)["id"]


def _text(res) -> str:
    return "".join(c.text for c in (res.content or []) if getattr(c, "type", None) == "text")


async def _nav_text(mcp, url, handle) -> str:
    """Lowercased text a navigate(url) produced — tool output or a raised error."""
    try:
        return _text(await mcp.call_tool("navigate", {"url": url, "id": handle})).lower()
    except Exception as e:  # SDK may raise on a server-side ValidationError
        return str(e).lower()


async def _refused(mcp, url, handle) -> bool:
    """True iff the READ GATE refused ``url``, by the gate's own phrase."""
    return "allowlist" in await _nav_text(mcp, url, handle)


async def _reached_the_browser(mcp, url, handle) -> bool:
    """True iff the gate let ``url`` through and Chrome really tried to load it.

    The positive counterpart to ``_refused``. ``_HOST`` is fictitious, so a
    navigation the gate admits fails in Chrome's network stack with
    ``net::ERR_NAME_NOT_RESOLVED`` — a message only reachable *past* the read
    gate. Asserting that, rather than ``not _refused(...)``, means an unrelated
    failure (a renamed tool, a dead tab, a crashed server) fails this test
    instead of satisfying it. See ``review_rules/assert-refusals-positively``.
    """
    return "err_name_not_resolved" in await _nav_text(mcp, url, handle)


async def _wait_until(predicate, deadline_s: float) -> bool:
    end = time.time() + deadline_s
    while time.time() < end:
        if await predicate():
            return True
        await asyncio.sleep(0.1)
    return False


@pytest.mark.asyncio
async def test_the_running_server_tracks_the_watched_file_in_both_directions(
        reload_mcp_server, mcp_client_session):
    """Tighten -> refused; loosen -> admitted again; corrupt -> last good holds.

    All three phases run against one server at a 0.2s poll interval, so the whole
    cycle costs ~1s. The tighten phase is the load-bearing one: it is the only
    check that no memoized allow in ``PopularityAllowlist.contains`` survives the
    policy swap, which a dict-constructed config test cannot see.
    """
    harness, allowlist_path = reload_mcp_server
    async with mcp_client_session(harness) as mcp:
        handle = await _new_tab_id(mcp)

        # Listed -> the gate admits it and Chrome really attempts the load.
        assert await _reached_the_browser(mcp, _URL, handle)

        # 1. Tighten: the host falls off the list, and the running server must
        #    refuse the very same navigation within a few poller ticks.
        allowlist_path.write_text(_DISALLOWED_CFG)
        assert await _wait_until(lambda: _refused(mcp, _URL, handle), 15.0), \
            "the tightening edit was never picked up by the hot-reload poller"

        # 2. Loosen again: the fail-open direction must also land with no
        #    restart (absorbed from the deleted test_hot_reload.py).
        allowlist_path.write_text(_ALLOWED_CFG)
        assert await _wait_until(lambda: _reached_the_browser(mcp, _URL, handle), 15.0), \
            "the loosening edit was never picked up by the hot-reload poller"

        # 3. Corrupt the watched file: unparseable YAML. The poller must keep the
        #    last-good policy rather than fall open or die.
        #
        #    This is the one wait here that is not a poll, because the claim is
        #    an ABSENCE -- the policy must NOT change -- and there is no event to
        #    poll for. review_rules/no-unconditional-sleeps bans sleeping out a
        #    production interval and bans a sleep too short to be meaningful;
        #    this is 10x the TIGHTENED 0.2s interval, so the poller has
        #    provably re-stat'd and rejected the file several times over, and it
        #    costs 2s rather than the 25s the deleted test slept. The step after
        #    it is what makes this falsifiable: if the poller had died on the bad
        #    file, the good save below would never land.
        allowlist_path.write_text("read: {enabled: true\n  broken: [")
        await asyncio.sleep(_RELOAD_INTERVAL_S * 10)
        assert await _reached_the_browser(mcp, _URL, handle), \
            "a broken save must leave the last-good policy in force"
        # And the poller is still alive: a good save after a bad one still lands.
        allowlist_path.write_text(_DISALLOWED_CFG)
        assert await _wait_until(lambda: _refused(mcp, _URL, handle), 15.0), \
            "the poller stopped reloading after rejecting a broken file"
