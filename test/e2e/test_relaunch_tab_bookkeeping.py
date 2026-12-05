"""End-to-end: what a Chrome relaunch does to this session's window bookkeeping.

A relaunch happens for reasons the agent never asked for — the operator edits
``infra.software_webgl``, a Chrome upgrade is picked up, a browser that died is
healed — and every one of them starts a browser that comes up with a window of
its own. Whether that window becomes the tab the caller asked for or is left
open beside it is only observable against a real browser: the leak *is* the gap
between Chrome's actual window list and browden's registry, and no fake can show
it (it would have to be taught the gap first). Hence e2e. See issue #212.

Driven at the session-manager layer, like test_software_webgl.py: the mode is
read through a getter over a dict the test flips, which is exactly what a hot
reload hands a live session, and the manager takes ``max_tabs`` per call, so a
cap of ``infra.max_tabs_per_session: 1`` needs no second server.

A cap of 1 is the sharp case. Chrome cannot be told to start with no window, so
while that window counted as somebody's tab, a cap of 1 could never be
satisfied: the session was at its cap before anything was opened, the reclaim
had nothing *tracked* to close, and every later open failed the same way. At
higher caps the same leak only shrank the budget — one window per relaunch.
"""
import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from gates import OPEN_READ_GATE


@pytest.fixture
def config():
    """The live ``infra.software_webgl`` value; flipping it relaunches Chrome."""
    return {"software_webgl": False}


@pytest.fixture
def session(new_backend, tmp_path, config):
    """A manager over a real headless Chrome, with no reaper to sweep behind it."""
    manager = BrowserSessionManager(
        new_backend(tmp_path / "profile"), namespace="e2e", start_reaper=False,
        software_webgl=lambda: config["software_webgl"])
    return manager


def _windows(session) -> int:
    """How many windows the real browser has, whatever this session tracks."""
    return len(session._backend.list_handles())


@pytest.mark.asyncio
async def test_a_cap_of_one_opens_the_one_tab_it_allows(session):
    tab = await session.new_blank_tab(max_tabs=1)

    assert _windows(session) == 1                       # the launch's own window...
    open_ids = {t["id"] for t in await session.list_tabs(gate=OPEN_READ_GATE)}
    assert open_ids == {tab["id"]}                      # ...and it is the agent's tab

    # Still a cap of 1, not a cap of 2: the next open has nothing to adopt.
    with pytest.raises(RuntimeError, match="session limit of 1 tabs reached"):
        await session.new_blank_tab(max_tabs=1)


@pytest.mark.asyncio
async def test_a_relaunch_at_a_cap_of_one_leaves_the_session_usable(session, config):
    """The hard wedge: one relaunch used to kill a cap-of-1 session for good."""
    first = await session.new_blank_tab(max_tabs=1)

    config["software_webgl"] = True          # the operator's edit, hot-reloaded
    second = await session.new_blank_tab(max_tabs=1)

    assert second["relaunched"] is True
    assert second["id"] != first["id"]       # its browser is gone, and so is its id
    assert _windows(session) == 1
    assert session._registry.tracked_ids() == [second["id"].split("-", 1)[1]]
    # The replacement session is a working one: the tab drives like any other.
    assert (await session.select_tab(second["id"]))["selected"] == second["id"]


@pytest.mark.asyncio
async def test_relaunching_repeatedly_never_grows_the_window_count(session, config):
    """The leak itself: one untracked window per relaunch, which nothing reclaims.

    Checked at a cap that is never in the way, so what is asserted is the window
    arithmetic rather than the error the cap would have raised.
    """
    tab = await session.new_blank_tab(max_tabs=10)
    assert _windows(session) == 1

    for mode in (True, False, True):
        config["software_webgl"] = mode
        tab = await session.new_blank_tab(max_tabs=10)
        assert tab["relaunched"] is True
        # One window per relaunch, not one more each time, and the tab the
        # caller holds is that window rather than something beside it.
        assert _windows(session) == 1
        assert session._registry.tracked_ids() == [tab["id"].split("-", 1)[1]]

    open_tabs = await session.list_tabs(gate=OPEN_READ_GATE)
    assert [t["id"] for t in open_tabs] == [tab["id"]]
