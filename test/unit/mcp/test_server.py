import asyncio
import importlib
import inspect
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from atomicity_harness import TAB, OnePageBackend, make_session
from gated_fakes import gated_list, gated_read, gated_write



def test_server_instructions_state_concurrency_contract():
    """The single-tab-at-a-time contract must reach the agent via MCP instructions."""
    import browden.mcp.server as server
    ins = (server.mcp.instructions or "").lower()
    assert "concurrent requests" in ins  # the serialize-within-a-session contract
    assert "verbatim" in ins  # spells out the tab-id pass-back contract
    assert "list_profiles" in ins  # how the agent learns which profile to use
    # The WebGL mode is the operator's config and nothing the agent can act on,
    # so the instructions spend no tokens on it at all — neither the old
    # parameter nor the key that replaced it.
    assert "webgl" not in ins


def test_tab_entry_point_docs_state_the_concurrency_contract():
    """new_blank_tab / list_tabs descriptions (what the agent reads) spell it out.

    Concurrent requests to one profile are safe (the session serializes them)
    but are not parallel, so the descriptions have to say both — an agent that
    reads only "safe" would expect a speed-up that a single Chrome can't give.
    """
    import browden.mcp.server as server
    for name in ("new_blank_tab", "list_tabs"):
        doc = (getattr(server, name).__doc__ or "").lower()
        assert "concurrent" in doc
        assert "at a time" in doc or "one after another" in doc


def test_no_backend_or_session_at_import():
    """Importing server must not construct a backend, a BrowserSessionManager, or a reaper task."""
    with patch("browden.mcp.server.SeleniumChromeBackend") as mock_backend, \
         patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager") as mock_session:
        import browden.mcp.server as server
        importlib.reload(server)
        assert mock_backend.call_count == 0
        assert mock_session.call_count == 0
        assert server._store._sessions == {}


def test_shutdown_registered_once_and_closes_every_session():
    import browden.mcp.session_management.browser_session_store as store_mod
    from browden.web_navigator.selenium_chrome import SeleniumChromeBackend
    with patch.object(store_mod, "atexit") as mock_atexit, \
         patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager",
               side_effect=lambda *a, **k: MagicMock()):
        store = store_mod.BrowserSessionStore()
        # Building three profiles' sessions registers the atexit hook exactly once.
        # (Constructing a backend launches no Chrome, so this stays cheap.)
        sessions = [store.get_or_create_session(SeleniumChromeBackend(f"/p/{i}"), max_sessions=10) for i in range(3)]
        assert mock_atexit.register.call_count == 1
        hook = mock_atexit.register.call_args.args[0]
        assert hook == store._shutdown
        # Firing it closes every session, once each.
        hook()
        for s in sessions:
            s.close.assert_called_once_with()


def test_shutdown_continues_after_one_session_fails():
    import browden.mcp.session_management.browser_session_store as store_mod
    store = store_mod.BrowserSessionStore()
    bad, good = MagicMock(), MagicMock()
    bad.close.side_effect = RuntimeError("driver already dead")
    store._sessions = {"aa": bad, "bb": good}
    store._shutdown()  # must not raise; the good session still gets closed
    bad.close.assert_called_once_with()
    good.close.assert_called_once_with()


def test_get_session_is_lazy_and_cached():
    import browden.mcp.server as server
    importlib.reload(server)
    # Two backends for the same (default) profile map to one cached session;
    # the store never launches Chrome — building a backend is side-effect-free.
    with patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager") as mock_session_cls:
        s1 = server._store.get_or_create_session(server._backend_for(None), max_sessions=10)
        s2 = server._store.get_or_create_session(server._backend_for(None), max_sessions=10)
        assert s1 is s2
        assert mock_session_cls.call_count == 1


def test_distinct_profile_dirs_get_distinct_sessions(tmp_path):
    import browden.mcp.server as server
    importlib.reload(server)
    a, b = tmp_path / "a", tmp_path / "b"
    with patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager",
               side_effect=lambda *a, **k: MagicMock()) as mock_mgr:
        sa1 = server._store.get_or_create_session(server._backend_for(str(a)), max_sessions=10)
        sa2 = server._store.get_or_create_session(server._backend_for(str(a)), max_sessions=10)
        sb = server._store.get_or_create_session(server._backend_for(str(b)), max_sessions=10)
        # same profile -> same cached session; different profile -> different one
        assert sa1 is sa2
        assert sa1 is not sb
        # each session was built on a backend bound to the (resolved) profile asked for
        profiles = {str(c.args[0].get_profile_dir()) for c in mock_mgr.call_args_list}
        assert profiles == {str(a.resolve()), str(b.resolve())}


def test_get_or_create_session_raises_at_the_session_cap(tmp_path):
    """A new profile beyond max_browser_sessions is refused, not launched."""
    import browden.mcp.session_management.browser_session_store as store_mod
    from browden.web_navigator.selenium_chrome import SeleniumChromeBackend
    with patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager",
               side_effect=lambda *a, **k: MagicMock()):
        store = store_mod.BrowserSessionStore()
        store.get_or_create_session(SeleniumChromeBackend(str(tmp_path / "a")), max_sessions=2)
        store.get_or_create_session(SeleniumChromeBackend(str(tmp_path / "b")), max_sessions=2)
        with pytest.raises(RuntimeError, match="limit of 2 reached"):
            store.get_or_create_session(SeleniumChromeBackend(str(tmp_path / "c")), max_sessions=2)
        assert len(store._sessions) == 2  # the rejected profile left no partial session behind


