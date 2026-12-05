import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from ...common import secret_portal
from ...common.key_chord import KeyRefused, parse_key, webdriver_special_chars
from ...common.logger import logger
from . import cdp
from ...common.origin import url_origin
from ...common.tab import TabInfo
from ...dependencies.selenium import (
    ActionChains,
    By,
    ChromeOptions,
    InvalidElementStateException,
    JavascriptException,
    Keys,
    NoSuchElementException,
    NoSuchWindowException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverWait,
    webdriver,
)
from ..interface import (
    FrameFocusError,
    InvalidSelectorError,
    PageLoadTimeoutError,
    PageSnapshot,
    TabNotFoundError,
    TargetSnapshot,
    WebNavigatorBackend,
)
from ..utils.network_utils import get_free_port

# The URL the gates judge the focused document by. Normally that's its own
# ``document.URL``. A frame whose document was written by its parent rather than
# loaded (``about:srcdoc``, or an ``about:blank`` frame filled in by script) has
# no URL of its own; it inherits the origin of the document that wrote it, so it
# is judged by that document's URL, walking up while the parent is also such a
# frame. The walk reads ``parent.document``, which the browser allows only when
# the two are same-origin; if it throws (a sandboxed frame with an opaque origin,
# or a blank frame another origin wrote), the frame keeps its own ``about:`` URL,
# which the gates refuse. A top-level ``about:blank`` tab has no parent and is
# reported as itself.
_EFFECTIVE_URL_FN = """
function effectiveUrl() {
  const inherited = (u) => /^about:(blank|srcdoc)([?#]|$)/.test(u);
  let w = window;
  let url = document.URL;
  while (inherited(url) && w !== w.parent) {
    try {
      w = w.parent;
      url = w.document.URL;
    } catch (e) {
      return document.URL;
    }
  }
  return url;
}
"""
_EFFECTIVE_DOCUMENT_URL_JS = _EFFECTIVE_URL_FN + "return effectiveUrl();"

# W3C `key` value -> the Selenium `Keys` constant that dispatches it. Covers
# exactly the named base keys common.key_chord admits (control keys + the editing
# keys) and the modifiers; a key that reaches here outside it is a caller/gate
# mismatch and raises.
_SELENIUM_KEYS = {
    "Enter": Keys.ENTER,
    "Space": Keys.SPACE,
    "Tab": Keys.TAB,
    "Escape": Keys.ESCAPE,
    "ArrowUp": Keys.ARROW_UP,
    "ArrowDown": Keys.ARROW_DOWN,
    "ArrowLeft": Keys.ARROW_LEFT,
    "ArrowRight": Keys.ARROW_RIGHT,
    "Home": Keys.HOME,
    "End": Keys.END,
    "PageUp": Keys.PAGE_UP,
    "PageDown": Keys.PAGE_DOWN,
    "Backspace": Keys.BACKSPACE,
    "Delete": Keys.DELETE,
    "Insert": Keys.INSERT,
    "Help": Keys.HELP,
    "Pause": Keys.PAUSE,
    "Clear": Keys.CLEAR,
    **{f"F{n}": getattr(Keys, f"F{n}") for n in range(1, 13)},
}
_SELENIUM_MODIFIERS = {
    "Control": Keys.CONTROL,
    "Alt": Keys.ALT,
    "Shift": Keys.SHIFT,
    "Meta": Keys.META,
}


def _selenium_key_sequence(key: str) -> "list[str]":
    """The ``send_keys`` arguments that press ``key`` (a control key or a chord).

    Parsed by the same :func:`parse_key` the press-key gate judged it with, so a
    key the gate would refuse never maps to input here either. WebDriver's
    element-send-keys holds a modifier down from where it appears until the end
    of the call, so ``[SHIFT, ARROW_RIGHT]`` is one Shift+ArrowRight press and
    every modifier is released afterwards.
    """
    try:
        chord = parse_key(key)
    except KeyRefused as e:
        raise ValueError(f"unsupported key {key!r}: {e}") from None
    base = chord.base if chord.is_character else _SELENIUM_KEYS.get(chord.base)
    if base is None:
        raise ValueError(f"unsupported key {key!r}")
    return [*(_SELENIUM_MODIFIERS[m] for m in chord.modifiers), base]


def _without_fragment(url: str) -> str:
    """``url`` without its ``#fragment`` — a fragment change doesn't load a new page."""
    return url.split("#", 1)[0]


def _switch(drv, handle: str) -> None:
    """Focus a tab by id, translating Selenium's missing-window error.

    Selenium's NoSuchWindowException stringifies to a multi-line driver stack
    trace; TabNotFoundError carries a clean, actionable message instead.
    """
    try:
        drv.switch_to.window(handle)
    except NoSuchWindowException:
        raise TabNotFoundError(f"tab {handle!r} is not open") from None


# What the window Chrome comes up with reports while nothing has navigated it:
# about:blank, or the new-tab page under either of its two spellings (which is
# what a launch with no URL on the command line actually shows). Only such a
# window is adopted by ``new_blank_tab`` — anything else means somebody is using
# it, and taking it over would throw their page away. Matched EXACTLY, like the
# read gate's own list of blank URLs: a "chrome://" prefix would wave through
# chrome://settings and friends.
_UNUSED_WINDOW_URLS = frozenset({
    "about:blank",
    "chrome://newtab/",
    "chrome://new-tab-page/",
})


def _headless_enabled() -> bool:
    """Whether to launch Chrome headless, controlled by ``BROWDEN_HEADLESS``.

    A real human-facing session wants a visible window, so this defaults to off.
    Set ``BROWDEN_HEADLESS=1`` (or true/yes/on) for environments without a
    display — e2e tests and CI runners.
    """
    return os.environ.get("BROWDEN_HEADLESS", "").strip().lower() in ("1", "true", "yes", "on")


def _no_sandbox_enabled() -> bool:
    """Whether to disable Chrome's setuid/namespace sandbox — opt-in only.

    ``--no-sandbox`` removes a layer of renderer isolation, exactly the layer
    that matters most on the hosts browden is likely to drive at hostile web
    content (CI runners, containers, servers). So we default to keeping the
    sandbox ON and only drop it when the operator explicitly sets
    ``BROWDEN_NO_SANDBOX=1`` (or true/yes/on) — the escape hatch for environments
    where the sandbox cannot start, e.g. an unprivileged container or a runner
    with user namespaces disabled, where Chrome would otherwise refuse to launch.
    """
    return os.environ.get("BROWDEN_NO_SANDBOX", "").strip().lower() in ("1", "true", "yes", "on")


# Chrome's password-store code path asks D-Bus to activate the freedesktop
# secret portal, and where that activation never completes Chrome waits out
# D-Bus's 25s default reply timeout -- on the FIRST navigation of every browser
# launch. ``browden.common.secret_portal`` holds the bounded probe and the
# reasoning; ``_password_store_args`` below is the policy that acts on it.
# Host state, not per-launch state: probed once per process.
_PASSWORD_STORE_CACHE: list[str] | None = None

SINGLETON_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket")
TITLE_WAIT_SECONDS = 3
# How long a navigation or reload may take before it is abandoned, when the
# caller gives no bound. Spelled here rather than imported from the config layer
# because web_navigator does not depend on it (the same reason _software_webgl is
# a plain default); the config default lives in
# runtime_configuration.DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS and the two are pinned
# equal by a test.
#
# A bound at all is the point. Chromedriver's own default is the W3C one, 300s,
# and browden holds the session's driver lock for the whole navigation — so one
# page with a subresource that never arrives made every other request on that
# profile fail with "browser session busy" for five minutes, and the MCP client
# gave up long before chromedriver said anything. See docs/design/page-load-timeout.md.
DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS = 30

