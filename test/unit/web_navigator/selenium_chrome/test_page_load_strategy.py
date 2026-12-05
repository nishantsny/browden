"""``infra.page_load_strategy``: the capability each chromedriver session asks for (issue #180).

pageLoadStrategy is a capability of the *chromedriver session*, not a runtime
setting and not a Chrome command-line flag, so the only moment it can be chosen
is when the session is created. That makes this feature entirely about session
creation: which value the next one carries, that a changed config reaches it, and
that an already-open session is deliberately left alone rather than relaunched to
converge.

Chrome and chromedriver are faked at their process boundaries (Popen, the
DevTools probe, ``webdriver.Chrome``) exactly as test_software_webgl.py does; the
fake driver additionally keeps the ``ChromeOptions`` it was handed, because the
capability browden asked for is the whole observable here.

What these do not pin is whether ``eager`` actually returns sooner — that is
chromedriver's behaviour against a real page, measured in issue #180 and found to
be worth ~0.13s net, which is why the default stays ``normal``.
"""
import json
from unittest.mock import MagicMock

import pytest

from browden.web_navigator.selenium_chrome import backend as backend_mod
from browden.web_navigator.selenium_chrome.backend import SeleniumChromeBackend

PORT = 41100


def _devtools_response(port):
    resp = MagicMock(status=200)
    resp.read.return_value = json.dumps(
        {"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/browser/x"}).encode()
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda *a: False
    return resp


class _Driver(MagicMock):
    """A driver whose session can be killed, so a relaunch can be provoked."""
    dead = False

    @property
    def window_handles(self):
        if self.dead:
            raise Exception("no such session: browser gone")
        return ["h1"]


@pytest.fixture
def sessions(monkeypatch):
    """Every chromedriver session created, with the options it was given.

    Chrome's process boundary is faked alongside it: without this the backend
    would spawn a real browser before ever reaching ``webdriver.Chrome``.
    """
    created = []

    monkeypatch.setenv("BROWDEN_CHROME_BINARY", "/usr/bin/google-chrome")
    monkeypatch.delenv("BROWDEN_HEADLESS", raising=False)
    monkeypatch.setattr(backend_mod, "_free_port", lambda: PORT)
    monkeypatch.setattr(backend_mod.subprocess, "Popen",
                        lambda *a, **k: MagicMock(**{"poll.return_value": None}))
    monkeypatch.setattr(backend_mod.urllib.request, "urlopen",
                        lambda *a, **k: _devtools_response(PORT))

    def make_driver(options=None, **kwargs):
        drv = _Driver()
        drv.current_window_handle = "h1"
        drv.title = "t"
        drv.current_url = "about:blank"
        created.append((drv, options))
        return drv

    monkeypatch.setattr(backend_mod.webdriver, "Chrome", make_driver)
    return created


def _strategy_of(sessions, index=-1):
    """The pageLoadStrategy capability the index'th session was created with."""
    _, options = sessions[index]
    return options.page_load_strategy


def test_a_backend_given_no_strategy_asks_for_normal(tmp_path, sessions):
    """The backend's own fallback, used wherever no config is wired in (the e2e harness).

    Note this one also passes *before* the change, and cannot do otherwise:
    selenium's own ``ChromeOptions`` already reports ``normal`` when nobody has
    set the capability, so there is no observable difference between "browden
    asked for normal" and "browden asked for nothing". It documents the fallback
    rather than evidencing the fix — the regression cases below are the ones that
    fail on the old sources.
    """
    backend = SeleniumChromeBackend(tmp_path / "profile")
    try:
        backend._drv()
        assert len(sessions) == 1
        assert _strategy_of(sessions) == "normal"
    finally:
        backend.shutdown()


def test_the_strategy_is_read_at_session_creation_not_at_construction(tmp_path, sessions):
    """The getter is consulted when a session is made, so a later edit is not missed.

    Captured-at-construction would be the easy mistake: the server builds a
    backend per tool call but the session outlives it, so a value read in
    ``__init__`` would pin whatever the config said when the *backend object* was
    made. This asserts the read happens at the launch instead.
    """
    reads = []

    def strategy():
        reads.append(len(sessions))
        return "eager"

    backend = SeleniumChromeBackend(tmp_path / "profile", page_load_strategy=strategy)
    try:
        assert reads == [], "constructing a backend must not read the config"
        backend._drv()
        assert reads == [0], "read once, as the session is created"
        assert _strategy_of(sessions) == "eager"
    finally:
        backend.shutdown()


@pytest.mark.parametrize("configured", ["normal", "eager", "none"])
def test_the_configured_strategy_is_what_the_session_asks_for(tmp_path, sessions, configured):
    backend = SeleniumChromeBackend(tmp_path / "profile",
                                    page_load_strategy=lambda: configured)
    try:
        backend._drv()
        assert _strategy_of(sessions) == configured
    finally:
        backend.shutdown()


def test_a_changed_config_reaches_the_next_session(tmp_path, sessions):
    """A getter, not a value: a hot reload lands on the next browser session.

    This is the whole reason the strategy is not captured at construction — the
    server hands in a lambda reading the live config.
    """
    current = {"value": "normal"}
    backend = SeleniumChromeBackend(tmp_path / "profile",
                                    page_load_strategy=lambda: current["value"])
    try:
        backend._drv()
        assert _strategy_of(sessions) == "normal"

        # The operator edits the allowlist; the refresher swaps the config in.
        current["value"] = "eager"
        # Nothing has changed yet for the browser that is already up...
        backend._drv()
        assert len(sessions) == 1, "a live session must not be recreated"

        # ...but the next session carries it. Kill this one the way a vanished
        # browser does, so _drv heals by launching a fresh one.
        sessions[-1][0].dead = True
        backend._drv()
        assert len(sessions) == 2
        assert _strategy_of(sessions) == "eager"
    finally:
        backend.shutdown()


def test_an_open_session_is_never_relaunched_to_change_the_strategy(tmp_path, sessions):
    """Deliberate: converging would close the caller's tabs to move a latency knob.

    ``software_webgl`` does relaunch, because it changes what Chrome can render
    and there is no other way to apply it. This one is a per-session capability
    with a far smaller payoff, so a live session keeps what it was created with
    and the new value waits for the next launch.
    """
    current = {"value": "normal"}
    backend = SeleniumChromeBackend(tmp_path / "profile",
                                   page_load_strategy=lambda: current["value"])
    try:
        backend._drv()
        current["value"] = "none"
        for _ in range(3):
            backend._drv()
        assert len(sessions) == 1
        assert _strategy_of(sessions) == "normal"
    finally:
        backend.shutdown()