def test_session_cap_counts_distinct_profiles_not_repeat_requests(tmp_path):
    """The cap counts live sessions, not requests: re-requesting a profile that
    already has a session returns the cached one and never raises — even at the
    cap. Only a genuinely new profile beyond the cap is refused."""
    import browden.mcp.session_management.browser_session_store as store_mod
    from browden.web_navigator.selenium_chrome import SeleniumChromeBackend
    a, b, c = (str(tmp_path / p) for p in "abc")
    with patch("browden.mcp.session_management.browser_session_store.BrowserSessionManager",
               side_effect=lambda *a, **k: MagicMock()):
        store = store_mod.BrowserSessionStore()
        sa = store.get_or_create_session(SeleniumChromeBackend(a), max_sessions=2)
        sb = store.get_or_create_session(SeleniumChromeBackend(b), max_sessions=2)
        # Sitting exactly at the cap, repeat requests for existing profiles reuse
        # their session and never trip the limit.
        assert store.get_or_create_session(SeleniumChromeBackend(a), max_sessions=2) is sa
        assert store.get_or_create_session(SeleniumChromeBackend(b), max_sessions=2) is sb
        # Only a brand-new profile beyond the cap is what actually raises.
        with pytest.raises(RuntimeError, match="limit of 2 reached"):
            store.get_or_create_session(SeleniumChromeBackend(c), max_sessions=2)


def test_digest_collision_extends_namespace(tmp_path):
    import hashlib
    import browden.mcp.server as server
    importlib.reload(server)
    key = str(server._resolve_profile_dir(str(tmp_path / "p")))
    full = hashlib.sha256(key.encode()).hexdigest()
    # Another profile already owns this key's 8-char prefix.
    server._store._sessions[full[:8]] = MagicMock()
    assert server._store.digest_for(key) == full[:9]
    assert server._store.digest_for(key) == full[:9]  # memoized, stable across calls


def test_resolve_profile_dir_is_stable_and_distinguishes_dirs(tmp_path):
    import browden.mcp.server as server
    importlib.reload(server)
    # None is stable across calls (so the default profile maps to one session).
    assert server._resolve_profile_dir(None) == server._resolve_profile_dir(None)
    # Distinct dirs yield distinct paths; the same dir is stable.
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    assert server._resolve_profile_dir(a) == server._resolve_profile_dir(a)
    assert server._resolve_profile_dir(a) != server._resolve_profile_dir(b)


def test_default_profile_dir_honours_xdg(monkeypatch, tmp_path):
    import browden.mcp.server as server
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert server._default_profile_dir() == tmp_path / "browden" / "chrome-profile"


def test_default_cache_root_linux(monkeypatch, tmp_path):
    import browden.mcp.server as server
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    # Patch Path.home() directly: it reads USERPROFILE on Windows and HOME on
    # POSIX, so setting $HOME wouldn't steer it on the Windows CI runner.
    monkeypatch.setattr(server.Path, "home", lambda: tmp_path)
    assert server._default_cache_root("linux", "posix") == tmp_path / ".cache"


def test_default_cache_root_macos(monkeypatch, tmp_path):
    import browden.mcp.server as server
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(server.Path, "home", lambda: tmp_path)
    assert server._default_cache_root("darwin", "posix") == tmp_path / "Library" / "Caches"


def test_default_cache_root_windows(monkeypatch, tmp_path):
    import browden.mcp.server as server
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    assert server._default_cache_root("win32", "nt") == tmp_path / "AppData" / "Local"


def test_default_cache_root_xdg_wins_on_every_platform(monkeypatch, tmp_path):
    import browden.mcp.server as server
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert server._default_cache_root("darwin", "posix") == tmp_path  # even on mac
    # ...and the profile dir hangs the fixed subpath off it.
    assert server._default_profile_dir() == tmp_path / "browden" / "chrome-profile"


def _fake_session(**methods):
    s = MagicMock()
    s.is_live = AsyncMock(return_value=True)
    for name, value in methods.items():
        setattr(s, name, AsyncMock(return_value=value))
    return s


@pytest.mark.asyncio
async def test_list_pages_tool_delegates_and_stamps_namespace():
    import browden.mcp.server as server
    importlib.reload(server)
    # The session composes its own tabs' ids and returns finished wire dicts;
    # list_tabs just aggregates them across sessions.
    # google.com is read-allowed (mini Tranco fixture), so the tab is kept as-is.
    tab = {"id": "pre-h1", "url": "https://www.google.com/", "title": "t",
           "selected": "True", "profile_dir": "/fake/path"}
    session = _fake_session(list_tabs=[tab])
    server._store._sessions["pre"] = session
    result = await server.list_tabs()
    assert result == [tab]
    session.list_tabs.assert_awaited_once()
    session.close_tab.assert_not_called()  # allowlisted tab is never closed


