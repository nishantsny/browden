"""The software-WebGL mode from the config inwards, at the tab-opening boundary.

``infra.software_webgl`` is one global switch the operator owns; no tool
parameter chooses it. What is pinned here is the session's half of that: every
``new_blank_tab`` asserts the configured mode *before* it opens the tab, so the
tab is born in the browser the current config asks for — and when the config no
longer matches the browser that is running, the switch costs the whole browser,
with the bookkeeping a relaunch forces (the replaced browser's tabs are gone, so
their ids and cached DOM go with them).

The reaper tick's half — a session nobody is opening tabs in converging on its
own — lives next to the other reaper tests in
test/unit/web_navigator/test_session.py. The ``new_blank_tab`` result reports
``relaunched``, which is how a caller learns its other ids just died, and
deliberately not the mode: that is the operator's setting, not the caller's.
"""
import inspect

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from browden.web_navigator.tab_id import format_tab_id

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web_navigator"))
from test_session import FakeBackend, LiveCountBackend          # noqa: E402

NAMESPACE = "ns"


def _session(backend, config=None):
    """A session whose ``infra.software_webgl`` is ``config`` — a dict a test can flip.

    The getter is the real wiring (the server hands one over the live allowlist),
    so flipping ``config["software_webgl"]`` between calls is exactly what a hot
    reload does to a running session.
    """
    config = config if config is not None else {"software_webgl": False}
    return BrowserSessionManager(backend, namespace=NAMESPACE, start_reaper=False,
                                 software_webgl=lambda: config["software_webgl"])


@pytest.mark.asyncio
async def test_the_default_is_off_and_costs_nothing():
    backend = LiveCountBackend()
    session = _session(backend)

    result = await session.new_blank_tab(max_tabs=10)

    # The mode is asserted on every call, but a browser already in it is left
    # strictly alone: no relaunch, so the ordinary path pays nothing.
    assert ("set_software_webgl", False) in backend.calls
    assert backend.relaunches == []
    assert result["relaunched"] is False
    # The mode itself is not reported: it is the operator's setting, and a
    # caller has no way to act on it.
    assert "software_webgl" not in result


@pytest.mark.asyncio
async def test_a_config_of_true_reaches_a_browser_that_has_not_launched_yet():
    backend = LiveCountBackend()
    backend.running = False          # nothing launched: the mode is just remembered
    session = _session(backend, {"software_webgl": True})

    result = await session.new_blank_tab(max_tabs=10)

    # The first Chrome of a session is *started* in the configured mode, so
    # turning the key on costs a relaunch only where a browser already runs.
    assert backend.software_webgl is True      # remembered for that launch
    assert result["relaunched"] is False


@pytest.mark.asyncio
async def test_turning_the_key_on_under_a_running_browser_relaunches_it():
    backend = LiveCountBackend()
    config = {"software_webgl": False}
    session = _session(backend, config)
    await session.new_blank_tab(max_tabs=10)

    config["software_webgl"] = True          # the operator's edit, hot-reloaded
    result = await session.new_blank_tab(max_tabs=10)

    assert ("set_software_webgl", True) in backend.calls
    assert backend.relaunches == [True]
    assert backend.software_webgl is True
    assert result["relaunched"] is True


@pytest.mark.asyncio
async def test_further_tabs_under_the_same_config_relaunch_nothing():
    backend = LiveCountBackend()
    session = _session(backend, {"software_webgl": True})

    first = await session.new_blank_tab(max_tabs=10)
    second = await session.new_blank_tab(max_tabs=10)

    # Asserting the mode is idempotent, which is what lets every tab assert it.
    assert backend.relaunches == [True]
    assert first["relaunched"] is True
    assert second["relaunched"] is False
    assert backend.software_webgl is True