# What was still outstanding when the bound expired, read AFTER the fact — which
# is the whole difficulty. Chromedriver answers an expired bound by aborting the
# load, and the abort *completes* the document: document.readyState becomes
# "complete", the hung <img> reports complete=true, and nothing is "in flight"
# any more. Reading the obvious things therefore says the page is fine.
#
# Two fields survive the abort and are what this asks for instead (measured, see
# docs/design/page-load-timeout.md):
#   * the navigation entry's loadEventEnd / domContentLoadedEventEnd stay 0 when
#     those events never fired, so they, not readyState, say what happened;
#   * an aborted request keeps a resource entry with responseStart == 0 — the
#     response headers never arrived — while responseEnd is set to the abort.
#     A request that genuinely completed always has responseStart > 0.
# Capped and deduplicated: this goes in an error message.
_INCOMPLETE_LOAD_JS = """
    let pending = [], loadEnd = 0, domEnd = 0;
    try {
        const nav = performance.getEntriesByType('navigation')[0];
        if (nav) { loadEnd = nav.loadEventEnd || 0; domEnd = nav.domContentLoadedEventEnd || 0; }
    } catch (e) { /* Navigation Timing unavailable */ }
    try {
        const seen = new Set();
        for (const r of performance.getEntriesByType('resource')) {
            // No response headers ever arrived: still waiting, or aborted waiting.
            if (!r.responseStart && !seen.has(r.name)) { seen.add(r.name); pending.push(r.name); }
        }
    } catch (e) { /* Resource Timing unavailable */ }
    return [document.readyState || '', pending.slice(0, 5), loadEnd, domEnd];
"""

# How often to re-check for the title inside that wait (see _wait_for_title).
TITLE_POLL_SECONDS = 0.05
# Cold Chrome starts can take several seconds; under concurrent launches (many
# profiles at once) plus a loaded host, give the DevTools endpoint generous
# margin before declaring the launch failed.
DEVTOOLS_WAIT_SECONDS = 60
CHROME_BINARY_NAMES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
)


def _wellknown_chrome_paths(platform: str = sys.platform, os_name: str = os.name) -> list[str]:
    """OS-specific install locations to try when Chrome isn't on PATH.

    On macOS and Windows, Chrome installs to a fixed application directory that
    is *not* on ``PATH`` and whose executable isn't named ``google-chrome`` — so
    ``shutil.which`` never finds it. Check those canonical spots before giving
    up. Linux keeps to PATH (packaged installs land there), so this is empty.

    ``platform``/``os_name`` are injectable so the per-OS branches are testable
    from any host without perturbing ``os.name`` (which flips pathlib's flavour).
    """
    home = Path.home()
    if platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(home / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    if os_name == "nt":
        bases = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")),
        ]
        return [str(Path(b) / "Google" / "Chrome" / "Application" / "chrome.exe")
                for b in bases if b]
    return []


def _find_chrome_binary() -> str:
    """Locate the Chrome/Chromium executable to launch directly.

    Honours ``BROWDEN_CHROME_BINARY`` (or the common ``CHROME_BIN``) first, then
    the usual binary names on PATH, then each platform's canonical install
    location (macOS ``/Applications``, Windows ``Program Files``) — so a stock
    Chrome install works without setting anything.
    """
    explicit = os.environ.get("BROWDEN_CHROME_BINARY") or os.environ.get("CHROME_BIN")
    if explicit:
        return explicit
    for name in CHROME_BINARY_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for path in _wellknown_chrome_paths():
        if Path(path).exists():
            return path
    raise RuntimeError(
        "Could not find a Chrome/Chromium binary on PATH or in the usual install "
        "locations; set BROWDEN_CHROME_BINARY to its full path."
    )


def _free_port() -> int:
    """Reserve an ephemeral localhost port for Chrome's DevTools endpoint."""
    return get_free_port()


def _password_store_args() -> list[str]:
    """Decide whether to name Chrome's password store explicitly (cached).

    The probe costs a round trip, and on a host with a broken portal it costs
    ``PORTAL_PROBE_TIMEOUT_SECONDS`` — so it is answered once per process rather
    than once per browser launch, and the warning below is logged once.

    Setting ``--password-store=basic`` makes the first navigation of a launch
    fast on a host with a broken portal, but it is **not** a free win: the store
    holds the key that encrypts the profile's cookies, so switching it makes
    every cookie already in the profile undecryptable, and Chrome drops those
    rows for good. Measured on a throwaway profile: a cookie written under the
    keyring key was gone after one launch with ``basic`` and did not come back
    when the flag was removed again. On a logged-in profile that is a permanent
    logout from every site. So the flag is only applied where there is nothing
    to lose, and the remaining case is reported rather than decided here.

    ``BROWDEN_PASSWORD_STORE`` overrides all of it (``basic``, ``gnome-libsecret``,
    ``kwallet5``, …, or ``detect`` to force Chrome's own default) for an operator
    who has weighed that trade for their deployment.
    """
    override = os.environ.get("BROWDEN_PASSWORD_STORE", "").strip()
    if override:
        if override.lower() == "detect":
            return []
        return [f"--password-store={override}"]

    global _PASSWORD_STORE_CACHE
    if _PASSWORD_STORE_CACHE is None:
        _PASSWORD_STORE_CACHE = _probe_password_store()
    return list(_PASSWORD_STORE_CACHE)


def _probe_password_store() -> list[str]:
    """The uncached host probe behind ``_password_store_args``."""
    if secret_portal.session_bus_address() is None:
        # No session bus: no portal and no keyring are reachable, so Chrome ends
        # up on the basic store regardless. Naming it changes nothing except
        # that Chrome stops looking — the ordinary case in a container or on CI.
        return ["--password-store=basic"]

    if secret_portal.portal_is_reachable() is not False:
        return []            # portal is up, started in time, or we cannot tell

    if secret_portal.bus_name_has_owner(secret_portal.SECRETS_BUS_NAME) is True:
        # The portal is broken but the keyring works, so Chrome will stall and
        # then successfully use the keyring. Switching to the basic store would
        # cure the stall and destroy the profile's existing cookies with it —
        # not a trade to make silently.
        logger.warning(
            f"The D-Bus secret portal ({secret_portal.PORTAL_BUS_NAME}) cannot be activated, "
            f"so Chrome will stall ~25s on the first navigation of every browser launch "
            f"(issue #182). A secret service IS available, so browden is leaving the password "
            f"store alone: forcing it would make the profile's existing cookies undecryptable "
            f"and log the profile out of every site. {secret_portal.REMEDY} Or set "
            f"BROWDEN_PASSWORD_STORE=basic to accept that trade.")
        return []

    # Neither portal nor keyring: Chrome would stall and then fall back to the
    # basic store anyway, so name it and skip the stall. Nothing is lost.
    logger.info(
        f"No secret service and no activatable {secret_portal.PORTAL_BUS_NAME} on the session "
        f"bus; using --password-store=basic to skip Chrome's ~25s portal activation timeout.")
    return ["--password-store=basic"]