@pytest.mark.asyncio
async def test_list_pages_skips_dead_sessions_without_driving_them():
    import browden.mcp.server as server
    importlib.reload(server)
    live = _fake_session(list_tabs=[{"id": "aa-h1", "url": "https://www.google.com/", "title": "t", "selected": "True", "profile_dir": "/a"}])
    dead = _fake_session(list_tabs=[{"id": "bb-h1", "url": "https://www.google.com/", "title": "t", "selected": "True", "profile_dir": "/b"}])
    dead.is_live = AsyncMock(return_value=False)
    server._store._sessions.update({"aa": live, "bb": dead})
    result = await server.list_tabs()
    assert [p["id"] for p in result] == ["aa-h1"]
    # The dead session is skipped entirely — never driven (no Chrome relaunch).
    dead.list_tabs.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_profiles_returns_configured_profiles_and_the_default(monkeypatch, tmp_path):
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.common.profile import canonical_profile_dir
    from browden.mcp.validator import BrowdenRuntimeConfiguration
    importlib.reload(server)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    default = str(server._default_profile_dir())
    # Canonical paths, spelled the way the allowlist and the session layer key
    # them — a literal "/profiles/x" gains a drive letter on Windows.
    bare, scratch, adhoc = (str(canonical_profile_dir(tmp_path / name))
                            for name in ("bare", "scratch", "adhoc"))

    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
        BrowdenRuntimeConfiguration({"profiles": {
            scratch: {"description": "Scratch, no logins.", "allow_all": True},
            bare: {},
        }})))
    # Two sessions opened at runtime: one on a configured profile (the allowlist
    # entry wins), one on a path the allowlist never names.
    server._store._sessions.update({
        "aa": _profiled_session(scratch),
        "bb": _profiled_session(adhoc),
    })
    with patch.object(server._store, "get_or_create_session") as get_session:
        result = await server.list_profiles()
    get_session.assert_not_called()  # reads config and the session list only; no Chrome
    runtime = server.RUNTIME_PROFILE_DESCRIPTION
    assert result == [
        {"profile_dir": bare, "source": "allowlist", "description": None,
         "default": False},
        {"profile_dir": scratch, "source": "allowlist",
         "description": "Scratch, no logins.", "default": False},
        *sorted([
            {"profile_dir": adhoc, "source": "runtime", "description": runtime,
             "default": False},
            # Not in the config and never opened, but always usable.
            {"profile_dir": default, "source": "runtime", "description": runtime,
             "default": True},
        ], key=lambda p: p["profile_dir"]),
    ]

    # When the config describes the default profile, it is listed once, from there.
    server._store._sessions.clear()
    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
        BrowdenRuntimeConfiguration({"profiles": {default: {"description": "Real logins."}}})))
    assert await server.list_profiles() == [
        {"profile_dir": default, "source": "allowlist", "description": "Real logins.",
         "default": True}]


@pytest.mark.asyncio
async def test_new_blank_tab_tool_delegates_and_stamps_namespace():
    import browden.mcp.server as server
    importlib.reload(server)
    # The session composes the new tab's id itself and returns the wire dict;
    # the tool just gets the session and returns it.
    session = _fake_session(new_blank_tab={"id": "pre-h1", "url": "u", "title": "t", "selected": "True", "profile_dir": "/p"})
    with patch.object(server._store, "get_or_create_session", return_value=session):
        result = await server.new_blank_tab(profile_dir=None)
    session.new_blank_tab.assert_awaited_once()
    assert result == {"id": "pre-h1", "url": "u", "title": "t", "selected": "True", "profile_dir": "/p"}


@pytest.mark.asyncio
async def test_new_blank_tab_hands_the_session_a_live_reap_interval(monkeypatch):
    """The configured cadence reaches the reaper, and keeps tracking the config.

    The wiring is the point: `infra.reap_interval_seconds` is only useful if the
    value the session's reaper reads each tick is the *current* one, so what the
    store receives must be a getter over the live allowlist — not a number
    snapshotted when the session happened to be created.
    """
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration
    importlib.reload(server)

    session = _fake_session(new_blank_tab={"id": "pre-h1"})
    with patch.object(server._store, "get_or_create_session", return_value=session) as get_session:
        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({"infra": {"reap_interval_seconds": 600}})))
        await server.new_blank_tab(profile_dir=None)

        interval = get_session.call_args.kwargs["reap_interval_seconds"]
        assert interval() == 600

        # A hot reload swaps the allowlist in place; the same getter must now
        # report the new cadence, with no new session and no restart.
        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({"infra": {"reap_interval_seconds": 30}})))
        assert interval() == 30


@pytest.mark.asyncio
async def test_new_blank_tab_hands_the_session_a_live_auto_restart_switch(monkeypatch):
    """`infra.auto_restart_on_chrome_update` reaches the reaper as a getter too.

    Turning it off must stop the next tick from restarting Chrome, without a
    new session or a server restart, so the store must get the live value.
    """
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration
    importlib.reload(server)

    session = _fake_session(new_blank_tab={"id": "pre-h1"})
    with patch.object(server._store, "get_or_create_session", return_value=session) as get_session:
        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({})))
        await server.new_blank_tab(profile_dir=None)

        enabled = get_session.call_args.kwargs["auto_restart_on_chrome_update"]
        assert enabled() is True  # on by default

        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({"infra": {"auto_restart_on_chrome_update": False}})))
        assert enabled() is False


