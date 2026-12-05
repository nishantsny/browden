import argparse
import asyncio
import contextlib
import functools
import importlib.metadata
import os
import signal
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Annotated


from ..common.logger import logger
from ..common.profile import canonical_profile_dir
from ..configs.loader import (
    RuntimeConfigurationRefresher,
    ConfigError,
    DEFAULT_RELOAD_INTERVAL_SECONDS,
    SAMPLE_ALLOWLIST,
    load_runtime_configuration,
    resolve_allowlist_path,
)
from ..dependencies.mcp import Image, MCPServer, ToolError
from ..dependencies.pydantic import Field
from ..web_navigator.selenium_chrome import SeleniumChromeBackend
from .session_management.browser_session_store import BrowserSessionStore, UnknownTabError

from .validator import (
    BrowdenAccessRuleSet,
    BrowdenRuntimeConfiguration,
    SessionBusyError,
    ValidationError,
    click_gate,
    frame_gate,
    press_key_gate,
    read_gate,
    upload_file_gate,
    validate_url,
    write_text_gate,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
# What list_profiles reports for a profile the allowlist doesn't configure.
RUNTIME_PROFILE_DESCRIPTION = "none, created at runtime"

_INSTRUCTIONS = (
    "browden drives a real Chrome session. Within a single profile-dir there is ONE browser session. You can open multiple tabs within that one session, and you may fire concurrent requests at them: selenium (the underlying automation library) is not thread-safe, so a session serves its requests one at a time behind a lock, each re-selecting its own tab when its turn comes. A request that waits more than 10s for its turn comes back with a 'browser session busy' error; retry it. A new profile-dir can be chosen while creating a new tab. If you choose a previously used profile-dir, then the previous session will be reused. Creating a new tab will return a tab-id which is unique across all sessions, pass it back verbatim on other tools. A tab must be selected before any operation acts on it: passing a tool the tab's id selects that tab, and only one tab per session can be selected at a time. Before opening a tab, call list_profiles to see which profiles the operator has configured and what each one is for (which logins it holds, what it may do), and pass the profile_dir of the one that fits the task to new_blank_tab. Pass incognito=true to new_blank_tab for a tab that starts signed out, with its own cookie jar that is discarded when the tab closes; it stays in the same profile, so the same allowlist rules apply."
)


async def _converge_sessions_to_reloaded_config() -> None:
    """Apply a just-reloaded ``infra.software_webgl`` to every live session's Chrome.

    Registered as the refresher's ``on_reload`` hook (see
    ``_runtime_configuration_lifespan``). Most of a reloaded config needs no
    push — the next request reads it — but the WebGL mode is only given to Chrome
    on its command line, so the browsers already running were launched under the
    old config and converge only by being replaced.

    This is the whole reason the hook exists, and the reason it lives *here*: the
    config layer stays ignorant of sessions and browsers, and the server, which
    owns both, is what turns "the configuration changed" into "that profile's
    Chrome restarts". Sessions converge concurrently (each has its own driver
    lock, so a busy one cannot hold up the others, and the poller waits one lock
    timeout rather than one per session), and each is best-effort: a session that
    is busy or fails keeps its stale mode for the backstops — its next reaper
    tick or its next ``new_blank_tab`` — to pick up.
    """
    sessions = _store.sessions()
    if not sessions:
        return
    results = await asyncio.gather(*(s.converge_software_webgl() for s in sessions),
                                   return_exceptions=True)
    for session, result in zip(sessions, results):
        if isinstance(result, BaseException):
            logger.warning(f"Could not apply the reloaded config to the session "
                           f"(profile={session.profile_dir}): {result}")


@contextlib.asynccontextmanager
async def _runtime_configuration_lifespan(_server: MCPServer) -> AsyncIterator[None]:
    """Run the live allowlist's hot-reload poller for the server's lifetime.

    Delegates to the refresher (see ``configs/loader/refresher.py``): the poller
    lives on the *same* event loop as the tools, started on boot and cancelled
    cleanly on shutdown.

    The hook that acts on a reload is registered here rather than at import, so
    it is bound to whichever refresher ``main`` resolved and so an import never
    installs a callback into a process that is not serving.
    """
    _refresher.on_reload(_converge_sessions_to_reloaded_config)
    async with _refresher.run():
        yield


def _version() -> str:
    """browden's installed version, for the handshake's ``serverInfo``.

    Empty when browden runs from a source tree that was never installed.
    """
    try:
        return importlib.metadata.version("browden")
    except importlib.metadata.PackageNotFoundError:
        return ""


mcp = MCPServer(
    "browden",
    instructions=_INSTRUCTIONS,
    version=_version(),
    lifespan=_runtime_configuration_lifespan,
)

# Import-time default: a *static* refresher over the repo sample (reads open,
# writes deny-all), so unit tests and library imports see a deterministic policy
# and watch no file. main() re-resolves (CLI > env > user config > sample) and
# replaces this with a file-watching refresher before serving. Every tool reads
# the live policy off ``_refresher.runtime_configuration``, which the refresher hot-reloads
# in place via a lock-free atomic swap (see configs/loader/refresher.py).
_refresher = RuntimeConfigurationRefresher.static(
    load_runtime_configuration(SAMPLE_ALLOWLIST) if SAMPLE_ALLOWLIST.exists() else BrowdenRuntimeConfiguration({}))

logger.info("Browden MCP module initialized")

# All per-profile session state and the customer<->backend id mapping live in
# the store (see session_management/browser_session_store.py).
_store = BrowserSessionStore()


def _default_cache_root(platform: str = sys.platform, os_name: str = os.name) -> Path:
    """Per-OS cache root for browden's shared state.

    An explicit ``XDG_CACHE_HOME`` wins on every platform (tests and power users
    rely on it); otherwise use each OS's idiomatic cache location — macOS
    ``~/Library/Caches``, Windows ``%LOCALAPPDATA%``, Linux ``~/.cache``.

    ``platform``/``os_name`` are injectable so the per-OS branches are testable
    from any host without perturbing ``os.name`` (which flips pathlib's flavour).
    """
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg)
    if platform == "darwin":
        return Path.home() / "Library" / "Caches"
    if os_name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) if local else Path.home() / "AppData" / "Local"
    return Path.home() / ".cache"