def _chrome_args(profile_dir: Path, port: int, software_webgl: bool = False) -> list[str]:
    """Build the command line for a human-looking Chrome.

    Deliberately omits every automation switch chromedriver would otherwise
    inject when *it* launches Chrome (``--enable-automation``, the
    ``AutomationControlled`` blink feature, ``--test-type``, …). Because we
    start Chrome ourselves and Selenium only attaches over the DevTools port,
    ``navigator.webdriver`` stays false and there is no "controlled by
    automated test software" infobar — the window passes for an ordinary,
    human-driven browser. Only benign flags a real launcher commonly sets are
    included here.
    """
    args = [
        _find_chrome_binary(),
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={port}",
        # Chrome >= 111 rejects DevTools websocket connections from a foreign
        # origin. Scope allowed origins to the exact loopback origin Selenium
        # connects from (debuggerAddress is 127.0.0.1:<port>) rather than "*":
        # a wildcard lets any web page that reaches this ephemeral loopback
        # port — e.g. a malicious page scanning loopback ports, whose Origin
        # header the browser sets and the page cannot forge — open a DevTools
        # websocket and take full CDP control (read every cookie, run JS in any
        # origin), bypassing every browden gate. Pinning the origin keeps
        # Selenium working while shutting that out. (A hostile *native* local
        # process can spoof any Origin header, so this flag is no defence
        # there — local processes are trusted by design, see SECURITY.md.)
        f"--remote-allow-origins=http://127.0.0.1:{port}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if software_webgl:
        # Opt-in process-wide (infra.software_webgl in the allowlist), off by default.
        #
        # On a GPU-less host — VMs and containers, this Hyper-V box among them:
        # hyperv_drm exposes no DRM render node, so ANGLE/EGL cannot initialise
        # hardware GL — Chrome >= 121 no longer falls back to its bundled
        # SwiftShader for WebGL, and getContext('webgl') returns null. A browser
        # advertising *zero* WebGL support is a decisive bot signal for Akamai &
        # friends, which then 403 the site's order-data XHRs (see issue #29);
        # this flag restores a real context (ANGLE/SwiftShader renderer) and
        # clears that signal. Measured headful on the deployment host: with the
        # flag, WebGL 1 and 2 both initialise and rasterise correctly; without
        # it, both getContext calls return null.
        #
        # Off by default because it hands page scripts a software shader JIT —
        # Chrome's own reason for gating it — so it is worth paying only where a
        # site actually demands WebGL. Inert on a host with a real GPU: Chrome
        # keeps using hardware GL and only reaches for SwiftShader as a fallback.
        args.append("--enable-unsafe-swiftshader")
    # Empty unless the host's secret portal is unreachable *and* nothing would be
    # lost by naming the store — see _password_store_args and issue #182.
    args += _password_store_args()
    if _headless_enabled():
        # New headless mode + the flags a headless container commonly needs.
        logger.info("Launching Chrome headless")
        args += [
            "--headless=new",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--window-size=1280,1024",
        ]
    if _no_sandbox_enabled():
        # Opt-in only (BROWDEN_NO_SANDBOX): dropping the sandbox weakens renderer
        # isolation, so we never do it implicitly — not even headless. Set it on
        # hosts where the sandbox can't start (unprivileged containers, runners
        # with user namespaces disabled).
        logger.warning("Launching Chrome with --no-sandbox (renderer sandbox disabled)")
        args.append("--no-sandbox")
    return args


def _wait_for_devtools(port: int, proc: subprocess.Popen, timeout: float = DEVTOOLS_WAIT_SECONDS) -> None:
    """Block until Chrome's DevTools HTTP endpoint answers, or fail loudly.

    Bails early (rather than waiting out the timeout) if the Chrome process
    exits before the port comes up.
    """
    url = f"http://127.0.0.1:{port}/json/version"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                f"Chrome exited (code {proc.returncode}) before its DevTools "
                f"endpoint came up on port {port}."
            )
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.1)
    raise RuntimeError(f"Chrome DevTools endpoint not ready on port {port} after {timeout}s.")