@pytest.mark.asyncio
async def test_turning_the_key_off_again_relaunches_without_it():
    backend = LiveCountBackend()
    config = {"software_webgl": True}
    session = _session(backend, config)
    await session.new_blank_tab(max_tabs=10)

    config["software_webgl"] = False
    plain = await session.new_blank_tab(max_tabs=10)

    # Symmetric: the config is the mode, so turning it off replaces the browser
    # a second time. The result says so rather than letting the caller discover
    # it through dead tab ids.
    assert backend.relaunches == [True, False]
    assert backend.software_webgl is False
    assert plain["relaunched"] is True


@pytest.mark.asyncio
async def test_the_switch_happens_before_the_tab_is_opened():
    backend = LiveCountBackend()
    session = _session(backend, {"software_webgl": True})

    await session.new_blank_tab(max_tabs=10)

    names = [c[0] if isinstance(c, tuple) else c for c in backend.calls]
    # Order matters: the tab must be opened in the browser the config asks for,
    # not in the one about to be thrown away.
    assert names.index("set_software_webgl") < names.index("new_blank_tab")


@pytest.mark.asyncio
async def test_a_relaunch_drops_the_ids_of_the_browser_it_replaced():
    backend = FakeBackend()
    session = _session(backend, {"software_webgl": True})

    # A tab from before the switch, tracked the way any live tab is.
    session._registry.touch("h1")

    await session.new_blank_tab(max_tabs=10)

    # h1's window died with its browser; keeping the id would hand the agent one
    # whose every use ends in the tab-gone envelope.
    assert session._registry.tracked_ids() == ["h2"]


@pytest.mark.asyncio
async def test_a_relaunch_whose_replacement_never_comes_up_still_drops_the_old_ids():
    """The ids must go when the teardown happened, not when the new tab succeeded.

    The old browser is stopped before anything about the replacement can fail,
    and plenty can — a devtools timeout, a Chrome binary replaced mid-upgrade.
    Here the replacement cannot even be enumerated, so the open raises past the
    caller with the dead browser's handles still tracked unless the drop runs on
    the failing path too (issue #212). The next sweep's reconcile would heal it,
    but until then ``list_tabs`` reports tabs that no longer exist.
    """
    backend = FakeBackend()
    session = _session(backend, {"software_webgl": True})
    session._registry.touch("h1")
    session._cache._entries["h1"] = object()        # and its parsed DOM
    backend.live = None                             # the replacement never answers

    with pytest.raises(RuntimeError, match="list_handles unavailable"):
        await session.new_blank_tab(max_tabs=10)

    assert backend.relaunches == [True]              # the old browser really went down
    assert session._registry.tracked_ids() == []     # ...and took its ids with it
    assert "h1" not in session._cache._entries


@pytest.mark.asyncio
async def test_no_relaunch_keeps_the_other_tabs():
    backend = FakeBackend()
    session = _session(backend)
    session._registry.touch("h1")

    await session.new_blank_tab(max_tabs=10)          # already off

    assert sorted(session._registry.tracked_ids()) == ["h1", "h2"]


@pytest.mark.asyncio
async def test_the_new_tabs_id_is_the_one_that_survives():
    backend = FakeBackend()
    session = _session(backend, {"software_webgl": True})
    session._registry.touch("h1")

    result = await session.new_blank_tab(max_tabs=10)

    assert result["id"] == format_tab_id(NAMESPACE, "h2")
    assert session._registry.tracked_ids() == ["h2"]


@pytest.mark.asyncio
async def test_the_tool_takes_no_mode_and_asks_the_session_for_none(monkeypatch):
    """The wire surface: no ``software_webgl`` parameter, and none passed inwards."""
    from browden.mcp import server

    assert "software_webgl" not in inspect.signature(server.new_blank_tab).parameters

    seen = {}

    class FakeSession:
        async def new_blank_tab(self, max_tabs, incognito=False):
            seen["max_tabs"] = max_tabs
            return {"id": "ns-h1"}

    monkeypatch.setattr(server._store, "get_or_create_session", lambda *a, **k: FakeSession())

    # A session that would reject a mode argument: the tool must not pass one.
    await server.new_blank_tab()
    assert seen["max_tabs"] > 0

    with pytest.raises(TypeError):
        await server.new_blank_tab(software_webgl=True)