def _default_profile_dir() -> Path:
    """The shared default Chrome profile path (see ``_default_cache_root``).

    Lives here, not in the backend: the backend never falls back to a default —
    the server is the caller that decides which profile, and hands the backend a
    concrete path.
    """
    return canonical_profile_dir(_default_cache_root() / "browden" / "chrome-profile")


def _resolve_profile_dir(profile_dir: str | None) -> Path:
    """The concrete profile path for a request: the caller's, or the default.

    Canonicalized through the shared :func:`canonical_profile_dir`, so a path a
    caller spells one way names the same profile as the same path spelled
    another way — here and anywhere else a profile is named.

    **A caller's ``profile_dir`` must be absolute.** ``canonical_profile_dir``
    anchors a relative path to the server's *working directory*, so the same
    ``profile_dir`` names a different profile depending on how the server was
    launched: "reuse the profile I named last time" silently becomes "write a
    fresh empty one", and the caller cannot tell which it got. Worse, under the
    shipped systemd unit that working directory is the repo checkout, so a bare
    name like ``"research"`` writes a whole Chrome profile — its cookies and live
    logins — into a git checkout. The config has always refused a relative
    ``profiles:`` key for this reason (``schema._check_profiles``); the tool
    surface now refuses it too, rather than accepting what the config forbids.

    Raises :class:`ValidationError`, which reaches the caller as the refusal
    message, like every other gate.
    """
    if not profile_dir:
        return _default_profile_dir()
    try:
        expanded = Path(profile_dir).expanduser()
    except (OSError, RuntimeError, ValueError) as e:
        raise ValidationError(f"profile_dir {profile_dir!r} is not a usable path: {e}") from None
    if not expanded.is_absolute():
        raise ValidationError(
            f"profile_dir {profile_dir!r} must be an absolute path — a relative one would "
            f"resolve against the server's working directory, so it would name a "
            f"different profile depending on how the server was launched")
    return canonical_profile_dir(profile_dir)


def _access_rules_for(session) -> BrowdenAccessRuleSet:
    """The rule set that gates a request: the live rules, scoped to its profile.

    Every gate in this module is handed this and nothing else. The configuration
    is read off ``_refresher`` at call time (so a hot reload lands on the very
    next request), and scoped to the profile ``session`` drives — its own rules
    if the config gives it a ``profiles`` entry, the global ones otherwise.
    """
    return _refresher.runtime_configuration.access_rules_for(session.profile_dir)


def _backend_for(profile_dir: str | None) -> SeleniumChromeBackend:
    """Build a backend bound to the resolved profile path (empty; no Chrome yet).

    ``page_load_strategy`` goes in as a getter so a hot-reloaded
    ``infra.page_load_strategy`` reaches the next browser session (the backend
    reads it when it creates one). It does not go through the session store like
    ``software_webgl``: that one needs a Chrome relaunch to converge, while this
    is a chromedriver session capability that only a new session can carry, and
    nothing here closes a user's tabs to apply it.
    """
    return SeleniumChromeBackend(
        profile_dir=_resolve_profile_dir(profile_dir),
        page_load_strategy=lambda: _refresher.runtime_configuration.page_load_strategy)


def _tool(fn: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[dict]]:
    """Turn UnknownTabError / SessionBusyError into the error envelopes tools return.

    ``SessionBusyError`` means this request waited out the driver-lock timeout
    behind other requests on the same profile (see ``BrowserSessionManager``);
    the tab it names is fine, so the envelope echoes the ``id`` back the way the
    tab-gone one does, and the agent can simply retry.
    """
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs) -> dict:
        try:
            return await fn(*args, **kwargs)
        except UnknownTabError as e:
            return e.envelope
        except SessionBusyError as e:
            # MCPServer calls tools with keyword arguments, so the tab's id (if the
            # tool takes one) is in kwargs.
            id = kwargs.get("id")
            return e.envelope if id is None else {**e.envelope, "id": id}
    return wrapper


