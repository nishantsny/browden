"""E2e: the software-WebGL switch against a real Chrome.

The unit tests pin the decisions — which argv the next launch gets, when a
relaunch happens, what is forgotten. What they cannot show is that the flag
reaches the browser that is actually running and that the session survives being
replaced underneath it, which is what this checks: Chrome's own command line is
read back from ``/proc``, so the assertion is about the process on this host
rather than about what the code intended to pass it.

The mode comes from ``infra.software_webgl``, a single process-wide allowlist
key, so a session is built here with a getter over a dict the test flips —
exactly what a hot reload does to a live session. All three ways a running
browser converges on an edit are covered against the real process: the push the
config poller makes (``converge_software_webgl``), the next ``new_blank_tab``,
and (with a live reaper on a fast interval) a tick in a session nobody is
opening tabs in. Which of them the *server* calls when is unit-level wiring
(test/unit/mcp/test_server.py drives a real refresher over a real file).

Deliberately *not* asserted here: that the flag makes ``getContext('webgl')``
work. It does on a GPU-less headful host (measured on the deployment box), but
headless Chrome rasterises WebGL in software whether or not the flag is given,
so an assertion on WebGL availability would pass for the wrong reason in CI.
"""
import asyncio
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from browden.mcp.session_management.browser_session_manager import BrowserSessionManager
from browden.web_navigator.utils.network_utils import get_free_port
from gates import OPEN_READ_GATE

sys.path.insert(0, os.path.dirname(__file__))

FLAG = "--enable-unsafe-swiftshader"
REAP_INTERVAL = 0.2
PATIENCE_SECONDS = 15.0