@pytest.mark.asyncio
async def test_new_blank_tab_hands_the_session_a_live_software_webgl_switch(monkeypatch):
    """`infra.software_webgl` reaches the session as a getter, not a snapshot.

    It is the only way the operator can choose the mode — the tool takes no
    parameter for it — and the session re-reads it on every tick and every tab,
    so turning the key on must be visible through the getter the store was
    handed, with no new session and no server restart.
    """
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration
    importlib.reload(server)

    session = _fake_session(new_blank_tab={"id": "pre-h1"})
    with patch.object(server._store, "get_or_create_session", return_value=session) as get_session:
        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({})))
        await server.new_blank_tab(profile_dir=None)

        enabled = get_session.call_args.kwargs["software_webgl"]
        assert enabled() is False  # off by default

        monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(
            BrowdenRuntimeConfiguration({"infra": {"software_webgl": True}})))
        assert enabled() is True


@pytest.mark.asyncio
async def test_a_reloaded_software_webgl_reaches_a_live_session_with_no_tool_call(
        tmp_path, monkeypatch):
    """The push path, through the production wiring: file edit -> poller -> Chrome.

    `infra.software_webgl` is only given to Chrome on its command line, so a
    browser already running converges only by being replaced. The lifespan
    registers the server's hook on the refresher, the poller awaits it after the
    swap, and the session restarts within a poll interval — no tool call, no
    waiting for the reaper.
    """
    import sys
    from pathlib import Path as _Path
    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "web_navigator"))
    from test_session import FakeBackend

    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    importlib.reload(server)

    cfg = tmp_path / "allowlist.yaml"
    cfg.write_text("infra:\n  software_webgl: false\n")
    monkeypatch.setattr(server, "_refresher",
                        RuntimeConfigurationRefresher.from_path(cfg, interval=0.01))
    backend = FakeBackend()
    monkeypatch.setattr(server, "_backend_for", lambda profile_dir: backend)

    tab = await server.new_blank_tab()          # the only tool call in the test
    session = server._store.route(tab["id"])
    try:
        assert backend.relaunches == []

        async with server._runtime_configuration_lifespan(None):
            cfg.write_text("infra:\n  software_webgl: true\n")   # the operator's edit
            for _ in range(400):
                await asyncio.sleep(0.01)
                if backend.relaunches:
                    break

        assert backend.relaunches == [True]
        # Nothing was in flight to be told `relaunched`, so the tab the agent
        # holds must be forgotten rather than left pointing at a dead window.
        assert session._registry.tracked_ids() == []
    finally:
        session.close()


@pytest.mark.asyncio
async def test_a_reload_that_changes_nothing_else_leaves_chrome_alone(tmp_path, monkeypatch):
    """A reload is not itself a reason to restart: only a *changed* mode is."""
    import sys
    from pathlib import Path as _Path
    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "web_navigator"))
    from test_session import FakeBackend

    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    importlib.reload(server)

    cfg = tmp_path / "allowlist.yaml"
    cfg.write_text("infra:\n  software_webgl: false\n")
    monkeypatch.setattr(server, "_refresher",
                        RuntimeConfigurationRefresher.from_path(cfg, interval=0.01))
    backend = FakeBackend()
    monkeypatch.setattr(server, "_backend_for", lambda profile_dir: backend)

    tab = await server.new_blank_tab()
    session = server._store.route(tab["id"])
    try:
        async with server._runtime_configuration_lifespan(None):
            # A real reload (the tab cap changes) that leaves the mode as it was.
            cfg.write_text("infra:\n  software_webgl: false\n  max_tabs_per_session: 3\n")
            for _ in range(400):
                await asyncio.sleep(0.01)
                if server._refresher.runtime_configuration.max_tabs_per_session == 3:
                    break
            assert server._refresher.runtime_configuration.max_tabs_per_session == 3
            await asyncio.sleep(0.05)           # the hook has had its chance

        assert backend.relaunches == []
        assert session._registry.tracked_ids() == [tab["id"].split("-", 1)[1]]
    finally:
        session.close()


@pytest.mark.asyncio
async def test_new_blank_tab_takes_no_software_webgl_parameter():
    """The mode is the operator's config, so the tool must not accept it per call.

    Nor document it: the docstring is sent to the agent, which cannot act on a
    setting it has no way to change. ``relaunched`` is the part it must act on,
    so that one stays described.
    """
    import browden.mcp.server as server
    importlib.reload(server)

    assert "software_webgl" not in inspect.signature(server.new_blank_tab).parameters
    assert "webgl" not in (server.new_blank_tab.__doc__ or "").lower()
    assert "relaunched" in (server.new_blank_tab.__doc__ or "")

    session = _fake_session(new_blank_tab={"id": "pre-h1"})
    with patch.object(server._store, "get_or_create_session", return_value=session):
        with pytest.raises(TypeError):
            await server.new_blank_tab(software_webgl=True)


