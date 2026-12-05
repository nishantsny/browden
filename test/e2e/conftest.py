"""Shared setup for the e2e suite: real Chrome, headless, isolated profile.

The backend reads ``BROWDEN_HEADLESS`` and ``XDG_CACHE_HOME`` when it
launches Chrome, so this autouse fixture sets both *before* any backend is
built. Headless lets the suite run without a display (CI, a server box); a
throwaway profile under a temp ``XDG_CACHE_HOME`` keeps the test out of the
user's real persistent profile and avoids the "user data directory is already
in use" clash with a warm background session.
"""
import pytest


def pytest_configure(config):
    # The suite is slow enough that a bare dot per test leaves a maintainer
    # watching a deploy unable to tell progress from a hang; progress.py adds a
    # completion counter alongside pytest's status characters.
    import sys
    import os
    sys.path.insert(0, os.path.dirname(__file__))
    from progress import register
    register(config)


@pytest.fixture
def new_backend():
    """Factory for e2e Chrome backends with guaranteed, centralized teardown.

    Returns a callable ``make(profile_dir, **kwargs) -> SeleniumChromeBackend``;
    ``kwargs`` go straight to the constructor, so a test can set the navigation
    bound (``page_load_timeout=lambda: 3``) instead of waiting out the default. Every
    backend it hands out is registered and torn down via ``backend.shutdown()``
    after the test — on pass, on failure, and even if a later setup step raises
    once the backend has been made. ``shutdown()`` (not ``driver.quit()``) is
    what actually terminates the Chrome the backend launched; routing all
    fixtures through here means no test has to write — or can forget — that
    cleanup, and one backend's failed shutdown never strands the others.
    """
    from browden.web_navigator.selenium_chrome import SeleniumChromeBackend

    made = []

    def make(profile_dir, **kwargs):
        backend = SeleniumChromeBackend(profile_dir=str(profile_dir), **kwargs)
        made.append(backend)
        return backend

    yield make

    for backend in made:
        try:
            backend.shutdown()
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _headless_isolated_chrome(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWDEN_HEADLESS", "1")
    # The server's _default_profile_dir() reads XDG_CACHE_HOME live, so pointing
    # the env at a throwaway location keeps the test off the user's real profile.
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    yield


@pytest.fixture(scope="session")
def mcp_server(tmp_path_factory):
    import sys
    import os
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness
    cache_dir = tmp_path_factory.mktemp("harness_cache")
    # The read gate special-cases un-navigated browser tabs (about:blank and the
    # chrome://new-tab-page/ new-tab page), so this suite runs under the repo sample
    # allowlist and its blank / new tabs stay readable and are not closed.
    harness = McpServerHarness(cache_dir)
    harness.start()
    yield harness
    harness.stop()


@pytest.fixture
def mcp_server_low_caps(tmp_path):
    """A fresh MCP server capped at 2 browser sessions / 2 tabs per session.

    Function-scoped (not shared like ``mcp_server``): the session cap is
    process-global store state, so each cap test needs its own server with an
    empty store — otherwise sessions opened by one test would eat another's
    slots. The tiny 2/2 caps keep the test cheap (at most two real Chromes).
    """
    import sys
    import os
    sys.path.insert(0, os.path.dirname(__file__))
    from mcp_harness import McpServerHarness

    allowlist = tmp_path / "low_caps_allowlist.yaml"
    allowlist.write_text(
        'read:\n'
        '  website_overrides:\n'
        '    "*": [".*"]\n'
        'infra:\n'
        '  max_browser_sessions: 2\n'
        '  max_tabs_per_session: 2\n'
    )
    cache_dir = tmp_path / "harness_cache"
    cache_dir.mkdir()  # the harness opens its log file in here, so it must exist
    harness = McpServerHarness(cache_dir, allowlist_path=allowlist)
    harness.start()
    yield harness
    harness.stop()


@pytest.fixture
def mcp_client_session():
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def _helper(mcp_server):
        from mcp.client.sse import sse_client
        from mcp import ClientSession
        async with sse_client(mcp_server.url) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                yield session
    return _helper