def _installed_chrome_version() -> str | None:
    """The version the next launch would run, from the binary's ``--version``.

    None when it cannot be told: no binary found, the call fails or times out, or
    the output carries no version number. Windows Chrome prints nothing for
    ``--version`` (it opens a browser window instead), so on Windows this is
    always None and an update is never detected there.
    """
    if sys.platform == "win32":
        return None
    try:
        out = subprocess.run([_find_chrome_binary(), "--version"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    # "Google Chrome 158.0.8127.36", "Chromium 158.0.8127.36 snap", ...
    match = re.search(r"\d+(?:\.\d+)+", out)
    return match.group(0) if match else None


def _terminate(proc: subprocess.Popen | None) -> None:
    """Stop a Chrome subprocess, escalating to kill if it lingers."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    except Exception as e:
        logger.warning(f"Failed to terminate Chrome process: {e}")


def _launch_chrome(profile_dir: Path,
                   software_webgl: bool = False) -> tuple[subprocess.Popen, int]:
    """Launch Chrome directly (no chromedriver) with remote debugging on.

    Returns the running process and the DevTools port to attach Selenium to.
    ``software_webgl`` is a launch-time choice (see ``_chrome_args``): changing
    it means starting a new browser, which is what ``set_software_webgl`` does.
    """
    _clear_stale_singletons(profile_dir)
    port = _free_port()
    args = _chrome_args(profile_dir, port, software_webgl)
    logger.info(f"Launching Chrome directly: {' '.join(args)}")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_for_devtools(port, proc)
    except Exception:
        _terminate(proc)
        raise
    return proc, port


def _wait_for_title(drv, timeout: float = TITLE_WAIT_SECONDS) -> None:
    """Wait briefly for the page title to populate after navigation.

    drv.get() returns when the load event fires, but many tabs set their
    final title via JavaScript after that. Best-effort: don't raise if the
    title never appears.
    """
    try:
        # Selenium polls every 500ms by default, so a title that appears 10ms
        # after the navigation returns still costs a full tick -- ~0.25s of every
        # navigate, measured with py-spy. The condition is one cheap W3C round
        # trip, so poll it at 50ms and pay the real wait instead of the
        # rounding. See issue #181.
        WebDriverWait(drv, timeout, poll_frequency=TITLE_POLL_SECONDS).until(
            lambda d: bool(d.title))
    except Exception:
        pass


def _clear_stale_singletons(profile_dir: Path) -> None:
    """Remove Singleton* files left over from an unclean shutdown.

    Chrome creates these symlinks when it starts and removes them on clean
    exit. After a power-off, kill -9, or container restart they point at
    dead PIDs and block the next launch.
    """
    for name in SINGLETON_FILES:
        path = profile_dir / name
        try:
            if path.exists():
                logger.info(f"Clearing stale singleton: {path}")
                path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"Failed to clear stale singleton {path}: {e}")


class SeleniumChromeBackend(WebNavigatorBackend):
    """Selenium WebDriver implementation of the navigator backend.

    Each instance owns exactly one Chrome session bound to one profile
    directory (``--user-data-dir``). ``profile_dir`` is required — the caller
    picks the path (the MCP server resolves the shared default and hands it in;
    the backend never falls back to a default of its own); distinct profiles
    don't share the per-dir ``SingletonLock``, so two backends on two profiles
    run concurrently without clobbering each other's window focus.

    Tab handles are raw Selenium window handles: the backend has no notion of the
    server's composite ``<profile>-<handle>`` id (see ``WebNavigatorBackend``).
    """

    def __init__(self, profile_dir, page_load_timeout=None):
        # profile_dir is required and immutable: it binds this backend to one
        # Chrome --user-data-dir (the caller resolves the shared default path;
        # the backend never falls back to a module default). Exposed read-only
        # via get_profile_dir().
        if not profile_dir:
            raise ValueError("profile_dir is required")
        # A getter, not a value, so an infra.page_load_timeout_seconds edit
        # reaches a session that is already running — unlike a launch-time
        # setting, this one is a W3C timeout the driver accepts at any point.
        self._page_load_timeout = (
            page_load_timeout if page_load_timeout is not None
            else (lambda: DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS))
        # The bound currently in force on the attached driver, so _drv only pays
        # the round trip when it has actually changed (or a new driver needs it).
        # Cleared by _teardown with the driver it describes.
        self._timeout_in_force: "float | None" = None
        self._driver = None
        self._chrome_proc = None
        self._profile_dir = Path(profile_dir).expanduser()
        # The DevTools port of the Chrome we launched. Kept because the
        # browser-level CDP socket (incognito tabs, see cdp.py) needs it, and
        # only the launch knows it. Cleared by _teardown with the process.
        self._devtools_port: int | None = None
        # Whether this profile's Chrome runs with software WebGL enabled (see
        # _chrome_args). A launch-time choice, so this is both the mode the
        # running browser was started with and the mode the next launch will
        # use; set_software_webgl changes it. Survives _teardown deliberately:
        # a session already switched to software WebGL keeps it when a dead
        # browser is healed by relaunch.
        #
        # Starts off, whatever infra.software_webgl says: this is the record of
        # what the browser was launched with, and nothing has been launched yet.
        # The session layer asserts the configured mode before the first launch
        # (new_blank_tab) and on every reaper tick, so a config of true reaches
        # the first Chrome as the mode it is started in, with nothing to relaunch.
        self._software_webgl = False
        # The session's one incognito browser context, created on first use and
        # disposed when its last tab closes — which is where Chrome itself ends
        # an incognito session. One context, not one per tab, so that two
        # incognito tabs share a cookie jar exactly as two incognito windows do.
        self._incognito_context: str | None = None
        # Handles living in that context, so list_tabs can report which tabs are
        # incognito and close_tab can tell when the last one has gone.
        self._incognito_handles: set[str] = set()
        # Per-tab iframe focus. handle -> ordered list of iframe CSS selectors
        # (the path from the top document to the currently-focused frame). Empty /
        # absent means the tab is focused on its top document. switch_to.window
        # (select_tab) resets Chrome's frame context to top on every focus, so this
        # path is REPLAYED after each focus (_replay_frames) to keep a tab "inside"
        # its frame across the window-focus that nearly every op performs.
        # Per tab: the frames it is focused into, outermost first, as
        # ``(selector, origin admitted on entry)``, and the top page's URL at entry.
        # A replay re-enters them only while both still hold (see _replay_frames).
        self._frame_paths: dict[str, list[tuple[str, tuple]]] = {}
        self._frame_tops: dict[str, str] = {}
        # Tabs whose recorded frame no longer resolves: reset to their top document,
        # and the next gated op on them reports it (FrameFocusError) instead of
        # silently answering from the top page. See _replay_frames.
        self._frame_lost: set[str] = set()
        self._focused: str | None = None  # the handle select_tab last focused
        # The window the running Chrome came up with, while no tab has been
        # handed out for it yet. A launch always opens one, and the first blank
        # tab asked for adopts it (see new_blank_tab) rather than opening a
        # second one beside it. None once adopted, once it is gone, or with no
        # browser running. See has_unclaimed_window.
        self._unclaimed_window: str | None = None

    def get_profile_dir(self) -> Path:
        return self._profile_dir

    def software_webgl_enabled(self) -> bool:
        """Whether this profile's Chrome is running (or will start) with software WebGL."""
        return self._software_webgl

    def set_software_webgl(self, enabled: bool) -> bool:
        """Choose the software-WebGL mode for this profile. Returns True if it relaunched.

        The flag can only be given to Chrome on its command line, so switching
        mode means a new browser: a running one is stopped here and the next
        ``_drv()`` starts it in the requested mode. Every tab of this session
        dies with it — the caller owns telling anyone who holds those ids.

        Asking for the mode the browser already has does nothing at all, which
        is what makes it safe for the session layer to assert the configured
        mode on every tab it opens and on every reaper tick: only a real change
        of the operator's setting costs a relaunch. With no browser running there
        is nothing to relaunch either — the mode is simply remembered for the
        next launch.
        """
        if enabled == self._software_webgl:
            return False
        self._software_webgl = enabled
        logger.info(f"Switching to software_webgl={enabled} "
                    f"(profile={self._profile_dir}); the running Chrome, if any, is relaunched")
        if not self.is_running():
            return False
        self._teardown()
        return True

    def restart_if_updated(self) -> bool:
        """Stop the running Chrome if the installed one is a different version. True if it did.

        The running version is what Chrome reported when Selenium attached
        (``browserVersion``), so nothing is recorded at launch. The installed one
        is what ``--version`` of the binary the next launch would use prints.
        Any difference counts, a downgrade too: the old process is running
        against files that are no longer its own. Only stops the browser; the
        next ``_drv()`` starts the new one.
        """
        if not self.is_running():
            return False
        running = self._driver.capabilities.get("browserVersion")
        installed = _installed_chrome_version()
        if not running or not installed or running == installed:
            return False
        logger.info(f"Chrome was updated from {running} to {installed} "
                    f"(profile={self._profile_dir}); stopping the running browser")
        self._teardown()
        return True

    def shutdown(self) -> None:
        """Public teardown for orderly shutdown (see ``WebNavigatorBackend.shutdown``).

        Delegates to the same ``_teardown`` used internally to heal a dead
        session, so a stopped backend leaves no orphaned Chrome or stale
        SingletonLock behind.
        """
        self._teardown()

    def _teardown(self) -> None:
        """Drop the WebDriver session and stop the Chrome we launched.

        Selenium only *attached* to Chrome over the DevTools port, so
        ``driver.quit()`` detaches without closing the browser — we own the
        process and must terminate it ourselves, or it (and its SingletonLock)
        outlives the dead session and blocks the next launch.
        """
        if self._driver is not None:
            try:
                self._driver.quit()
            except Exception:
                pass
            self._driver = None
        _terminate(self._chrome_proc)
        self._chrome_proc = None
        # The bound described that driver's session, not this backend's wish, so
        # the next driver is told again rather than assumed to have inherited it.
        self._timeout_in_force = None
        # The incognito context lived inside that Chrome, so it is gone too —
        # and its id must not be reused against the next launch's port.
        self._devtools_port = None
        self._incognito_context = None
        self._incognito_handles.clear()
        # That browser's windows are gone with it, the one it started with among
        # them; the next launch records its own (see _drv).
        self._unclaimed_window = None

    def _session_alive(self, check_current: bool) -> bool:
        """Whether the attached driver is live; tears it down (no relaunch) on failure.

        The single liveness probe both ``is_running`` and ``_drv`` share. Always
        checks ``window_handles`` (the session is up); with ``check_current`` also
        checks ``current_window_handle`` (the focused-window context later commands
        need — a "no such window" here is what would otherwise blow up mid-op).
        A failing probe tears the dead session down and returns False, so callers
        decide what next without a browser being spawned here: ``is_running``
        reports it, ``_drv`` relaunches.
        """
        if self._driver is None:
            return False
        try:
            _ = self._driver.window_handles
            if check_current:
                _ = self._driver.current_window_handle
            return True
        except Exception:
            self._teardown()
            return False

    def is_running(self) -> bool:
        """True if a live Chrome is currently attached. Probes without launching.

        The observing counterpart to ``_drv()``'s heal-by-relaunch: callers that
        only want to look (list_tabs across profiles) must not spawn a browser
        as a side effect. Only the session-level probe — a valid *current window*
        is ``_drv``'s concern (it can heal one), not this look-only check.
        """
        return self._session_alive(False)

    def _drv(self):
        # Health-check the attached driver (session AND current-window context);
        # a failed probe has already torn it down, so (re)launch a fresh one.
        if not self._session_alive(True):
            profile = self._profile_dir
            logger.info(f"Starting new Chrome session "
                        f"(profile={profile}, software_webgl={self._software_webgl})")
            self._chrome_proc, port = _launch_chrome(profile, self._software_webgl)
            self._devtools_port = port
            # Attach to the Chrome we just launched instead of letting
            # chromedriver spawn its own (automation-flagged) instance.
            opts = ChromeOptions()
            opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
            try:
                self._driver = webdriver.Chrome(options=opts)
                # Chrome always comes up with one window and nobody is holding
                # an id for it, so the next blank tab is adopted into it. Read
                # here, at the one place a launch happens, because this is the
                # only moment it is unambiguous which window that is.
                self._unclaimed_window = self._driver.current_window_handle
            except Exception:
                self._teardown()
                raise
        self._enforce_page_load_timeout()
        return self._driver

    def _enforce_page_load_timeout(self) -> None:
        """Put the configured navigation bound in force, if it is not already.

        Asserted on every driver hand-out rather than once at launch, so a
        hot-reloaded ``infra.page_load_timeout_seconds`` reaches a session that is
        already running. Costs one W3C round trip only when the value changed.

        Best-effort: a driver that refuses the call keeps whatever bound it had,
        and the navigation that follows is left to fail on its own terms. Raising
        here would turn "we could not tighten the timeout" into "you cannot use
        the browser", which is strictly worse than the 300s default this exists
        to replace.
        """
        try:
            wanted = float(self._page_load_timeout())
        except (TypeError, ValueError):
            wanted = float(DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS)
        if wanted == self._timeout_in_force:
            return
        try:
            self._driver.set_page_load_timeout(wanted)
        except Exception as e:
            logger.warning(f"Could not set the page load timeout to {wanted}s: {e}")
            return
        self._timeout_in_force = wanted

    def _incomplete_load(self, drv, action: str, where: str) -> PageLoadTimeoutError:
        """Describe a navigation that ran out of time, as an error worth reading.

        Read *after* the bound expired, which is the only moment the answer is
        interesting: the document is normally parsed and usable by now and only
        the load event is missing, so the readyState and the outstanding
        subresources are what tell the operator that — rather than a bare
        timeout, which is what this replaces.

        Every probe is wrapped: the browser has just failed to finish a
        navigation, so anything here may fail too, and a diagnosis that raises
        would replace a useful error with a useless one.
        """
        ready, pending, load_end, dom_end = "", (), 0, 0
        try:
            ready, raw, load_end, dom_end = drv.execute_script(_INCOMPLETE_LOAD_JS)
            pending = tuple(str(p) for p in (raw or []))
        except Exception as e:
            logger.warning(f"Could not read why the load did not finish: {e}")
        try:
            tab = self._tabinfo(drv, selected=True)
        except Exception:
            # No window to describe. Nothing above can gate a landing it cannot
            # see, so say where we were asked to go and let the caller decide.
            tab = TabInfo(handle="", url=where, title="", selected=True,
                          profile_dir=str(self._profile_dir))

        bound = self._timeout_in_force or DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS
        # Judge by the timing entries, NOT by readyState: aborting the load
        # completes the document, so by now readyState reads "complete" on a page
        # whose load event never fired. loadEventEnd/domContentLoadedEventEnd
        # stay 0 for events that never happened, and survive the abort.
        if not dom_end:
            detail = ("the document never finished parsing, so it is probably "
                      "not worth reading")
        elif not load_end:
            detail = (f"the document parsed and its title is {tab.title!r}, but the "
                      f"load event had not fired")
        else:
            # Both events fired inside the bound; something after them held it
            # open. Describe rather than guess.
            detail = (f"the document and its load event both completed, but the "
                      f"navigation did not return (readyState {ready!r})")
        # Name what was outstanding AND that it is now dead: enforcing the bound
        # means chromedriver aborts the load (Page.stopLoading), so those requests
        # were cancelled and never resume. Saying only "still waiting on" would
        # invite the caller to wait, which cannot work.
        outstanding = (" Cancelled when the bound expired: " + ", ".join(pending) + "."
                       if pending else
                       " Nothing is identifiably outstanding, so the cause is not"
                       " a subresource browden can name.")
        # The document and its scripts are untouched by the abort — timers still
        # fire and fetches they start now still succeed — so a page that fills
        # itself in will have more to read shortly. Measured; see the design doc.
        usable = (" The tab is left on the page and its scripts keep running, so a"
                  " read may still work, and a page that loads its own content will"
                  " have more of it shortly."
                  if dom_end else "")
        return PageLoadTimeoutError(
            f"{action} {where!r} did not finish within {bound:g}s: {detail}.{outstanding}"
            f"{usable} Navigate again to retry what was cancelled, or raise "
            f"infra.page_load_timeout_seconds to wait longer.",
            tab=tab, ready_state=ready, pending=pending)

    def _tabinfo(self, drv, *, selected: bool) -> TabInfo:
        """Snapshot the driver's *currently focused* window as a TabInfo.

        The four TabInfo constructions (list_tabs / new_blank_tab / navigate /
        reload) all read the same fields off the focused window and only differ in
        ``selected`` — so callers switch to the window they mean, then ask here.
        """
        handle = drv.current_window_handle
        return TabInfo(
            handle=handle,
            url=drv.current_url,
            title=drv.title,
            selected=selected,
            profile_dir=str(self._profile_dir),
            incognito=handle in self._incognito_handles,
        )

    @staticmethod
    def _vet(el, *, require_displayed: bool = True):
        """``el`` if it is still in the page, displayed and enabled; else raise.

        The element came from :meth:`target_snapshot` in the same driver hold. If
        the page replaced it since, it is stale, and the caller must not act on
        whatever stands in its place now. ``require_displayed=False`` is for a
        file input the upload gate admitted as hidden; stale and disabled still
        raise.
        """
        try:
            if require_displayed and not el.is_displayed():
                raise ValueError("target element is not visible")
            if not el.is_enabled():
                raise ValueError("target element is disabled")
        except StaleElementReferenceException:
            raise ValueError("target element left the page before it could be acted on") from None
        return el

    def list_tabs(self) -> list[TabInfo]:
        drv = self._drv()
        current_handle = drv.current_window_handle
        tabs = []
        for handle in drv.window_handles:
            drv.switch_to.window(handle)
            tabs.append(self._tabinfo(drv, selected=(handle == current_handle)))
        drv.switch_to.window(current_handle)
        return tabs

    def list_handles(self) -> list[str]:
        handles = list(self._drv().window_handles)
        if self._unclaimed_window not in handles:
            # The window the launch came up with has been closed (by a human, or
            # by a gate bouncing it off-list) before any tab adopted it: there is
            # nothing left to adopt, and has_unclaimed_window — which the session
            # layer asks right after this — must not claim otherwise.
            self._unclaimed_window = None
        return handles

    def has_unclaimed_window(self) -> bool:
        """Whether a blank tab would adopt the launch's own window (see the interface)."""
        return self._unclaimed_window is not None

    def _claim_launch_window(self, drv) -> bool:
        """Adopt the window this Chrome started with as the tab being opened, if we can.

        A launch opens one window whichever way it was triggered — a cold start,
        a mode switch, a Chrome-update restart, healing a browser that died. The
        caller asking for a tab wants *a* blank tab, and that window is one: it
        is blank, it is live, and no id names it. Opening a second one beside it
        instead leaves it tracked by nobody and therefore unreclaimable (the
        session's reconcile only drops registry entries whose windows are gone),
        and still counted against ``infra.max_tabs_per_session`` — one leaked
        window per launch, and at a cap of 1 a session that can never open a tab
        again. See issue #212.

        Returns False, leaving the caller to open a window, when the window is
        gone or is no longer blank: a navigated window is somebody's page, and
        the fix for a bookkeeping leak must not cost them that.
        """
        handle, self._unclaimed_window = self._unclaimed_window, None
        if handle is None or handle not in drv.window_handles:
            return False
        try:
            _switch(drv, handle)
        except TabNotFoundError:
            return False          # closed between the listing and the switch
        url = drv.current_url
        if url not in _UNUSED_WINDOW_URLS:
            return False
        if url != "about:blank":
            # The new-tab page is "unused", not "blank": blank it, so an adopted
            # tab is born exactly like an opened one rather than handing the
            # caller a chrome:// URL it then has to navigate away from.
            drv.get("about:blank")
        return True

    def new_blank_tab(self, incognito: bool = False) -> TabInfo:
        drv = self._drv()
        if not incognito:
            if not self._claim_launch_window(drv):
                drv.switch_to.new_window("tab")
            return self._tabinfo(drv, selected=True)

        # An incognito tab is a page target in an incognito *browser context*,
        # which only the browser-level CDP socket can create (see cdp.py), so
        # there is nothing to adopt here: the launch's window lives in the
        # ordinary context and stays on offer for the next plain tab.
        # Everything after that is an ordinary selenium window handle.
        #
        # The context stays inside this same Chrome and this same profile
        # directory, which is the point: the tab is isolated from the profile's
        # cookies and storage, but it is still this profile's session, so it is
        # still governed by this profile's allowlist rules. Routing it to some
        # other profile_dir would have silently moved it out from under them.
        if self._devtools_port is None:                     # pragma: no cover - _drv guarantees it
            raise RuntimeError("no DevTools port for the running Chrome")
        if self._incognito_context is None:
            self._incognito_context = cdp.create_browser_context(self._devtools_port)
            logger.info(f"Opened an incognito browser context (profile={self._profile_dir})")
        # new_window: an OTR tab must not sit as a tab in the profile's own
        # window, where it renders identically to the credentialed tabs beside
        # it and an operator watching the screen cannot tell them apart.
        handle = cdp.create_target(self._devtools_port, self._incognito_context,
                                   new_window=True)
        self._incognito_handles.add(handle)
        # chromedriver lists targets from other browser contexts, so the new
        # handle is switchable like any other; select it so the caller gets the
        # same "new tab is selected" contract as a normal tab.
        _switch(drv, handle)
        self._focused = handle
        return self._tabinfo(drv, selected=True)

    def close_tab(self, handle: str) -> None:
        drv = self._drv()
        # Establish that this tab exists BEFORE judging whether it is the last
        # one. A handle that is already gone — a human closed it in Chrome, or
        # the page did — must report TabNotFoundError whatever the window count
        # is, because the postcondition the caller wants already holds and it
        # drops its bookkeeping on that error. Asking "is one window left?"
        # first answers about a tab that is no longer there: with a single
        # surviving window the caller got the last-tab ValueError instead, kept
        # the dead handle tracked, and went on reporting it from list_tabs.
        _switch(drv, handle)
        if len(drv.window_handles) == 1:
            raise ValueError("Cannot close the last tab")
        drv.close()
        self._forget_frames(handle)  # the closed tab's frame focus
        self._frame_lost.discard(handle)
        self._drop_incognito(handle)
        # drv.close() leaves the driver focused on the now-dead handle. The next
        # command — or _drv()'s health check, which reads current_window_handle —
        # would then mistake the session for dead and relaunch the whole browser,
        # taking every other tab with it. Re-focus a survivor to keep the session
        # valid.
        remaining = drv.window_handles
        if remaining:
            drv.switch_to.window(remaining[0])

    def _drop_incognito(self, handle: str) -> None:
        """Forget a closed incognito tab; dispose the context with the last one.

        Chrome ends an incognito session when its last window closes, taking the
        cookies with it. Mirroring that here means an agent can actually rely on
        "close the incognito tab and that session is gone", rather than leaving a
        context alive for the life of the browser for a later incognito tab to
        inherit.
        """
        if handle not in self._incognito_handles:
            return
        self._incognito_handles.discard(handle)
        if self._incognito_handles or self._incognito_context is None:
            return
        context, self._incognito_context = self._incognito_context, None
        if self._devtools_port is None:                     # pragma: no cover - set with the launch
            return
        try:
            cdp.dispose_browser_context(self._devtools_port, context)
        except cdp.CdpError as e:
            # Best-effort: the context dies with the browser anyway, so this
            # costs memory until shutdown, never correctness.
            logger.warning(f"Could not dispose the incognito browser context: {e}")

    def select_tab(self, handle: str) -> None:
        _switch(self._drv(), handle)
        # switch_to.window just reset the frame context to this window's top
        # document; restore whatever frame this tab was focused into.
        self._focused = handle
        self._replay_frames(handle)

    def _replay_frames(self, handle: str) -> None:
        """Re-enter the frame path recorded for ``handle`` after a window focus.

        ``switch_to.window`` (in ``select_tab``) always lands on the top document,
        so a tab that the agent switched into an iframe must be walked back down its
        recorded path before any DOM op runs — otherwise the soup cache would read
        the *top* page's ``page_source`` and the agent would silently lose the frame.

        The walk re-enters only the frames that were admitted. The top page must
        still be the one the frames were entered from (ignoring a ``#fragment``),
        each hop's selector must resolve to exactly one element, and each document
        landed on must have the origin admitted on entry. A page that navigated its
        top, removed a frame or swapped one for another origin's fails that: the
        path is forgotten, the tab stays at its top document, and it is marked
        frame-lost, so the next gated op raises :class:`FrameFocusError` (see
        ``_raise_if_frame_lost``) instead of reading or acting in a frame no gate
        ever saw.
        """
        path = self._frame_paths.get(handle)
        if not path:
            return
        drv = self._drv()
        drv.switch_to.default_content()
        try:
            if _without_fragment(drv.current_url) != _without_fragment(self._frame_tops.get(handle, "")):
                raise NoSuchElementException("the top page moved since the frame was entered")
            for selector, origin in path:
                matches = drv.find_elements(By.CSS_SELECTOR, selector)
                if len(matches) != 1:
                    raise NoSuchElementException(f"frame path hop {selector!r} no longer resolves")
                drv.switch_to.frame(matches[0])
                landed = drv.execute_script(_EFFECTIVE_DOCUMENT_URL_JS)
                if url_origin(landed) != origin:
                    raise NoSuchElementException(f"frame {selector!r} now holds another origin's document")
        except Exception as e:
            logger.info(f"Frame path for tab {handle} no longer valid ({e}); reset to top document")
            drv.switch_to.default_content()
            self._forget_frames(handle)
            self._frame_lost.add(handle)

    def _forget_frames(self, handle: str) -> None:
        self._frame_paths.pop(handle, None)
        self._frame_tops.pop(handle, None)

    def navigate(self, url: str) -> TabInfo:
        drv = self._drv()
        self._reset_frames(drv)  # a new top document — drop any recorded frame focus
        try:
            drv.get(url)
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab to navigate") from None
        except TimeoutException:
            # The bound expired. Not fatal and not a dead tab: the document is
            # usually parsed and only the load event is missing, so hand the
            # caller where it landed along with why — it still has a landing to
            # gate, and the agent still has a page it may be able to read.
            raise self._incomplete_load(drv, "navigating to", url) from None
        _wait_for_title(drv)
        return self._tabinfo(drv, selected=True)

    # One script, so the URL and the content are of the same instant: page JS
    # can't navigate in between. The URL is the *effective* one, as document_url
    # reports it: a frame the page wrote (about:srcdoc, a scripted about:blank) is
    # judged by the page that wrote it, never by a bare about: URL the read policy
    # would wave through.
    _PAGE_SNAPSHOT_JS = _EFFECTIVE_URL_FN + "return [effectiveUrl(), document.documentElement.outerHTML];"
    # Capped at two matches: a write needs exactly one, and two shows it isn't.
    _TARGET_SNAPSHOT_JS = _EFFECTIVE_URL_FN + """
        const els = document.querySelectorAll(arguments[0]);
        const first = els.length ? els[0] : null;
        return [effectiveUrl(), document.documentElement.outerHTML, els.length,
                first && first.tagName.toLowerCase(), first];
    """

    # The iframe to enter, in ONE script: how many elements matched, the first
    # one's tag, its resolved ``src`` property (the browser has already resolved it
    # against the document holding the iframe, honouring any <base>; empty for a
    # srcdoc frame) and the element itself. So the src that is checked and the
    # element switched into are of the same instant.
    _FRAME_TARGET_JS = """
        const els = document.querySelectorAll(arguments[0]);
        const first = els.length ? els[0] : null;
        return [els.length, first && first.tagName.toLowerCase(),
                (first && first.src) || null, first];
    """

    def page_snapshot(self) -> PageSnapshot:
        # Operates on the focused tab; the caller select_tab's first (uniform
        # tab-targeting contract — no method self-focuses from a handle).
        drv = self._drv()
        try:
            url, html = drv.execute_script(self._PAGE_SNAPSHOT_JS)
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab") from None
        except Exception as e:
            # Script can't run here (a chrome:// page); see document_url. Inside a
            # frame there is no fallback: current_url is the TOP page's, so it
            # would gate one document and hand back another.
            if self.in_frame():
                raise FrameFocusError(
                    "can't read the focused frame's URL, so it can't be gated — "
                    "switch_to_default_content, then switch_to_frame again") from e
            return PageSnapshot(url=self.current_url(), html=drv.page_source)
        return PageSnapshot(url=url, html=html)

    @staticmethod
    def _selector_script(drv, script: str, css_selector: str):
        """Run ``script`` with ``css_selector`` as ``arguments[0]``; translate a bad selector."""
        try:
            return drv.execute_script(script, css_selector)
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab to act in") from None
        except (JavascriptException, InvalidElementStateException) as e:
            # Chromedriver reports querySelectorAll's SyntaxError as "invalid
            # element state"; match the message, not the class.
            if "not a valid selector" not in (e.msg or ""):
                raise
            raise InvalidSelectorError(f"{css_selector!r} is not a valid selector") from None

    def target_snapshot(self, css_selector: str) -> TargetSnapshot:
        drv = self._drv()
        url, html, count, tag, ref = self._selector_script(drv, self._TARGET_SNAPSHOT_JS, css_selector)
        return TargetSnapshot(url=url, html=html, count=count, tag=tag, ref=ref)

    def reload(self) -> TabInfo:
        drv = self._drv()
        self._reset_frames(drv)  # a reload re-fetches the top document — frame focus is gone
        # The URL before the refresh: a reload that times out has no new URL to
        # name, and reading current_url from a driver mid-navigation is the one
        # thing here that can block again.
        was = self._safe_current_url(drv)
        try:
            drv.refresh()
        except TimeoutException:
            raise self._incomplete_load(drv, "reloading", was) from None
        _wait_for_title(drv)
        return self._tabinfo(drv, selected=True)

    @staticmethod
    def _safe_current_url(drv) -> str:
        try:
            return drv.current_url
        except Exception:
            return "(the current page)"

    def _reset_frames(self, drv) -> None:
        """Drop the focused tab's frame path and return the driver to the top document."""
        if self._focused is not None:
            self._forget_frames(self._focused)
            self._frame_lost.discard(self._focused)
        drv.switch_to.default_content()

    # -- frame navigation ---------------------------------------------------

    _MATCHES_JS = "try { return arguments[0].matches(arguments[1]); } catch (e) { return false; }"

    def enter_frame(self, css_selector: str, check_src, check_landed, *,
                    hidden_frames: "tuple[str, ...]" = ()) -> dict:
        """Switch the focused tab into the iframe at ``css_selector``, gated, or not at all.

        ``check_src(src)`` runs before the switch, on the frame's declared target;
        ``check_landed(top_url, frame_url)`` runs after it, on the document actually
        landed on. Any failure from the switch on — a refusal, or the URL script
        throwing — restores the focus this tab had before and re-raises, so the
        driver is never left inside a frame that wasn't admitted. Only then is the
        selector pushed onto the tab's frame path (see ``_replay_frames``).

        The iframe must be displayed, unless the element itself matches one of
        ``hidden_frames`` (CSS selectors the caller's rules name for this
        document; ``'*'`` matches any). A hidden frame is a common place for a
        page to put content the human cannot see, so it is entered only by opt-in.
        """
        drv = self._drv()
        count, tag, src, el = self._selector_script(drv, self._FRAME_TARGET_JS, css_selector)
        if count != 1:
            raise ValueError(f"{css_selector!r} matched {count} elements; "
                             "switch_to_frame needs exactly one iframe")
        if tag not in ("iframe", "frame"):
            raise ValueError(f"{css_selector!r} is a <{tag}>, not an iframe/frame")
        # Not stale, enabled, and displayed — or, for a hidden / zero-size frame
        # (Google Docs' iframe.docs-texteventtarget-iframe), matched by a selector
        # the rules for this document opted in with. The match is on the element
        # the browser found, not on the caller's selector string.
        el = self._vet(el, require_displayed=False)
        try:
            displayed = el.is_displayed()
        except StaleElementReferenceException:
            raise ValueError("target element left the page before it could be acted on") from None
        if not displayed and not any(drv.execute_script(self._MATCHES_JS, el, sel)
                                     for sel in hidden_frames):
            raise ValueError(
                "target element is not visible — a hidden frame is entered only when a "
                "write-text or press-key rule for this page names it in hidden_frames")
        if src:
            check_src(src)
        top_url = drv.current_url  # top-level context URL — unchanged by the switch below
        try:
            drv.switch_to.frame(el)
            frame_url = drv.execute_script(_EFFECTIVE_DOCUMENT_URL_JS)
            check_landed(top_url, frame_url)
        except BaseException:
            self._restore_frame_focus()
            raise
        path = self._frame_paths.setdefault(self._focused, [])
        if not path:
            self._frame_tops[self._focused] = top_url
        path.append((css_selector, url_origin(frame_url)))
        return {"frame_url": frame_url, "top_url": top_url}

    def _restore_frame_focus(self) -> None:
        """Put the driver back on the focused tab's *recorded* frame path."""
        self._drv().switch_to.default_content()
        self._replay_frames(self._focused)

    def retreat_to_top(self) -> None:
        self._reset_frames(self._drv())

    def in_frame(self) -> bool:
        return bool(self._frame_paths.get(self._focused))

    def _raise_if_frame_lost(self) -> None:
        """Report, once, that the focused tab's frame vanished and it is back at its top."""
        if self._focused in self._frame_lost:
            self._frame_lost.discard(self._focused)
            raise FrameFocusError(
                "the frame this tab was focused on is gone or has changed (removed, "
                "replaced by another origin's, or its page moved); the tab is back at "
                "its top document — switch_to_frame again to read inside a frame")

    def switch_to_parent_frame(self) -> dict:
        """Move the focused tab up one frame level (toward the top document).

        Returns the landed frame's ``document.URL`` and the tab's top-level URL so
        the caller can re-gate the ancestor — it may have been navigated to an
        untrusted page since we descended.
        """
        self._raise_if_frame_lost()  # "up one level" from a frame that's gone is meaningless
        drv = self._drv()
        drv.switch_to.parent_frame()
        path = self._frame_paths.get(self._focused)
        if path:
            path.pop()
            if not path:
                self._forget_frames(self._focused)
        # document_url: falls back to current_url at the top page (a chrome:// page
        # runs no script), and raises FrameFocusError inside a frame.
        return {"frame_url": self.document_url(), "top_url": drv.current_url}

    def switch_to_default_content(self) -> dict:
        """Return the focused tab to its top document, forgetting the frame path.

        Returns the top document's ``document.URL`` (== ``top_url``) so the caller
        can re-gate it — another process may have moved the top page meanwhile.
        """
        drv = self._drv()
        drv.switch_to.default_content()
        self._forget_frames(self._focused)
        self._frame_lost.discard(self._focused)  # leaving anyway: nothing to report
        # document_url: falls back to current_url at the top page (a chrome:// page
        # runs no script), and raises FrameFocusError inside a frame.
        return {"frame_url": self.document_url(), "top_url": drv.current_url}

    def current_url(self) -> str:
        try:
            return self._drv().current_url
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab") from None

    def document_url(self) -> str:
        """URL of the *focused document* (``document.URL``), for policy gating.

        Unlike ``current_url`` — the top-level browsing context's URL, i.e. what the
        address bar shows — this reflects whichever document the driver is currently
        focused on. So once focus is inside an iframe, the read/write gates see the
        frame's own URL rather than the top page's; when focus is at the top the two
        are identical. A frame the parent wrote (``about:srcdoc`` / a scripted
        ``about:blank``) is reported by the URL of the same-origin document that
        wrote it (see ``_EFFECTIVE_DOCUMENT_URL_JS``).

        At the top document, falls back to ``current_url`` when script can't run
        there (e.g. a ``chrome://`` internal page disallows ``execute_script``) —
        those URLs are handled by the read policy's special cases anyway. Inside a
        frame there is no such fallback: ``current_url`` is the *top* page's URL, so
        gating on it would judge one document and read another. It raises
        :class:`FrameFocusError` instead — as it does, once, when the frame the tab
        was focused on has vanished from the page (see ``_replay_frames``).
        """
        self._raise_if_frame_lost()
        drv = self._drv()
        try:
            return drv.execute_script(_EFFECTIVE_DOCUMENT_URL_JS)
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab") from None
        except Exception as e:
            if self.in_frame():
                raise FrameFocusError(
                    "can't read the focused frame's URL, so it can't be gated — "
                    "switch_to_default_content, then switch_to_frame again") from e
            return self.current_url()

    def screenshot(self) -> bytes:
        try:
            return self._drv().get_screenshot_as_png()
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab to screenshot") from None

    def click_target(self, ref) -> dict:
        drv = self._drv()
        try:
            url_before = drv.current_url
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab to click in") from None
        self._vet(ref).click()
        _wait_for_title(drv)
        return {
            "clicked": True,
            "url_before": url_before,
            "url": drv.current_url,
            "title": drv.title,
        }

    def insert_text_target(self, ref, value: str, *, hidden: bool = False) -> dict:
        drv = self._drv()
        if webdriver_special_chars(value):
            # The gate refuses these; the primitive is defence in depth.
            raise ValueError("text contains WebDriver special-key code points")
        el = self._vet(ref, require_displayed=not hidden)
        if hidden and not self._displayed(el):
            # An editor's hidden text-event target: type at the editor's own
            # caret. No clear() — the editor consumes what lands here, and
            # clearing it is an edit of its own the editor may act on. A
            # displayed field takes the ordinary path below even under the
            # hidden-editor opt-in.
            self._send_to_hidden_editor(drv, el, [[ch] for ch in value])
            return {"inserted": True, "value": value, "url": drv.current_url, "title": drv.title}
        try:
            el.clear()
        except InvalidElementStateException:
            # contenteditable / rich fields don't support clear(); select-all + delete.
            el.send_keys(Keys.CONTROL, "a")
            el.send_keys(Keys.DELETE)
        el.send_keys(value)
        return {
            "inserted": True,
            "value": value,
            "url": drv.current_url,
            "title": drv.title,
        }

    def upload_file_target(self, ref, file_path: str, *, hidden: bool = False) -> dict:
        """Hand ``file_path`` to the file input ``ref``.

        ``send_keys(path)`` on an ``<input type=file>`` is Selenium's documented
        upload mechanism: it sets the input's file list directly and fires the
        page's ``change`` handler, without the native OS file dialog a real click
        would open (which is outside the DOM and which browden could not drive).

        Deliberately **no** ``clear()``, unlike :meth:`insert_text_target`: on a
        file input ``clear()`` is not the "wipe the old value" step it is for a
        text box, and the path through it is untested here. The caller has
        already judged this exact element and this exact path.

        ``hidden=True`` means the gate admitted this input as a hidden control, so
        it is not required to be displayed. ChromeDriver accepts ``send_keys`` on
        a hidden file input (W3C ``strictFileInteractability`` is off by default),
        which is what makes such an input reachable at all.

        A ``multiple`` input is emptied first. ChromeDriver *appends* to such an
        input's file list (W3C), so a second call, or a file a human picked
        earlier, would otherwise travel with this one; emptying it keeps "one
        admitted path, one file at the browser". Assigning ``""`` to a file
        input's ``value`` is the one write the platform allows, it clears the
        list, and it fires no ``change`` event.
        """
        drv = self._drv()
        el = self._vet(ref, require_displayed=not hidden)
        if el.get_dom_attribute("multiple") is not None:
            drv.execute_script("arguments[0].value = '';", el)
        el.send_keys(file_path)
        return {
            "uploaded": True,
            "file_path": file_path,
            "url": drv.current_url,
            "title": drv.title,
        }

    @staticmethod
    def _displayed(el) -> bool:
        try:
            return el.is_displayed()
        except StaleElementReferenceException:
            raise ValueError("target element left the page before it could be acted on") from None

    # Focus `el`, then report whether keys sent now would reach it: the focused
    # element of this document is `el` (or an editing host inside it), this
    # document has focus, and every ancestor frame has this frame focused — a
    # handler that moved focus to the parent page leaves this document's
    # activeElement on `el`, so the inner check alone would not see it. A
    # focus/focusin handler runs inside focus() (see _send_to_hidden_editor), so
    # a page that moves focus away has done so by the time this returns.
    _FOCUS_AND_CHECK_JS = """
        const el = arguments[0];
        if (document.activeElement !== el) el.focus();
        const a = document.activeElement;
        if (!(a === el || (a !== null && el.contains(a)))) return false;
        if (!document.hasFocus()) return false;
        let w = window;
        try {
            while (w !== w.top) {
                if (w.parent.document.activeElement !== w.frameElement) return false;
                w = w.parent;
            }
        } catch (e) {
            return false;
        }
        return true;
    """

    @classmethod
    def _check_focus(cls, drv, el) -> None:
        if not drv.execute_script(cls._FOCUS_AND_CHECK_JS, el):
            raise ValueError(
                "focus moved off the target element — refusing to send keys to an "
                "element the gate did not judge")

    @classmethod
    def _send_to_hidden_editor(cls, drv, el, steps: "list[list[str]]") -> None:
        """Send each key sequence in ``steps`` to the hidden editor ``el``, checking focus first.

        For a hidden editor the gate admitted. Element-send-keys would refuse a
        zero-size target as not interactable, so keys go to the browser's focused
        element instead, and each step is sent only after :meth:`_check_focus`
        confirms that is ``el`` (focusing it if needed). A page's focus handler
        could otherwise move focus to an element no gate judged (another field,
        the parent page, another frame) and the text, chord or paste would land
        there. ``insert_text`` sends one character per step. In a chord the
        modifiers are pressed first, then focus is checked (and put back on
        ``el``) again before the base key, so a modifier's keydown handler cannot
        redirect the base key; if focus cannot be put back, the modifiers are
        released and nothing else is sent.

        What this does NOT close: the check and the keys are separate driver
        commands, so a page timer that fires in the few milliseconds between
        them can still move focus first, and the step in flight would follow it
        (the next step's check then refuses). The ordinary, displayed path has
        the same window between its focus() and its keys. Closing it would need
        input dispatched to an element rather than to "whatever is focused",
        which the browser does not offer for keyboard input.

        Focus emulation (CDP) is on only for the duration: a window without OS
        focus (headless, or a headed Chrome behind another window) otherwise
        defers focus events until the first key arrives, so a page's focus
        handler would run after the check. It is switched off again afterwards,
        also on error, so later tools and a human see normal focus behaviour.
        """
        modifiers = set(_SELENIUM_MODIFIERS.values())
        drv.execute_cdp_cmd("Emulation.setFocusEmulationEnabled", {"enabled": True})
        try:
            for seq in steps:
                mods = [k for k in seq if k in modifiers]
                rest = [k for k in seq if k not in modifiers]
                cls._check_focus(drv, el)
                if mods:
                    chain = ActionChains(drv)
                    for k in mods:
                        chain = chain.key_down(k)
                    chain.perform()
                    try:
                        cls._check_focus(drv, el)
                    except ValueError:
                        release = ActionChains(drv)
                        for k in reversed(mods):
                            release = release.key_up(k)
                        release.perform()
                        raise
                chain = ActionChains(drv)
                for k in rest:
                    chain = chain.send_keys(k)
                for k in reversed(mods):
                    chain = chain.key_up(k)
                chain.perform()
        finally:
            try:
                drv.execute_cdp_cmd("Emulation.setFocusEmulationEnabled", {"enabled": False})
            except Exception as e:  # noqa: BLE001 — never mask the real outcome
                logger.info(f"could not switch focus emulation off again: {e}")

    def press_key_target(self, ref, key: str, *, hidden: bool = False) -> dict:
        drv = self._drv()
        try:
            url_before = drv.current_url
        except NoSuchWindowException:
            raise TabNotFoundError("there is no active tab to press a key in") from None
        el = self._vet(ref, require_displayed=not hidden)
        # The gate only lets well-formed keys through; anything else is a bug.
        sequence = _selenium_key_sequence(key)
        if hidden and not self._displayed(el):
            self._send_to_hidden_editor(drv, el, [sequence])
            _wait_for_title(drv)
            return {"pressed": True, "key": key, "url_before": url_before,
                    "url": drv.current_url, "title": drv.title}
        # Focus by reference (not a coordinate click, so no hit-testing — an
        # overlay can't intercept it), then dispatch the key to the now-active
        # element. send_keys targets `el`, which the explicit focus() guarantees is
        # focused even for non-input controls (a <tr>/<div> a11y widget). For a
        # contenteditable this also keeps the caret: focus() on an element that
        # already has focus is a no-op, and ChromeDriver moves the caret to the
        # end only when the element was NOT focused — so a selection built up by
        # earlier presses survives into this one.
        drv.execute_script("arguments[0].focus();", el)
        el.send_keys(*sequence)
        _wait_for_title(drv)
        return {
            "pressed": True,
            "key": key,
            "url_before": url_before,
            "url": drv.current_url,
            "title": drv.title,
        }