@pytest.mark.asyncio
async def test_navigate_tool_validates_then_delegates():
    import browden.mcp.server as server
    importlib.reload(server)
    # The store routes "pre-h1" to its session; the session composes the id in
    # the wire dict it returns.
    session = _fake_session(navigate={"id": "pre-h1", "url": "https://amazon.com", "title": "t", "selected": "True", "profile_dir": "/p"})
    with patch.object(server._store, "route", return_value=session):
        result = await server.navigate("amazon.com", "pre-h1")
    # normalized by validate_url; the session gates the landing with ``gate``
    session.navigate.assert_awaited_once_with("https://amazon.com/", id="pre-h1", gate=ANY)
    assert result["url"] == "https://amazon.com"
    assert result["id"] == "pre-h1"


@pytest.mark.asyncio
async def test_navigate_tool_rejects_non_allowlisted_read():
    # The shipped sample gates reads by Tranco top-sites; an obscure host is denied
    # before the session is ever routed.
    from browden.mcp.validator import ValidationError
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session(navigate={"id": "pre-h1"})
    with patch.object(server._store, "route", return_value=session):
        with pytest.raises(ValidationError, match="not on allowlist"):
            await server.navigate("nonexistent-xyz-9876.test", "pre-h1")
    session.navigate.assert_not_awaited()


@pytest.mark.asyncio
async def test_navigate_tool_requires_page_id():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(TypeError):
        await server.navigate("amazon.com")


@pytest.mark.asyncio
async def test_navigate_bounces_when_redirect_lands_off_allowlist():
    # M3: the input URL is allowlisted (amazon.com is a Tranco top-site) but a
    # redirect parks the tab on an off-allowlist host. The landing is re-gated,
    # the tab is bounced to about:blank, and an error envelope is returned.
    import browden.mcp.server as server
    importlib.reload(server)
    backend = OnePageBackend("about:blank", {}, redirects={
        "https://amazon.com/": "https://nonexistent-xyz-9876.test/landing"})
    with patch.object(server._store, "route", return_value=make_session(backend)):
        result = await server.navigate("amazon.com", TAB)
    assert "error" in result and "allowlist" in result["error"]
    assert backend.url == "about:blank"  # the tab was reset


@pytest.mark.asyncio
async def test_navigate_passes_through_when_landing_on_allowlist():
    # A landing that is itself allowlisted (amazon.com, Tranco) is returned as-is,
    # with no about:blank bounce.
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session(navigate={
        "id": "pre-h1", "url": "https://amazon.com/", "title": "t",
        "selected": "True", "profile_dir": "/p"})
    with patch.object(server._store, "route", return_value=session):
        result = await server.navigate("amazon.com", "pre-h1")
    assert result["url"] == "https://amazon.com/"
    assert all(c.args[0] != "about:blank"
               for c in session.navigate.await_args_list if c.args)


@pytest.mark.asyncio
async def test_navigate_bounces_when_landing_on_non_web_scheme():
    # A redirect that ends on a non-allowlisted scheme (chrome://, data:, blob:)
    # is NOT waved through — it is re-gated like any other landing and bounced.
    import browden.mcp.server as server
    importlib.reload(server)
    backend = OnePageBackend("about:blank", {}, redirects={"https://amazon.com/": "chrome://settings/"})
    with patch.object(server._store, "route", return_value=make_session(backend)):
        result = await server.navigate("amazon.com", TAB)
    assert "error" in result
    assert backend.url == "about:blank"


@pytest.mark.asyncio
async def test_navigate_passes_through_when_landing_on_about_blank():
    # about:blank is allowed explicitly by validate_url, so a tab that legitimately
    # rests there (e.g. a 204/download) re-gates clean — no bounce, no error.
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session(navigate={
        "id": "pre-h1", "url": "about:blank", "title": "", "selected": "True",
        "profile_dir": "/p"})
    with patch.object(server._store, "route", return_value=session):
        result = await server.navigate("amazon.com", "pre-h1")
    assert result["url"] == "about:blank"
    assert "error" not in result


@pytest.mark.asyncio
async def test_invalidate_dom_cache_tool_delegates_without_driving_the_browser():
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session(invalidate_dom_cache={"id": "pre-h1", "invalidated": True},
                            document_url="https://www.google.com/")
    with patch.object(server._store, "route", return_value=session):
        result = await server.invalidate_dom_cache(id="pre-h1")
    assert result == {"id": "pre-h1", "invalidated": True}
    session.invalidate_dom_cache.assert_awaited_once_with(id="pre-h1")
    # Discarding server-side state exposes no page content, so it costs no
    # driver round-trip: unlike the read tools, it never asks for document_url.
    session.document_url.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalidate_dom_cache_tool_requires_page_id():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(TypeError):
        await server.invalidate_dom_cache()


@pytest.mark.asyncio
async def test_invalidate_dom_cache_tool_passes_through_tab_gone_envelope():
    import browden.mcp.server as server
    importlib.reload(server)
    envelope = {"id": "pre-h9", "error": "tab pre-h9 is no longer open — call list_tabs for current tabs"}
    session = _fake_session(invalidate_dom_cache=envelope)
    with patch.object(server._store, "route", return_value=session):
        assert await server.invalidate_dom_cache(id="pre-h9") == envelope


@pytest.mark.asyncio
async def test_force_reload_page_tool_requires_page_id():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(TypeError):
        await server.force_reload_tab()