def _mcp_tool(fn: Callable[..., Awaitable]) -> Callable[..., Awaitable]:
    """Register ``fn`` as an MCP tool whose failures reach the caller with their message.

    MCPServer sends a caller the text of a ``ToolError`` and nothing else: any
    other exception is a crash to it, reported as a bare ``Error executing tool
    <name>``. (mcp 1.x sent every exception's message.) The message is how a
    caller learns what to do next — that the URL is not on the allowlist, that
    no rule admits the click, that the host did not resolve — so every
    exception goes out as a ``ToolError`` carrying it.

    Returns ``fn`` itself, not the registered wrapper, so code that calls a tool
    function directly still gets the exception it raised.
    """
    @functools.wraps(fn)
    async def reporting(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(str(e)) from e
    mcp.tool()(reporting)
    return fn


# -- navigation tools -------------------------------------------------------

@_mcp_tool
async def list_tabs() -> list[dict]:
    """List all open browser tabs across all profiles' sessions.

    Within a profile this drives the shared focused window like any other tab
    call, so it queues behind whatever else that profile is doing; concurrent
    calls are safe, they are just served one at a time per profile.

    Profiles whose Chrome has exited are skipped (they have no open tabs);
    listing never relaunches a browser.
    """
    logger.info("Tool called: list_tabs")

    async def _fetch(session) -> list[dict]:
        try:
            return await _fetch_profile(session)
        except SessionBusyError as e:
            # One profile too busy to answer must not sink the whole listing, and
            # must not look like "that profile has no tabs" either — report it in
            # place of its tabs so the agent knows to retry rather than assuming
            # the tabs are gone.
            logger.warning(f"list_tabs: session busy (profile={session.profile_dir})")
            return [{"error": str(e), "profile_dir": session.profile_dir}]

    async def _fetch_profile(session) -> list[dict]:
        if not await session.is_live():
            logger.info(f"list_tabs: skipping dead session (profile={session.profile_dir})")
            return []
        # H2: the session closes any tab parked off the read allowlist and leaves
        # it out of the listing, in the same driver hold as the listing itself.
        return await session.list_tabs(gate=read_gate(_access_rules_for(session)))

    listings = await asyncio.gather(*(_fetch(s) for s in _store.sessions()))
    logger.info("Tool finished: list_tabs")
    return [tab for tabs in listings for tab in tabs]


@_mcp_tool
async def list_profiles() -> list[dict]:
    """List the browser profiles, where each comes from, and what each is for.

    Call this before new_blank_tab to pick a profile_dir for the task; pass the
    entry's ``profile_dir`` to new_blank_tab as-is. ``source`` says where the
    profile is defined:

    * ``"allowlist"`` — configured by the operator. ``description`` is the
      operator's note from the allowlist, returned verbatim (null when the
      profile has none).
    * ``"runtime"`` — not in the allowlist: a profile_dir some new_blank_tab
      call named since the server started (or the default profile, before the
      allowlist names it). Its description is always
      ``"none, created at runtime"``, and it runs under the global rules only.

    The entry with ``"default": true`` is the profile used when profile_dir is
    omitted. Reads the live allowlist and the server's session list only; it
    never launches or drives a browser.
    """
    logger.info("Tool called: list_profiles")
    default = str(_default_profile_dir())
    descriptions = _refresher.runtime_configuration.profile_descriptions()
    profiles = [{"profile_dir": profile_dir, "source": "allowlist",
                 "description": description, "default": profile_dir == default}
                for profile_dir, description in descriptions.items()]
    # The default profile is always usable, so it is listed even before any
    # call has opened it; an allowlist entry for a path wins over its session.
    runtime = sorted({default, *(s.profile_dir for s in _store.sessions())} - descriptions.keys())
    profiles += [{"profile_dir": profile_dir, "source": "runtime",
                  "description": RUNTIME_PROFILE_DESCRIPTION, "default": profile_dir == default}
                 for profile_dir in runtime]
    logger.info("Tool finished: list_profiles")
    return profiles


@_mcp_tool
async def new_blank_tab(profile_dir: str | None = None, incognito: bool = False) -> dict:
    """Open a new blank tab and return it (navigate it afterwards).

    Only one tab can be driven at a time within a profile: concurrent requests
    to a profile's tabs are safe but are served one after another (each
    re-selects its own tab), so they do not run in parallel. Use separate
    profile_dirs for genuine parallelism.

    Parameters:

    profile_dir (optional, default: the configured default profile)
        Runs the request in an independent Chrome profile, with its own cookies,
        logins and allowlist rules. The returned id is only valid for that same
        profile. Call list_profiles first to see which profiles exist and what
        each one is for.

        It must be an **absolute** path: a relative one would resolve against
        the server's working directory, so the same name would mean a different
        profile depending on how the server was launched — and under the shipped
        systemd unit that is the repo checkout, where a Chrome profile has no
        business being written.

    incognito (optional, default: false)
        true opens a tab that starts signed out: its own cookie jar and storage,
        unable to see the profile's cookies (so none of the profile's logins
        apply) and unseen by them, keeping nothing once it closes. It is still a
        tab of the same profile, so that profile's allowlist rules apply
        unchanged. The session's incognito tabs share one context, as incognito
        windows do; closing the last of them ends that context and discards its
        cookies. Use it to see a site as a logged-out visitor, or to log into a
        second account without disturbing the profile's own session.

    The result's relaunched is true when this profile's Chrome was restarted to
    open this tab, which closed its other tabs: re-open those ids instead of
    retrying them.
    """
    logger.info(f"Tool called: new_blank_tab (profile_dir={profile_dir!r}, "
                f"incognito={incognito})")
    try:
        session = _store.get_or_create_session(
            _backend_for(profile_dir),
            max_sessions=_refresher.runtime_configuration.max_browser_sessions,
            # Getters, not values: the session's reaper re-reads them every tick,
            # so an infra.reap_interval_seconds, auto_restart_on_chrome_update or
            # software_webgl edit lands without a restart.
            reap_interval_seconds=lambda: _refresher.runtime_configuration.reap_interval_seconds,
            auto_restart_on_chrome_update=(
                lambda: _refresher.runtime_configuration.auto_restart_on_chrome_update),
            software_webgl=lambda: _refresher.runtime_configuration.software_webgl)
        result = await session.new_blank_tab(
            max_tabs=_refresher.runtime_configuration.max_tabs_per_session,
            incognito=incognito)  # wire dict with composite id
    except RuntimeError as e:
        return {"error": str(e)}
    logger.info("Tool finished: new_blank_tab")
    return result

@_mcp_tool
@_tool
async def close_tab(id: str) -> dict:
    """Close a tab by id."""
    logger.info(f"Tool called: close_tab (id={id!r})")
    session = _store.route(id)
    await session.close_tab(id)
    logger.info("Tool finished: close_tab")
    return {"closed": id}


@_mcp_tool
@_tool
async def select_tab(id: str) -> dict:
    """Switch the active tab."""
    logger.info(f"Tool called: select_tab (id={id!r})")
    session = _store.route(id)
    result = await session.select_tab(id)  # {"selected": id}, or the tab-gone envelope
    logger.info("Tool finished: select_tab")
    return result


@_mcp_tool
@_tool
async def navigate(url: str, id: str) -> dict:
    """Navigate the named tab to url. Url is gated by the per-host allowlist (query strings and fragments pass through)."""
    logger.info(f"Tool called: navigate (url={url!r}, id={id!r})")
    session = _store.route(id)  # routed first: the profile decides the rules
    access_rules = _access_rules_for(session)  # read once for the whole request
    url = validate_url(url, access_rules.read_policy)
    # The session re-gates wherever the navigation actually landed (a redirect can
    # go anywhere) and bounces an off-list landing, all in the navigate's own hold.
    result = await session.navigate(url, id=id, gate=read_gate(access_rules))
    logger.info("Tool finished: navigate")
    return result


# -- write tools ------------------------------------------------------------

@_mcp_tool
@_tool
async def click(css_selector: str, id: str) -> dict:
    """Click a control on a tab — the click action.

    Three server-side gates, all default-deny, must pass:
      1. The tab's host must be listed under the ``click`` section of the
         allowlist (and not on the denylist). The shipped default has no hosts
         enabled — the amazon.com entry in allowlist.yaml is commented out until
         you opt in.
      2. ``css_selector`` must resolve to exactly one element that is a real,
         visible, non-decoy clickable control — a ``<button>``, ``role="button"``,
         an ARIA widget entry (``role`` ``menuitem``, ``menuitemradio``,
         ``menuitemcheckbox``, ``option``, ``tab`` or ``treeitem`` — e.g. a
         Google Docs / Closure menu entry, which has no tabindex),
         ``<input type=submit|button>``, or an ``<a>`` anchor (an agent-targeted
         decoy, or a hidden/disabled element — ``aria-disabled="true"``,
         ``aria-hidden="true"``, ``display:none``, or inside a closed menu — is
         refused). This gate judges element *integrity*, not intent. The click
         is a real pointer sequence (pointerdown, mousedown, pointerup, mouseup,
         click), so menus that act on mousedown/mouseup rather than on the
         ``click`` event work. A ``<label>`` bound to a radio or
         checkbox also counts: pages routinely hide the native input in CSS and
         draw the visible control on the label, so the label is the only thing a
         human — or this tool — can click. Target it directly
         (``label[for="stage2"]``); the label's own visible text is what gate 3
         matches, and the control it activates must be a real, enabled,
         non-decoy radio/checkbox. For an anchor there is one extra check:
         where its href would navigate must itself be on the read allowlist (the
         same gate as ``navigate``) — relative and ``javascript:`` hrefs stay in
         place, a cross-domain href is allowed only if that site is allow-listed,
         and other schemes (``mailto:``/``tel:``/…) are refused — so a "click"
         can't be a disguised jump to a site you couldn't navigate to.
      3. The control's visible text must fully match the host's required
         ``label`` regex. *What* a control may do is defined here, by the
         operator — a host that wants to permit any control states it
         explicitly as ``label: '.*'`` (an omitted label fails config parsing).
    Any gate failing raises a ValidationError and nothing is clicked.

    DOM cache: ``css_selector`` is matched against the live page, not the cached
    snapshot the read tools answer from. Once the click is attempted the tab's
    snapshot is dropped, so the next read re-fetches the live page and sees what
    the click changed, with no ``invalidate_dom_cache`` or reload. That read
    rebuilds the snapshot, not this call, so it shows the page as it is when the
    read runs. If the page goes on changing after that read (a request that
    renders later), call ``invalidate_dom_cache`` and read again. See
    docs/dom-reads.md.
    """
    logger.info(f"Tool called: click (css_selector={css_selector!r}, id={id!r})")
    session = _store.route(id)
    # The rules are read once; the session runs every gate and the click in one
    # driver-lock hold (see docs/design/gate-atomicity.md).
    result = await session.click(css_selector, id=id, gate=click_gate(_access_rules_for(session)))
    logger.info("Tool finished: click")
    return result


@_mcp_tool
@_tool
async def insert_text(css_selector: str, value: str, id: str) -> dict:
    """Type text into a field on a tab — the write-text action.

    The text-entry counterpart of ``click``. Three server-side gates, all
    default-deny, must pass:
      1. The tab's host must be listed under the ``write-text`` section of the
         allowlist (and not on the denylist) — a section *separate* from
         ``click``, so permitting typing never implies permitting clicks, or the
         reverse.
      2. ``css_selector`` must resolve to exactly one element that is a real,
         visible, non-decoy, non-readonly text control (a ``<textarea>``, a
         text-like ``<input>``, or a ``contenteditable`` element). Integrity, not
         intent.
      3. The field's *visible label* — its placeholder / aria-label /
         aria-labelledby / associated ``<label>`` / title — must fully match the
         host's required ``write-text`` ``label`` regex, so the operator
         authorizes *which* boxes may be typed into by the name a human reads next
         to them. ``label: '.*'`` opts into any. As an explicit escape hatch for a
         box with *no* visible label, the host's ``field_ids`` may instead name it
         by exact ``id``/``name``; the field passes if the label OR an id matches.
    Any gate failing raises a ValidationError and nothing is typed.

    A rich editor's hidden text-event target (Google Docs types into a zero-size
    ``contenteditable`` inside ``iframe.docs-texteventtarget-iframe``; enter it
    with ``switch_to_frame``) fails gate 2's visibility check. A rule matching the
    page that sets ``hidden_editor: true`` and admits the element by label or
    ``field_ids`` admits it anyway — a ``contenteditable`` only, never an
    ``<input>``/``<textarea>``, and never a decoy, disabled or readonly one. Such
    a field is not cleared first: the text is typed at the editor's own caret.

    DOM cache: ``css_selector`` is matched against the live page, not the cached
    snapshot the read tools answer from. Once the typing is attempted the tab's
    snapshot is dropped, so the next read re-fetches the live page and sees what
    the typing changed, with no ``invalidate_dom_cache`` or reload. That read
    rebuilds the snapshot, not this call, so it shows the page as it is when the
    read runs. If the page goes on changing after that read (a request that
    renders later), call ``invalidate_dom_cache`` and read again. See
    docs/dom-reads.md.
    """
    logger.info(f"Tool called: insert_text (css_selector={css_selector!r}, id={id!r})")
    session = _store.route(id)
    # The rules are read once; the session runs every gate and the typing in one
    # driver-lock hold (see docs/design/gate-atomicity.md).
    result = await session.insert_text(css_selector, value, id=id,
                                       gate=write_text_gate(_access_rules_for(session), value))
    logger.info("Tool finished: insert_text")
    return result


@_mcp_tool
@_tool
async def upload_file(css_selector: str, file_path: str, id: str) -> dict:
    """Attach a local file to a file input on a tab — the upload-file action.

    How a receipt gets onto an expense, a document onto a form. It sets the
    ``<input type="file">`` directly, which is what a human's file-picker
    selection does to the page; clicking the control would open the operating
    system's own file dialog, which is not part of the page and which browden
    cannot drive.

    A section of its own, never part of ``write-text``: reading a file off this
    machine and handing it to a website is a different capability from typing
    into a box, so a host trusted with typing is not thereby trusted with the
    filesystem. Four server-side gates, all default-deny, must pass:
      1. The tab's host must be listed under the ``upload-file`` section of the
         allowlist (and not on the denylist), with a rule whose page selector
         matches this page.
      2. ``css_selector`` must resolve to exactly one element that is a real,
         visible, non-decoy, non-readonly ``<input type="file">``. Integrity, not
         intent. A ``multiple`` input is accepted: it is emptied first, then
         holds the one file.
         Most sites hide the real input and draw their own "Select files"
         button: target the hidden ``<input type="file">`` itself, never the
         button (clicking it opens the OS dialog). A hidden input passes only
         when the matching rule sets ``hidden_input: true`` and names the input
         — by its ``id``/``name`` in ``field_ids``, or, for an input with
         neither, by its exact ``accept`` attribute in ``accept`` (e.g.
         ``accept: ['video/*']`` for ``<input type="file" accept="video/*">``;
         whitespace around commas is ignored, nothing else is). ``accept``
         reaches only an input with no ``id`` and no ``name``, and only when it
         is the one such file input on the page carrying that value.
      3. That control must be authorized by a matching rule — by its visible
         label, by its exact ``id``/``name`` in the rule's ``field_ids``, or by
         its exact ``accept`` value in the rule's ``accept``. The id half matters
         more here than for text: a file input routinely carries no visible
         label at all, so no label regex could ever match it. ``id``, ``name``
         and ``accept`` are page markup rather than anything a human reads; they
         are honoured only on a host and path the operator allow-listed for
         ``upload-file``, and only for a value the operator wrote into the rule.
      4. ``file_path`` must resolve — through ``~``, ``..`` and every symlink —
         to an existing regular file under one of the operator's configured
         ``allowed_upload_locations``, no larger than the size cap (the largest
         among the rules admitting the control: a rule's ``max_bytes``, else the
         config's ``max_upload_bytes``, 1 MiB by default), and may contain no
         control character (the driver splits a path on newlines, so one would
         name a second file). The path the gate resolves is the one the browser
         is handed; it is never resolved a second time. **With no ``allowed_upload_locations``
         configured nothing is uploadable**, including under ``allow_all``: that
         grants authority over pages and says nothing about the filesystem.
    Any gate failing raises a ValidationError and nothing is sent.

    DOM cache: ``css_selector`` is matched against the live page, not the cached
    snapshot the read tools answer from. Once the upload is attempted the tab's
    snapshot is dropped, so the next read re-fetches the live page and sees what
    the upload changed, with no ``invalidate_dom_cache`` or reload. That read
    rebuilds the snapshot, not this call, so it shows the page as it is when the
    read runs. If the page goes on changing after that read (a request that
    renders later), call ``invalidate_dom_cache`` and read again. See
    docs/dom-reads.md.
    """
    logger.info(f"Tool called: upload_file (css_selector={css_selector!r}, "
                f"file_path={file_path!r}, id={id!r})")
    session = _store.route(id)
    # The rules are read once; the session runs every gate and the upload in one
    # driver-lock hold (see docs/design/gate-atomicity.md).
    # The file is named to the gate, not passed alongside it: the gate resolves
    # it once, and the path it admitted is the only one the session can reach.
    result = await session.upload_file(
        css_selector, id=id, gate=upload_file_gate(_access_rules_for(session), file_path))
    logger.info("Tool finished: upload_file")
    return result


@_mcp_tool
@_tool
async def press_key(css_selector: str, key: str, id: str) -> dict:
    """Focus an element on a tab and press a control key or chord — the press-key action.

    The keyboard counterpart of ``click``, for controls a coordinate click can't
    reach: elements the page made keyboard-operable (a ``tabindex`` list row, an
    ARIA widget) rather than a ``<button>``/``<a>``, and editors that take their
    keys in a ``contenteditable`` (Google Docs' text-event target, inside
    ``iframe.docs-texteventtarget-iframe``: enter it with ``switch_to_frame``).
    Four server-side gates, all default-deny, must pass:
      1. The tab's host must be listed under the ``press-key`` section of the
         allowlist (and not on the denylist) — a section separate from ``click``
         and ``write-text``.
      2. ``css_selector`` must resolve to exactly one element that is a real,
         visible, non-decoy *focusable* control (natively focusable, a
         ``contenteditable``, or carrying ``tabindex``). A bare ``<div onclick>``
         with no ``tabindex`` is refused — it isn't focusable. Integrity, not intent.
      3. ``key`` must be a key: a named key (Enter, Space, Tab, Escape, the
         arrows, Home/End, PageUp/PageDown, Backspace, Delete, Insert, F1–F12, …)
         or one character, optionally under modifiers ``Control``, ``Alt``,
         ``Shift``, ``Meta`` joined with ``+`` (``"Shift+ArrowRight"``,
         ``"Control+Alt+m"``, ``"Control++"``).
      4. Some page rule matching this URL must admit the control (its visible text
         matches the rule ``label``) AND list that exact ``key`` or chord in the
         rule's ``keys`` (modifier order does not matter), or list ``'*'`` (any
         keyboard command). Each chord is its own grant: listing
         ``Shift+ArrowRight`` does not allow ``ArrowRight``. That is the ONLY
         limit on which keys are sent — there is no built-in refusal. A listed
         character key (or ``'*'``) lets press_key type text, which bypasses
         ``write-text``'s label gate; a listed ``Control+v``/``Meta+v`` (or ``'*'``)
         pastes this machine's clipboard into the page. An ``allow_all`` profile
         authorizes every key and chord, paste included.
    A hidden editor's text-event target is reached as for ``insert_text``: a
    rule with ``hidden_editor: true`` admits a hidden/zero-size
    ``contenteditable`` at gate 2.
    Any gate failing raises a ValidationError and nothing is pressed.

    DOM cache: ``css_selector`` is matched against the live page, not the cached
    snapshot the read tools answer from. Once the key press is attempted the tab's
    snapshot is dropped, so the next read re-fetches the live page and sees what
    the key changed, with no ``invalidate_dom_cache`` or reload. That read
    rebuilds the snapshot, not this call, so it shows the page as it is when the
    read runs. If the page goes on changing after that read (a request that
    renders later), call ``invalidate_dom_cache`` and read again. See
    docs/dom-reads.md.
    """
    logger.info(f"Tool called: press_key (css_selector={css_selector!r}, key={key!r}, id={id!r})")
    session = _store.route(id)
    # The rules are read once; the session runs every gate and the key press in
    # one driver-lock hold (see docs/design/gate-atomicity.md).
    result = await session.press_key(css_selector, key, id=id,
                                     gate=press_key_gate(_access_rules_for(session), key))
    logger.info("Tool finished: press_key")
    return result


# Parameter annotations shared by the four DOM-query tools. MCPServer builds each
# tool's JSON schema from these annotations, so a `Field(description=...)` here is
# the only route by which the response caps reach an MCP client: without it the
# client sees four bare typed params and has to discover the caps by reading
# `dom/serialize.py` or by inferring them from a truncated response (#148).

IncludeHtml = Annotated[bool, Field(description=(
    "Also return the element's raw outer HTML in `html`. Off by default because HTML "
    "is large (an Amazon order card is ~355 chars of text but ~167 KB of HTML). This "
    "is the ONLY way to get more than 2000 chars out of one element: `text` is capped "
    "unconditionally and cannot be paginated."
))]

MaxHtmlBytes = Annotated[int, Field(description=(
    "Byte cap on the `html` field only. It does not affect `text`, and has no effect "
    "at all unless include_html=True. Truncation sets html_truncated=true — assert "
    "that it is false rather than trusting the returned length. Raise it (e.g. "
    "5000000) when you need a whole large node, such as a JSON blob rendered in <pre>."
))]

Limit = Annotated[int, Field(description=(
    "Paginate over matched ELEMENTS: return at most this many. Does not paginate the "
    "text or HTML within a single element."
))]

Offset = Annotated[int, Field(description=(
    "Paginate over matched ELEMENTS: skip this many before returning. Does not "
    "paginate the text or HTML within a single element."
))]


# -- frame navigation tools -------------------------------------------------
#
# The DOM-read tools observe only the *focused* document. These move a tab's
# frame focus so those tools can inspect an iframe's contents; the focus persists
# (browden replays it across the window-refocus every op performs) until moved
# back or reset by a navigate/reload.

@_mcp_tool
@_tool
async def switch_to_frame(css_selector: str, id: str) -> dict:
    """Switch a tab's focus INTO the iframe matched by css_selector (same-origin only).

    browden's DOM-read tools (query_selector, get_element_by_id, screenshot, …) see
    only the focused document, so an iframe's contents are invisible until you focus
    it here. After this succeeds those tools observe the frame; call
    ``switch_to_default_content`` (or ``switch_to_parent_frame``) to leave. A
    navigate/reload also resets the focus to the top document.

    Gates, all default-deny, all in the one driver hold that switches: the focused
    document must be on the read allowlist; the iframe's declared ``src`` is checked
    *before* switching; and *after* switching the frame's actual ``document.URL``
    must be read-allowed AND same-origin with the top page — cross-origin frames are
    refused. On any failure the focus is put back where it was and nothing inside
    the frame is inspected.
    """
    logger.info(f"Tool called: switch_to_frame (css_selector={css_selector!r}, id={id!r})")
    session = _store.route(id)
    # The tab's profile decides the rules; the session runs them in the switching hold.
    gate = frame_gate(_access_rules_for(session))
    result = await session.enter_frame(css_selector, id=id, gate=gate)
    logger.info("Tool finished: switch_to_frame")
    return result


@_mcp_tool
@_tool
async def switch_to_parent_frame(id: str) -> dict:
    """Switch a tab's focus up one frame level, toward the top document.

    Re-gated like every other tool call, not just on entry: an ancestor frame may
    have been navigated to an untrusted page by another process while we were deeper
    in the tree, so the landed document must be read-allowed AND same-origin with the
    top page. On refusal the driver retreats to the top document and the call raises.
    """
    logger.info(f"Tool called: switch_to_parent_frame (id={id!r})")
    session = _store.route(id)
    gate = frame_gate(_access_rules_for(session))
    result = await session.switch_to_parent_frame(id=id, gate=gate)
    logger.info("Tool finished: switch_to_parent_frame")
    return result


@_mcp_tool
@_tool
async def switch_to_default_content(id: str) -> dict:
    """Switch a tab's focus back to its top-level document, exiting all iframes.

    Re-gated like every other tool call: another process may have moved the top page
    to an untrusted URL since we descended, so the landed top document is re-checked
    against the read allowlist. On refusal the call raises — the driver is already at
    the top document (there is nowhere safer to retreat to), and the read tools
    likewise refuse to read it.
    """
    logger.info(f"Tool called: switch_to_default_content (id={id!r})")
    session = _store.route(id)
    gate = frame_gate(_access_rules_for(session))
    result = await session.switch_to_default_content(id=id, gate=gate)
    logger.info("Tool finished: switch_to_default_content")
    return result


# -- DOM-query tools --------------------------------------------------------
#
# These take a REQUIRED id (the id from new_blank_tab / navigate / list_tabs).
# Like navigate / select_tab / force_reload_tab, they never default to "the
# active tab": the active tab is shared state the human also controls, so an
# implicit default would silently act on whichever tab happens to be focused.
# A id that no longer names an open tab comes back as
# {"error": ..., "id": ...}.

@_mcp_tool
@_tool
async def get_element_by_id(element_id: str, id: str,
                            include_html: IncludeHtml = False,
                            max_html_bytes: MaxHtmlBytes = 4096) -> dict:
    """document.getElementById on a tab — one element node, or found=false (not an error) if absent.

    Caps: `text` is truncated at 2000 chars (`text_length` / `text_truncated` report
    the real size) and cannot be paginated; attribute values at 256 chars
    (`attributes_truncated`). For the full content of a node, pass include_html=True
    with a max_html_bytes large enough to hold it. See docs/dom-reads.md.

    Answers from the tab's cached DOM snapshot. The first read after a navigate, a
    write (click, insert_text, press_key, upload_file), a frame switch or
    invalidate_dom_cache takes the snapshot, and later reads reuse it. That first
    read sees the page as it is when the read runs. browden does not watch the
    page, so what the page changes on its own after the snapshot is taken,
    without changing its URL, is not seen until one of those drops the snapshot
    again; invalidate_dom_cache does it without touching the page. Once a
    snapshot is an hour old, the next read reloads the tab to retake it and
    reports reloaded=true.
    """
    logger.info(f"Tool called: get_element_by_id (element_id={element_id!r}, id={id!r})")
    session = _store.route(id)
    # H2: the session gates the tab's live URL in the same driver hold as the read.
    gate = read_gate(_access_rules_for(session))
    result = await session.get_element_by_id(
        element_id, id=id, gate=gate, include_html=include_html, max_html_bytes=max_html_bytes)
    logger.info("Tool finished: get_element_by_id")
    return result


@_mcp_tool
@_tool
async def get_elements_by_class_name(class_names: str, id: str,
                                     limit: Limit = 10, offset: Offset = 0,
                                     include_html: IncludeHtml = False,
                                     max_html_bytes: MaxHtmlBytes = 4096) -> dict:
    """document.getElementsByClassName on a tab — space-separated names, element must have ALL. Paginated.

    Caps: `text` is truncated at 2000 chars (`text_length` / `text_truncated` report
    the real size) and cannot be paginated; attribute values at 256 chars
    (`attributes_truncated`). For the full content of a node, pass include_html=True
    with a max_html_bytes large enough to hold it. See docs/dom-reads.md.

    Answers from the tab's cached DOM snapshot. The first read after a navigate, a
    write (click, insert_text, press_key, upload_file), a frame switch or
    invalidate_dom_cache takes the snapshot, and later reads reuse it. That first
    read sees the page as it is when the read runs. browden does not watch the
    page, so what the page changes on its own after the snapshot is taken,
    without changing its URL, is not seen until one of those drops the snapshot
    again; invalidate_dom_cache does it without touching the page. Once a
    snapshot is an hour old, the next read reloads the tab to retake it and
    reports reloaded=true.
    """
    logger.info(f"Tool called: get_elements_by_class_name (class_names={class_names!r}, id={id!r})")
    session = _store.route(id)
    # H2: the session gates the tab's live URL in the same driver hold as the read.
    gate = read_gate(_access_rules_for(session))
    result = await session.get_elements_by_class_name(
        class_names, id=id, gate=gate, limit=limit, offset=offset,
        include_html=include_html, max_html_bytes=max_html_bytes)
    logger.info("Tool finished: get_elements_by_class_name")
    return result


@_mcp_tool
@_tool
async def query_selector(css_selector: str, id: str,
                         include_html: IncludeHtml = False,
                         max_html_bytes: MaxHtmlBytes = 4096) -> dict:
    """document.querySelector on a tab — one element node, or found=false if no match. Invalid CSS → error.

    Caps: `text` is truncated at 2000 chars (`text_length` / `text_truncated` report
    the real size) and cannot be paginated; attribute values at 256 chars
    (`attributes_truncated`). For the full content of a node, pass include_html=True
    with a max_html_bytes large enough to hold it. See docs/dom-reads.md.

    Answers from the tab's cached DOM snapshot. The first read after a navigate, a
    write (click, insert_text, press_key, upload_file), a frame switch or
    invalidate_dom_cache takes the snapshot, and later reads reuse it. That first
    read sees the page as it is when the read runs. browden does not watch the
    page, so what the page changes on its own after the snapshot is taken,
    without changing its URL, is not seen until one of those drops the snapshot
    again; invalidate_dom_cache does it without touching the page. Once a
    snapshot is an hour old, the next read reloads the tab to retake it and
    reports reloaded=true.
    """
    logger.info(f"Tool called: query_selector (css_selector={css_selector!r}, id={id!r})")
    session = _store.route(id)
    # H2: the session gates the tab's live URL in the same driver hold as the read.
    gate = read_gate(_access_rules_for(session))
    result = await session.query_selector(
        css_selector, id=id, gate=gate, include_html=include_html, max_html_bytes=max_html_bytes)
    logger.info("Tool finished: query_selector")
    return result


@_mcp_tool
@_tool
async def query_selector_all(css_selector: str, id: str,
                             limit: Limit = 10, offset: Offset = 0,
                             include_html: IncludeHtml = False,
                             max_html_bytes: MaxHtmlBytes = 4096) -> dict:
    """document.querySelectorAll on a tab — paginated list of element nodes. Invalid CSS → error.

    Caps: `text` is truncated at 2000 chars (`text_length` / `text_truncated` report
    the real size) and cannot be paginated; attribute values at 256 chars
    (`attributes_truncated`). For the full content of a node, pass include_html=True
    with a max_html_bytes large enough to hold it. See docs/dom-reads.md.

    Answers from the tab's cached DOM snapshot. The first read after a navigate, a
    write (click, insert_text, press_key, upload_file), a frame switch or
    invalidate_dom_cache takes the snapshot, and later reads reuse it. That first
    read sees the page as it is when the read runs. browden does not watch the
    page, so what the page changes on its own after the snapshot is taken,
    without changing its URL, is not seen until one of those drops the snapshot
    again; invalidate_dom_cache does it without touching the page. Once a
    snapshot is an hour old, the next read reloads the tab to retake it and
    reports reloaded=true.
    """
    logger.info(f"Tool called: query_selector_all (css_selector={css_selector!r}, id={id!r})")
    session = _store.route(id)
    # H2: the session gates the tab's live URL in the same driver hold as the read.
    gate = read_gate(_access_rules_for(session))
    result = await session.query_selector_all(
        css_selector, id=id, gate=gate, limit=limit, offset=offset,
        include_html=include_html, max_html_bytes=max_html_bytes)
    logger.info("Tool finished: query_selector_all")
    return result


@_mcp_tool
@_tool
async def screenshot(id: str):  # -> dict | Image; unannotated: MCPServer can't schema-ify Image
    """Capture a PNG screenshot of a tab's current viewport.

    Read-only: it grabs live pixels from the rendered page and never mutates it
    or the DOM cache. Returns the image on success, or
    ``{"error": ..., "id": ...}`` if the tab is no longer open.
    """
    logger.info(f"Tool called: screenshot (id={id!r})")
    session = _store.route(id)
    # H2: the session gates the tab's live URL in the same driver hold as the read.
    gate = read_gate(_access_rules_for(session))
    result = await session.screenshot(id=id, gate=gate)
    if isinstance(result, dict):  # tab gone — structured error, not an image
        return result
    logger.info("Tool finished: screenshot")
    return Image(data=result, format="png")


@_mcp_tool
@_tool
async def invalidate_dom_cache(id: str) -> dict:
    """Drop a tab's cached DOM snapshot — the next read re-fetches the live HTML.

    The DOM tools answer from a per-tab cached parse of the page, so a change the
    *page itself* made after that parse (its own JS revealing a panel, an
    infinite-scroll batch landing, a live region updating) is invisible to them.
    This throws that snapshot away and nothing else.

    Not needed after browden's own actions: ``navigate``, the write tools
    (``click``, ``insert_text``, ``press_key``, ``upload_file``) and the frame
    switches drop the snapshot themselves. It is for what the page does on its
    own. That includes a slow reaction to a write: whatever the page renders
    after the first read that follows the write is missed, so to poll for it,
    call this before each read.

    The cheap counterpart to ``force_reload_tab``: no page load, so everything the
    page built up in the live DOM survives — a reload would discard it (and re-run
    every request the page makes). Reach for ``force_reload_tab`` only when you
    actually want the page re-fetched from the server.

    Not gated on the read allowlist: it drives no browser action and returns no
    page content — it only discards server-side state. Reads stay gated where they
    always were, on the tab's live URL at read time, so dropping a stale snapshot
    can't widen what an agent may read. Returns ``{"id": ..., "invalidated": true}``,
    or ``{"error": ..., "id": ...}`` if the tab is no longer open.
    """
    logger.info(f"Tool called: invalidate_dom_cache (id={id!r})")
    session = _store.route(id)
    result = await session.invalidate_dom_cache(id=id)
    logger.info("Tool finished: invalidate_dom_cache")
    return result


@_mcp_tool
@_tool
async def force_reload_tab(id: str) -> dict:
    """Reload the named tab and refresh its cached DOM.

    The snapshot is retaken in this call, as soon as the page has loaded. On a
    page that renders its content with JS after loading, that can be too early:
    call ``invalidate_dom_cache`` once the content has had time to appear, then
    read.
    """
    logger.info(f"Tool called: force_reload_tab (id={id!r})")
    session = _store.route(id)
    # H2: the session gates the live URL before the reload and the landing after
    # it (a reload can 302 off-list too), all in one driver hold.
    result = await session.force_reload_tab(id=id, gate=read_gate(_access_rules_for(session)))
    logger.info("Tool finished: force_reload_tab")
    return result


def _install_sigterm_handler() -> None:
    """Make a SIGTERM unwind the interpreter, so the shutdown hooks actually run.

    The browser teardown that closes every profile's Chrome is an ``atexit``
    hook (``BrowserSessionStore._shutdown``), and atexit does not run when a
    process dies from a signal's default disposition. So ``kill <pid>`` left
    every Chrome the server had launched running, each still holding its
    profile's ``SingletonLock`` and so blocking the next server that wanted that
    profile -- while Ctrl-C cleaned up perfectly, because KeyboardInterrupt
    unwinds and atexit runs on the way out. Measured: SIGTERM killed the server
    in 0.21s (exit -15) with both Chromes surviving; SIGINT exited in 0.57s and
    reaped them. This gives SIGTERM the same ordinary unwind. See issue #183.

    The handler stays deliberately trivial. It runs on the main thread between
    bytecodes, holding whatever locks that thread already held, so it must not
    tear anything down itself -- it raises, and the shutdown the store already
    registered does the work on the way out.

    ``PR_SET_PDEATHSIG`` would also cover SIGKILL but is the wrong tool here:
    Chrome is launched from inside an ``asyncio.to_thread`` worker, and PDEATHSIG
    fires when the *creating thread* exits, so the browser would die as soon as
    that worker was recycled. SIGKILL therefore remains uncovered by design; in
    the deployed unit systemd's ``KillMode=control-group`` is the backstop, since
    every Chrome is a child inside the service cgroup.
    """
    def _exit_on_sigterm(signum, _frame):
        logger.info(f"Received signal {signum}; shutting down")
        raise SystemExit(128 + signum)

    try:
        signal.signal(signal.SIGTERM, _exit_on_sigterm)
    except ValueError:
        # Not the main thread (an embedded/managed host): leave signals alone.
        logger.warning("Could not install a SIGTERM handler; browsers may be "
                       "orphaned if this process is terminated by signal")


def main(argv: list[str] | None = None) -> None:
    """CLI entry point: resolve + load the allowlist, then serve.

    Replaces the module default with a file-watching refresher over the config
    the operator chose, so every tool (the internal consumers of
    ``_refresher.runtime_configuration``) gates against it — and picks up edits live, since
    ``_runtime_configuration_lifespan`` runs the refresher's poller while the server serves.
    """
    global _refresher
    parser = argparse.ArgumentParser(
        prog="browden", description="Browden MCP server")
    parser.add_argument(
        "--allowlist",
        help="Path to the allowlist YAML config (default: $BROWDEN_ALLOWLIST, "
             "then ~/.browden/allowlist.yaml, then the repo sample)")
    args = parser.parse_args(argv)

    path = resolve_allowlist_path(args.allowlist)
    if path is None:
        parser.error("no allowlist config found — run setup/onetime_setup.py or pass --allowlist")
    # BROWDEN_RELOAD_INTERVAL shortens the hot-reload poll tick — the e2e suite
    # sets it so a config edit is picked up in fractions of a second instead of
    # the operator-friendly 10s default.
    interval = float(os.environ.get(
        "BROWDEN_RELOAD_INTERVAL", DEFAULT_RELOAD_INTERVAL_SECONDS))
    try:
        _refresher = RuntimeConfigurationRefresher.from_path(path, interval=interval)
    except ConfigError as e:
        parser.error(str(e))
    logger.info(f"Loaded allowlist config from {path}")

    _install_sigterm_handler()

    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    logger.info(f"MCP Server starting (transport={transport})")
    if transport == "sse":
        mcp.run(
            transport="sse",
            host=os.environ.get("MCP_HOST", DEFAULT_HOST),
            port=int(os.environ.get("MCP_PORT", DEFAULT_PORT)),
        )
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