class _Handler(BaseHTTPRequestHandler):
    """Reports whether this browser gave the page a WebGL context."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"""<html><body><div id='state'>pending</div><script>
          const gl = document.createElement('canvas').getContext('webgl');
          document.getElementById('state').textContent = gl ? 'webgl' : 'none';
        </script></body></html>""")

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    port = get_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        thread.join()


@pytest.fixture
def profile(tmp_path):
    return tmp_path / "profile"


@pytest.fixture
def config():
    """The live ``infra.software_webgl`` value; assign ``config["software_webgl"]`` to edit it."""
    return {"software_webgl": False}


@pytest.fixture
def make_session(new_backend, profile, config):
    """``make(reaper=False) -> manager`` reading the mode off ``config``; reaper cancelled after."""
    made: list[BrowserSessionManager] = []

    def make(reaper: bool = False):
        manager = BrowserSessionManager(
            new_backend(profile), namespace="e2e", start_reaper=reaper,
            reap_interval_seconds=lambda: REAP_INTERVAL,
            software_webgl=lambda: config["software_webgl"])
        made.append(manager)
        return manager

    yield make

    for manager in made:
        if manager._reaper_task is not None:
            manager._reaper_task.cancel()


@pytest.fixture
def session(make_session):
    return make_session()


def _browser_command_line(profile_dir):
    """The live browser process's command line for ``profile_dir``, read from /proc.

    An outside observation on purpose: it says what the browser on this host was
    actually started with, not what the backend believes it passed.

    Two quirks are handled here. Chrome rewrites its own ``/proc`` cmdline as a
    single space-joined blob rather than NUL-separated argv, so this matches on
    the text. And only the browser process is wanted: its renderers, zygotes and
    utility processes share the profile but are given their own flag sets, so
    they are excluded by the ``--type=`` every one of them carries.
    """
    want = re.escape(f"--user-data-dir={profile_dir}")
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            line = (entry / "cmdline").read_bytes().decode(errors="replace").replace("\0", " ")
        except OSError:
            continue          # the process exited while we were looking
        if (re.search(rf"{want}(\s|$)", line)
                and "--remote-debugging-port=" in line and "--type=" not in line):
            return line
    return None


def _launched_with_flag(profile_dir):
    line = _browser_command_line(profile_dir)
    assert line, f"no browser process found for {profile_dir}"
    return FLAG in line


async def _open(session):
    return await session.new_blank_tab(max_tabs=10)


async def _wait_until(predicate, message: str) -> None:
    deadline = asyncio.get_running_loop().time() + PATIENCE_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    pytest.fail(f"timed out after {PATIENCE_SECONDS:g}s waiting for: {message}")


@pytest.mark.asyncio
async def test_the_default_browser_runs_without_the_flag(session, profile):
    tab = await _open(session)

    assert tab["relaunched"] is False
    # The mode is the operator's setting, so the result does not carry it; the
    # live process is the honest witness either way.
    assert "software_webgl" not in tab
    assert not _launched_with_flag(profile)


@pytest.mark.asyncio
async def test_the_first_chrome_is_started_in_the_configured_mode(make_session, config, profile):
    config["software_webgl"] = True
    session = make_session()

    tab = await _open(session)

    # The key was on before anything launched, so the mode costs no relaunch at
    # all: Chrome is simply started with the flag.
    assert tab["relaunched"] is False
    assert _launched_with_flag(profile)


@pytest.mark.asyncio
async def test_turning_the_key_on_relaunches_chrome_with_the_flag(session, config, profile):
    await _open(session)
    assert not _launched_with_flag(profile)

    config["software_webgl"] = True          # the operator's edit, hot-reloaded
    tab = await _open(session)

    assert tab["relaunched"] is True
    assert _launched_with_flag(profile)


@pytest.mark.asyncio
async def test_the_relaunched_browser_still_works(session, config, site):
    await _open(session)
    config["software_webgl"] = True
    tab = await _open(session)

    # A tab in the replaced browser navigates and reads like any other: the
    # switch must not leave the session half-attached.
    await session.navigate(f"{site}/page", id=tab["id"], gate=OPEN_READ_GATE)
    state = await session.query_selector("#state", id=tab["id"], gate=OPEN_READ_GATE)

    assert state["found"] is True
    assert state["element"]["text"] in ("webgl", "none")


@pytest.mark.asyncio
async def test_the_old_tabs_id_dies_with_the_browser_it_belonged_to(session, config, site):
    doomed = await _open(session)
    await session.navigate(f"{site}/page", id=doomed["id"], gate=OPEN_READ_GATE)

    config["software_webgl"] = True
    await _open(session)

    # Honest failure rather than a silent answer from some other tab.
    result = await session.navigate(f"{site}/page", id=doomed["id"], gate=OPEN_READ_GATE)
    assert "error" in result
    assert result["id"] == doomed["id"]


@pytest.mark.asyncio
async def test_an_unchanged_config_keeps_the_tabs(make_session, config, site):
    config["software_webgl"] = True
    session = make_session()
    keeper = await _open(session)

    second = await _open(session)

    assert second["relaunched"] is False
    # The earlier tab is still live and drivable: asserting the mode on every
    # tab must cost nothing while the config stands still.
    result = await session.navigate(f"{site}/page", id=keeper["id"], gate=OPEN_READ_GATE)
    assert result["id"] == keeper["id"]


@pytest.mark.asyncio
async def test_turning_it_off_again_relaunches_without_the_flag(make_session, config, profile):
    config["software_webgl"] = True
    session = make_session()
    await _open(session)
    assert _launched_with_flag(profile)

    config["software_webgl"] = False
    tab = await _open(session)

    assert tab["relaunched"] is True
    assert not _launched_with_flag(profile)


@pytest.mark.asyncio
async def test_a_push_replaces_the_running_chrome(make_session, config, profile):
    """The fast path, against a real browser: a reload's push, no tool call after it."""
    session = make_session()
    tab = await _open(session)
    first = session._backend._chrome_proc
    assert not _launched_with_flag(profile)

    config["software_webgl"] = True
    await session.converge_software_webgl()     # what the server's reload hook calls

    assert first.poll() is not None            # that Chrome is really gone
    assert session._registry.tracked_ids() == []
    assert (await session.select_tab(tab["id"]))["error"]
    # The replacement carries the flag, and nothing else had to happen for it.
    fresh = await _open(session)
    assert fresh["relaunched"] is False
    assert _launched_with_flag(profile)
    assert session._backend._chrome_proc is not first


@pytest.mark.asyncio
async def test_a_reaper_tick_converges_a_session_nobody_opens_tabs_in(make_session, config, profile):
    """The backstop: the edit lands even if the push never happened."""
    session = make_session(reaper=True)
    tab = await _open(session)
    first = session._backend._chrome_proc
    assert not _launched_with_flag(profile)

    config["software_webgl"] = True
    # Both, not just the exit: the process is gone while the teardown is still
    # running off the loop, before the tick gets back to dropping the tabs.
    await _wait_until(lambda: first.poll() is not None and not session._registry.tracked_ids(),
                      "the tick to replace the stale-mode Chrome and forget its tabs")

    # The tab the agent held is gone with its browser (expected collateral), and
    # the next call gets a Chrome running in the configured mode.
    assert (await session.select_tab(tab["id"]))["error"]
    fresh = await _open(session)
    assert fresh["id"] != tab["id"]
    assert _launched_with_flag(profile)
    assert session._backend._chrome_proc is not first