@pytest.mark.asyncio
async def test_dom_tools_delegate_with_kwargs():
    import browden.mcp.server as server
    importlib.reload(server)
    # The session gates the tab itself (with the ``gate`` it is handed), so the
    # tool just delegates — the gate is pinned in test_read_gate_atomicity.py.
    session = _fake_session(
        get_element_by_id={"found": False, "element": None},
        query_selector_all={"total_count": 0, "elements": []},
        force_reload_tab={"reloaded": True},
    )
    # _route is patched to a fixed (session, handle); the backend always sees the
    # raw handle "h1", never the composite id the tool was called with.
    with patch.object(server._store, "route", return_value=session):
        await server.get_element_by_id("x", "pre-h1", include_html=True, max_html_bytes=10)
        await server.query_selector_all(".a", "pre-h1", limit=3, offset=6)
        await server.force_reload_tab(id="pre-h2")
    session.get_element_by_id.assert_awaited_once_with(
        "x", id="pre-h1", gate=ANY, include_html=True, max_html_bytes=10)
    session.query_selector_all.assert_awaited_once_with(
        ".a", id="pre-h1", gate=ANY, limit=3, offset=6, include_html=False, max_html_bytes=4096)
    session.force_reload_tab.assert_awaited_once_with(id="pre-h2", gate=ANY)


@pytest.mark.asyncio
async def test_dom_tool_requires_page_id():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(TypeError):
        await server.query_selector(".a")  # handle is required, no "active tab" default


@pytest.mark.asyncio
async def test_screenshot_tool_returns_image():
    import browden.mcp.server as server
    importlib.reload(server)
    png = b"\x89PNG\r\n\x1a\n" + b"fakepixels"
    session = _fake_session()
    session.screenshot = gated_read(url="https://www.google.com/", result=png)
    with patch.object(server._store, "route", return_value=session):
        result = await server.screenshot("pre-h1")
    assert session.screenshot.performed == [((), {})]
    assert isinstance(result, server.Image)
    # The image carries the raw PNG bytes the session produced.
    assert result.data == png


@pytest.mark.asyncio
async def test_screenshot_tool_returns_tab_gone_envelope():
    # A closed tab comes back from the session as the standard tab-gone envelope,
    # which the tool passes through rather than wrapping as an image.
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session()
    session.screenshot = gated_read(url=None, result=b"never")
    with patch.object(server._store, "route", return_value=session):
        result = await server.screenshot("pre-h9")
    assert result == {"error": "tab pre-h9 is no longer open — call list_tabs for current tabs",
                      "id": "pre-h9"}
    assert session.screenshot.performed == []


@pytest.mark.asyncio
async def test_screenshot_tool_requires_page_id():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(TypeError):
        await server.screenshot()  # handle is required, no "active tab" default


def test_route_unknown_page_id_raises():
    import browden.mcp.server as server
    importlib.reload(server)
    with pytest.raises(server.UnknownTabError):
        server._store.route("unknown-1234")


def test_route_selects_session_by_namespace(tmp_path):
    import browden.mcp.server as server
    importlib.reload(server)
    key = str(server._resolve_profile_dir(str(tmp_path / "p")))
    ns = server._store.digest_for(key)
    session = MagicMock()
    server._store._sessions[ns] = session
    # The namespace prefix selects the session; the session itself splits off
    # its own handle (which may contain further dashes) from there.
    assert server._store.route(f"{ns}-CDwindow-ABC123") is session


@pytest.mark.asyncio
async def test_tool_returns_envelope_for_unknown_page_id():
    """The @_tool wrapper converts UnknownTabError into the standard envelope."""
    import browden.mcp.server as server
    importlib.reload(server)
    result = await server.query_selector("body", id="deadbeef-123")
    assert "error" in result
    assert result["id"] == "deadbeef-123"


# -- H2: read gate on the DOM-read / screenshot / list_tabs tools -------------

@pytest.mark.asyncio
async def test_read_tool_refuses_tab_on_non_allowlisted_host():
    # A tab parked on a non-allowlisted site is refused before any read happens.
    from browden.mcp.validator import ValidationError
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session()
    session.query_selector = gated_read(url="https://nonexistent-xyz-99.test/secret",
                                        result={"found": True})
    with patch.object(server._store, "route", return_value=session):
        with pytest.raises(ValidationError, match="read allowlist"):
            await server.query_selector("body", id="pre-h1")
    assert session.query_selector.performed == []  # never reached the read


@pytest.mark.asyncio
async def test_list_tabs_closes_non_allowlisted_tabs():
    # list_tabs hands the session the read gate; the session closes tabs on
    # non-allowlisted hosts and drops them from the listing (in one hold — pinned
    # in test_session.py), while allowlisted tabs are kept.
    import browden.mcp.server as server
    importlib.reload(server)
    keep = {"id": "pre-h1", "url": "https://www.google.com/", "title": "g",
            "selected": "True", "profile_dir": "/p"}
    drop = {"id": "pre-h2", "url": "https://secret-bank-xyz-99.test/acct", "title": "bank",
            "selected": "False", "profile_dir": "/p"}
    session = _fake_session()
    session.list_tabs = gated_list(tabs=[keep, drop])
    server._store._sessions["pre"] = session
    result = await server.list_tabs()
    assert result == [keep]                       # non-allowlisted tab dropped
    assert session.list_tabs.closed == ["pre-h2"]  # ...because the gate refused it


# -- per-profile policy (#139) ------------------------------------------------

def _profiled_session(profile_dir: str, **methods):
    """A fake session that reports which profile it drives (what scopes policy)."""
    s = _fake_session(**methods)
    s.profile_dir = profile_dir
    return s


@pytest.mark.asyncio
async def test_click_is_authorized_per_profile(monkeypatch):
    # One config, two profiles: the same click on the same page is allowed in the
    # profile whose block authorizes it and refused in the one that doesn't.
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration, ValidationError
    importlib.reload(server)

    allowlist = BrowdenRuntimeConfiguration({
        "read": {"website_overrides": {"*": [".*"]}},
        "profiles": {"/profiles/shopper": {
            "click": {"shop.test": {"paths": [".*"], "label": "(?i)add to cart"}}}},
    })
    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(allowlist))
    node = {"tag": "button", "id": None, "classes": [], "attributes": {},
            "text": "Add to cart"}

    async def click_in(profile_dir):
        session = _profiled_session(profile_dir)
        session.click = gated_write(url="https://shop.test/cart", elements=[node],
                                    result={"clicked": True})
        with patch.object(server._store, "route", return_value=session):
            return await server.click("#atc", "h1"), session

    result, session = await click_in("/profiles/shopper")
    assert result["clicked"] is True
    assert session.click.performed == [("#atc",)]

    with pytest.raises(ValidationError, match="not allowed on this page"):
        await click_in("/profiles/reader")


@pytest.mark.asyncio
async def test_reads_are_gated_by_the_tabs_own_profile(monkeypatch):
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration, ValidationError
    importlib.reload(server)

    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(BrowdenRuntimeConfiguration({
        "read": {"tranco": {"enabled": False}},
        "profiles": {"/profiles/research": {
            "read": {"website_overrides": {"unranked.test": [".*"]}}}},
    })))

    async def read_in(profile_dir):
        session = _profiled_session(profile_dir)
        session.query_selector = gated_read(url="https://unranked.test/x",
                                            result={"found": True, "element": {"tag": "body"}})
        with patch.object(server._store, "route", return_value=session):
            return await server.query_selector("body", "h1")

    assert (await read_in("/profiles/research"))["found"] is True
    with pytest.raises(ValidationError, match="not on the read allowlist"):
        await read_in("/profiles/other")


@pytest.mark.asyncio
async def test_navigate_gates_the_url_against_the_target_tabs_profile(monkeypatch):
    # The tab is routed first, precisely so the URL is judged by the policy of
    # the profile it would be loaded in.
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration, ValidationError
    importlib.reload(server)

    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(BrowdenRuntimeConfiguration({
        "read": {"tranco": {"enabled": False}},
        "profiles": {"/profiles/research": {
            "read": {"website_overrides": {"unranked.test": [".*"]}}}},
    })))
    landing = {"id": "h1", "url": "https://unranked.test/x", "title": "t"}

    session = _profiled_session("/profiles/research", navigate=landing)
    with patch.object(server._store, "route", return_value=session):
        assert (await server.navigate("https://unranked.test/x", "h1"))["url"] == landing["url"]

    other = _profiled_session("/profiles/other", navigate=landing)
    with patch.object(server._store, "route", return_value=other):
        with pytest.raises(ValidationError, match="not on allowlist"):
            await server.navigate("https://unranked.test/x", "h1")
    other.navigate.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_tabs_judges_each_profiles_tabs_by_its_own_rules(monkeypatch):
    # list_tabs closes a tab parked off the read allowlist. With per-profile
    # rules that verdict is per profile: the same URL is kept in the profile that
    # allows it and closed in the one that doesn't.
    import browden.mcp.server as server
    from browden.configs.loader import RuntimeConfigurationRefresher
    from browden.mcp.validator import BrowdenRuntimeConfiguration
    importlib.reload(server)

    monkeypatch.setattr(server, "_refresher", RuntimeConfigurationRefresher.static(BrowdenRuntimeConfiguration({
        "read": {"tranco": {"enabled": False}},
        "profiles": {"/profiles/research": {
            "read": {"website_overrides": {"unranked.test": [".*"]}}}},
    })))
    tab = {"id": "x", "url": "https://unranked.test/x", "title": "t"}
    allowed = _profiled_session("/profiles/research")
    allowed.list_tabs = gated_list(tabs=[dict(tab, id="ok")])
    refused = _profiled_session("/profiles/other")
    refused.list_tabs = gated_list(tabs=[dict(tab, id="closed")])
    with patch.object(server._store, "sessions", return_value=[allowed, refused]):
        listed = await server.list_tabs()

    assert [t["id"] for t in listed] == ["ok"]
    assert refused.list_tabs.closed == ["closed"]
    assert allowed.list_tabs.closed == []


# -- what an MCP caller is told ------------------------------------------------
#
# These go through an MCP client connected to the server in-process, because the
# subject is what MCPServer does with a tool's exception, which a direct call to
# the tool function never reaches. MCPServer answers a client along two paths
# and each test takes both: "legacy" is the ``initialize`` handshake, which is
# what a client over SSE or stdio does today; "auto" is the per-request path of
# the 2026-07-28 protocol.

_CLIENT_MODES = pytest.mark.parametrize("mode", ["legacy", "auto"])


@_CLIENT_MODES
@pytest.mark.asyncio
async def test_a_refusal_reaches_the_mcp_caller_with_its_reason(mode):
    # MCPServer passes on the text of a ToolError and withholds any other
    # exception's, so without the conversion in ``_mcp_tool`` the caller would be
    # told "Error executing tool navigate" and not which gate turned it down.
    from mcp import Client
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session(navigate={"id": "pre-h1"})
    with patch.object(server._store, "route", return_value=session):
        async with Client(server.mcp, mode=mode) as client:
            result = await client.call_tool("navigate", {"url": "nonexistent-xyz-9876.test", "id": "pre-h1"})

    assert result.is_error is True
    assert "not on allowlist: nonexistent-xyz-9876.test" in result.content[0].text
    session.navigate.assert_not_awaited()


@_CLIENT_MODES
@pytest.mark.asyncio
async def test_a_browser_failure_reaches_the_mcp_caller_with_its_message(mode):
    # Not a refusal of browden's own: the browser failed. The caller still needs
    # the message to tell a host that does not resolve from a page that timed out.
    from mcp import Client
    import browden.mcp.server as server
    importlib.reload(server)
    session = _fake_session()
    session.navigate = AsyncMock(side_effect=RuntimeError("unknown error: net::ERR_NAME_NOT_RESOLVED"))
    with patch.object(server._store, "route", return_value=session):
        async with Client(server.mcp, mode=mode) as client:
            result = await client.call_tool("navigate", {"url": "amazon.com", "id": "pre-h1"})

    assert result.is_error is True
    assert "net::ERR_NAME_NOT_RESOLVED" in result.content[0].text


@_CLIENT_MODES
@pytest.mark.asyncio
async def test_every_tool_reports_its_failures_to_the_mcp_caller(mode):
    # The conversion is per registration, so a tool registered with a bare
    # ``mcp.tool()`` would go back to withholding its messages. Every tool
    # reaches the session store first, so a store that fails makes each one fail.
    from mcp import Client
    import browden.mcp.server as server
    importlib.reload(server)

    class StoreFailure(Exception):
        """Not a type any tool catches, so it leaves the tool as an exception."""

    failure = StoreFailure("the reason")
    # Arguments that satisfy any tool's schema; each tool is sent only its own.
    arguments = {"id": "pre-h1", "url": "amazon.com", "css_selector": "a", "value": "v", "file_path": "/f",
                 "key": "Enter", "element_id": "e", "class_names": "c"}
    with patch("browden.mcp.server.SeleniumChromeBackend"), \
         patch.object(server._store, "route", side_effect=failure), \
         patch.object(server._store, "sessions", side_effect=failure), \
         patch.object(server._store, "get_or_create_session", side_effect=failure):
        async with Client(server.mcp, mode=mode) as client:
            tools = (await client.list_tools()).tools
            results = {
                tool.name: await client.call_tool(
                    tool.name, {k: v for k, v in arguments.items() if k in tool.input_schema["properties"]})
                for tool in tools
            }

    assert results
    silent = [name for name, result in results.items()
              if not (result.is_error and "the reason" in result.content[0].text)]
    assert silent == []


@_CLIENT_MODES
@pytest.mark.asyncio
async def test_the_server_reports_browdens_own_version(mode):
    import importlib.metadata
    from mcp import Client
    import browden.mcp.server as server
    importlib.reload(server)
    async with Client(server.mcp, mode=mode) as client:
        info = client.server_info

    assert info.name == "browden"
    assert info.version == importlib.metadata.version("browden")


# -- profile_dir must be absolute ---------------------------------------------

def _profile_test_imports():
    """The names these tests need, imported the way this file imports them."""
    import browden.mcp.server as server
    from browden.common.profile import canonical_profile_dir
    from browden.mcp.validator import ValidationError
    importlib.reload(server)
    return server, canonical_profile_dir, ValidationError


@pytest.mark.parametrize("relative", ["google-session", "./p", "../p", "a/b"])
def test_resolve_profile_dir_refuses_a_relative_path(relative):
    # canonical_profile_dir anchors a relative path to the server's working
    # directory, so the same profile_dir names a different profile depending on
    # how the server was launched — and the shipped systemd unit sets
    # WorkingDirectory to the repo checkout, so a bare name writes a whole Chrome
    # profile into it. The config already refuses a relative `profiles:` key for
    # this reason; the tool surface must too.
    server, _, ValidationError = _profile_test_imports()
    with pytest.raises(ValidationError, match="must be an absolute path"):
        server._resolve_profile_dir(relative)


def test_resolve_profile_dir_accepts_an_absolute_path(tmp_path):
    # The documented "let the agent pass a fresh profile_dir" path is unchanged
    # as long as the path is absolute.
    server, canonical_profile_dir, _ = _profile_test_imports()
    fresh = str(tmp_path / "fresh")
    assert server._resolve_profile_dir(fresh) == canonical_profile_dir(fresh)


def test_resolve_profile_dir_defaults_when_nothing_is_named():
    server, _, _ = _profile_test_imports()
    assert server._resolve_profile_dir(None) == server._default_profile_dir()
