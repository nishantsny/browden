# Session reclaim

**Status:** planned · **Issue:** #233 · **Applies to:** `close_tab`, the idle
reaper's sweep, `new_blank_tab`'s at-the-cap reclaims (tab cap and session
cap), and the session store · **Master plan:** [../README.md](../README.md) ·
**Related plans:** #236 (adds one post-shutdown storage-sweep call inside
`_retire_in_hold`, see
[236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)) and #234
(the benchmark re-run that measures this fix, see
[234-perf-benchmark-teardown.md](../design/234-perf-benchmark-teardown.md)).
Merge order: #234 PR 1 before PR 2 here (so its pre-fix baseline run exists),
PR 2 here before #236's end-of-session hook (#236 PR 4), and all of this plan
before #234's re-run (#234 PR 3). Because every profile can now be idle-retired
(decision below), #236's post-session sweep also runs when the reaper retires a
configured profile, not only on an explicit `close_tab`.

## Context

A **session** is one profile's Chrome: a `BrowserSessionManager` holding one
`SeleniumChromeBackend`, kept in `BrowserSessionStore._sessions` under the
profile's digest (`browser_session_store.py:46`, `:95-110`). It costs a Chrome
process tree, a chromedriver, and about two server FDs (the chromedriver socket
plus pooled connections).

Three things bound how many there are, and all three act on tabs or on the
store, never on a session as a whole:

- **`infra.max_browser_sessions`** (default 10, `runtime_configuration.py:18`).
  `get_or_create_session` raises `RuntimeError` once `len(self._sessions)`
  reaches it (`browser_session_store.py:99-100`), and `new_blank_tab` folds that
  into an error envelope (`server.py:400-401`). Nothing ever removes an entry
  from `_sessions` except process exit (`_shutdown`, `:112-128`).
- **`infra.max_tabs_per_session`** (default 20), judged on the live window count
  inside `new_blank_tab`'s hold, with one sweep-and-retry when it is hit
  (`browser_session_manager.py:310-362`).
- **The idle reaper.** Every `infra.reap_interval_seconds` (default 7200 s) the
  tick runs `_sweep_idle_locked` → `sweep_idle` (`:610-662`), which closes tabs
  untouched for `IDLE_TTL_SECONDS` (3600 s, `:61`).

The backend refuses to close a session's only window
(`backend.py:1017-1018`), because closing it would make Chrome quit, and the
next `_drv()` health check (`backend.py:760-784`) would then relaunch a fresh
browser under the caller.

## Problem

**A session, once opened, lives until the server exits.** Two paths make that
so, and a third keeps the store from noticing:

1. **`close_tab` refuses the last tab.** `BrowserSessionManager.close_tab`
   (`browser_session_manager.py:401-404`) runs `_close_in_hold` (`:386-399`),
   which lets the backend's `ValueError("Cannot close the last tab")`
   (`backend.py:1017-1018`) escape. `_mcp_tool` turns it into a `ToolError`
   (`server.py:247-270`). The agent has no tool that ends a session.

2. **The reaper swallows the last-tab refusal and forgets the handle.** In
   `sweep_idle` (`browser_session_manager.py:654-662`) every exception from
   `backend.close_tab` is logged at debug ("last-tab guard (ValueError),
   already-closed, dead session — all fine") and the handle is then
   unconditionally `invalidate`d and `forget`-ed. So the last idle tab stays
   open in Chrome, but nothing tracks it. On every later tick it is in
   `list_handles` (so reconcile, `:645-653`, keeps nothing to drop) and not in
   the registry (so `idle_pages` never offers it again). The session is now
   permanently non-empty and permanently unreclaimable.

3. **No sweep frees a session slot.** The at-the-cap reclaim in `new_blank_tab`
   (`:354-362`) handles the *tab* cap only. The *session* cap is raised by the
   store before any session is touched (`browser_session_store.py:99-100`), and
   there is no reclaim on that path at all. (The issue says the session-cap
   path "sweeps tabs"; it does not — it refuses outright.)

Two further leaks of the same shape turned up while reading the code:

4. **The reaper relaunches a stopped Chrome.** `sweep_idle` starts with
   `self._backend.list_handles()` (`:646`), which is `self._drv().window_handles`
   (`backend.py:922-930`), and `_drv()` launches Chrome whenever the session is
   not alive (`backend.py:762-784`). So a session whose Chrome crashed, or was
   stopped by the Chrome-update check (`_restart_if_chrome_updated_locked`,
   `:706-712`), gets a brand-new browser on the next tick, with no tab tracked
   in it. That browser's launch window is never adopted (nothing calls
   `new_blank_tab`) and never tracked, so it is never reaped either.

5. **An incognito-first session strands its launch window.** A launch always
   opens one window (`backend.py:775-779` records it as `_unclaimed_window`). A
   plain blank tab adopts it (`_claim_launch_window`, `:936-968`); an incognito
   one cannot (`:984-1004`). Open one incognito tab in a fresh profile and close
   it: the close succeeds (two windows), and the session is left holding only
   the untracked launch window — the same state as (2).

### Failure modes

- **Unbounded resource growth across throwaway profiles.** Each distinct
  `profile_dir` (e.g. `/tmp/<probe>`) costs a Chrome and ~2 FDs forever. The
  live repro in #233: baseline 27 FDs / 3 chromedriver conns / 6 children →
  after `new_blank_tab(profile_dir="/tmp/fd-probe")` 29 / 4 / 8 → after
  `close_tab` on that id, unchanged.
- **The session cap wedges permanently.** After `max_browser_sessions` distinct
  profiles have ever been used, every `new_blank_tab` on an unseen profile fails
  with `Cannot start a new browser session (limit of N reached)` until restart.
- **The only remedy is a service restart**, which kills every other session's
  tabs and session-cookie logins.
- **`list_profiles` keeps advertising dead throwaway profiles** as `"runtime"`
  entries (`server.py:339`), since it lists every store entry.

## Options considered

| Option | What it does | Why / why not |
|---|---|---|
| **A. `close_tab` on the last tab ends the session** (issue fix 1) | Quit the driver, drop the session from the store, say so in the result | Gives the agent an explicit, immediate way out — the only fix for a probe profile that the agent knows it is done with. Alone, it does nothing for sessions the agent simply abandons, which is the common case. |
| **B. The reaper ends a session whose last tab is idle** (issue fix 2) | Replace the swallowed `ValueError` with "retire the session" | Fixes abandonment. Alone, still leaves no agent-side way to release a session, and still leaks via (4) and (5). |
| **C. Let the backend close the last window** and let Chrome quit | Drop the guard at `backend.py:1017` | The very next driver call (`_drv()`) relaunches Chrome under whatever request comes next, so the session is not ended, it is restarted — and the relaunch happens inside another request's hold. Moves the bug, doesn't fix it. |
| **D. Session-level idle TTL** | Retire any session with no tool activity for `IDLE_TTL_SECONDS`, regardless of what windows it has | Simplest rule and catches (4)/(5) too. But it closes windows browden never opened: on the default profile Chrome is visible (`_headless_enabled`, `backend.py:153-160`), and a human's own windows there would be killed after an hour of agent silence. Today the reaper only ever closes windows the agent touched. The guard in "What counts as nothing left worth keeping" makes this concern moot for A+B: a window browden never opened blocks retirement. |
| **G. Chrome's own session restore** (`session.restore_on_startup = 1`, "Continue where you left off") to keep session cookies | Write the pref into `Default/Preferences` before every launch | Measured (below): it does keep a session cookie across a SIGTERM exit and a relaunch. Rejected as the mechanism for three reasons. In a headful Chrome it also reopens the previous tabs, which is what the setting is for. Those pages would load before any browden gate ran, and they would be untracked windows that block every later retirement. It also overwrites a setting on the human's own default profile. |
| **H. browden snapshots and restores cookies itself** over the browser-level CDP socket | `Storage.getCookies` in the retiring hold, `Storage.setCookies` on the next launch before any tab is handed out | Chosen. It works the same headful and headless, reopens nothing, and leaves the profile's settings alone. Details are in "Cookies across a retirement". |
| **E. Stop the browser but keep the manager in the store** (reuse `_stop_browser_if_locked`, `:762-779`) | Same as the Chrome-update restart | Frees the Chrome, not the store slot, so the session cap stays wedged. Worse, any request queued on the manager — or the very next reaper tick, per (4) — relaunches Chrome through `_drv()`. |
| **F. A new `end_session` tool** | Explicit, separate from `close_tab` | More surface for the same effect as A; and "close the last tab but keep the browser" has no meaning the agent can use, since the next `new_blank_tab` adopts or opens a window anyway. |

**A + B are both needed**, and both must also cover (3), (4) and (5); that is
the recommendation below, together with H for cookies. D is rejected for the
human-window reason. Its one advantage, catching untracked windows, is recovered
narrowly by treating the backend's *unclaimed launch window* as nobody's, but
only while that window is still blank.

**Decision (user, 2026-12-12): every profile may be idle-retired**, including
the default profile and the ones configured under `profiles:`, provided no
cookies are lost. This plan used to exempt all but runtime profiles. That rule
is dropped. The guarantee that no cookies are lost comes from H, plus the
clean-shutdown facts measured below.

## Recommended design

One new session-level primitive, **retire**, used by three triggers.

### The primitive: `BrowserSessionManager` retirement

- **`_retire_in_hold()`** — runs off the loop, inside the caller's driver hold:
  `self._backend.shutdown()` (the existing `_teardown`, `backend.py:691-726`:
  quit the driver, terminate Chrome, clear incognito/launch-window state).
  `self._retired = True` is set on the loop *before* this starts, and the
  teardown runs as a task the manager owns. See "Cancellation" below. #236 adds
  one call here, `self._backend.sweep_storage()` right after `shutdown()` and
  still inside the hold, so it finishes before the eviction below; that call and
  the method are #236's
  ([236-profile-storage-sweep.md](../design/236-profile-storage-sweep.md)), not
  planned here.
- **`_finish_retirement()`** — runs on the loop thread right after the hold
  (no `await` in between, so it is atomic w.r.t. other coroutines): drop every
  tracked handle (`_drop`, as `_forget_tabs_of_replaced_browser` does,
  `:372-384`), cancel the reaper task unless it is the current task, and call
  the store's eviction callback.
- **A retired manager never drives again.** `_driver_lock` (`:150-177`), after
  acquiring, checks `self._retired` and raises a new **`SessionEndedError`**.
  This matters because requests that already passed `store.route()` may be
  queued on the lock; without the check, the first of them would hit
  `_drv()` and relaunch Chrome on the same profile dir — and if a *new* manager
  for that profile has been created meanwhile, two Chromes would fight over one
  `SingletonLock`. It also honours the interface contract that a backend "must
  not be driven again" after `shutdown` (`interface.py:166-174`), which today
  nothing enforces.
- **The store evicts.** `BrowserSessionStore.get_or_create_session` passes the
  new manager an `on_retired` callback bound to `(digest, session)`; `_evict`
  removes `_sessions[digest]` only if it is still that same object. The digest
  memo (`_digests`) is kept, so the profile gets the same namespace next time;
  old ids then route to the new session and get the ordinary tab-gone envelope
  (window handles are not reused across launches), and ids routed after
  eviction but before a new session get `UnknownTabError`'s envelope
  (`browser_session_store.py:31-39`), which already says "call new_blank_tab".
- **`SessionEndedError` reaches the agent as an envelope**: `_tool`
  (`server.py:225-246`) maps it to `tab_gone_envelope(id)` — from the agent's
  side the tab is gone, and the message already says what to do.

### Cancellation: a retirement must finish without its requester

**The gap (found in cross-check).** As sketched above, `_retire_in_hold` runs
through `_run_driver` (`:179-182`), which is `async with self._driver_lock():
return await asyncio.to_thread(fn)`. If the `close_tab` request is cancelled
(the MCP client gives up, the connection drops) while that thread runs,
`CancelledError` is raised at the `await`. The thread is not cancelled; it
finishes `shutdown()` and sets `_retired = True`. But the coroutine that would
have called `_finish_retirement` is gone. The manager is now retired yet still
in `_sessions`. Every later request on that profile gets `SessionEndedError`
from `_driver_lock`, and the server's re-resolve in `new_blank_tab` gets the
same dead manager back from `get_or_create_session` (`browser_session_store.py:97`).
The profile is stuck until the server restarts. The sweep has the same exposure
if the reaper task is cancelled mid-retirement.

There is a second, smaller problem in the same window. `async with` releases the
lock as the `CancelledError` unwinds (`:174-177`), while the thread is still
inside `shutdown()`. If the flag is set only *after* `shutdown()`, a waiter can
acquire the lock, see `_retired == False`, and drive the backend under a
teardown that is still running. `_drv()` would then relaunch Chrome.

**Fix.** The retirement belongs to the manager, not to the request that
triggered it:

1. **Set the flag on the loop before any teardown starts.** The hold that
   decides to retire (the `close_tab` decision, or the sweep's verdict) does
   only reads in its thread. If it is cancelled there, nothing has changed: the
   tab is still open and the session is not retired, which is a consistent
   state. Once the decision is back on the loop, still inside the hold, set
   `self._retired = True` synchronously. From then on every waiter that gets the
   lock refuses, whether or not teardown has finished.
2. **Run the teardown as a task the manager owns.**
   `self._retirement = asyncio.ensure_future(asyncio.to_thread(self._retire_in_hold))`,
   with `self._retirement.add_done_callback(lambda _: self._finish_retirement())`.
   The requester awaits `asyncio.shield(self._retirement)` while it still holds
   the lock. Cancelling the requester then cancels only its wait. The task runs
   to completion, and its done-callback runs `_finish_retirement` on the loop
   thread whatever happened to the requester. The callback still fires if
   `shutdown()` raised: the error is logged, and eviction goes ahead anyway,
   because a half-torn-down backend must not be reused either.
3. **`_finish_retirement` is idempotent.** It runs once, guarded by a
   `_finished` flag. `_evict` is already identity-guarded. Draining the registry
   twice is a no-op.
4. **The store never hands out a retired manager.** `BrowserSessionManager`
   exposes `retired` (a property) and `async wait_retired()` (awaits
   `asyncio.shield(self._retirement)`). Every store lookup checks the flag:
   - `get_or_create_session`: if the manager found for the digest is retired
     but its retirement is still running, it raises `SessionEndedError(session)`.
     If the retirement is done, the callback has already evicted it, but as a
     backstop the store evicts it right there and builds a fresh one.
   - `route`: a retired manager counts as absent and gives `UnknownTabError`.
   - `sessions`: retired managers are filtered out, so `list_tabs`, the config
     converge push and the session-cap reclaim never wait on one.

   Server `new_blank_tab` catches `SessionEndedError`, awaits
   `session.wait_retired()`, and only then re-resolves. The wait is bounded by
   `_terminate`'s 10 s plus the lock timeout. A fresh Chrome is therefore never
   launched on the profile while the old one may still hold its `SingletonLock`.

**Why here and not elsewhere.** Lazy finishing in `_driver_lock` alone fails
for the bug's own case: the next request is a `new_blank_tab`, and the store
answers it before any lock is taken. The reaper alone is up to
`reap_interval_seconds` (2 h) late. The done-callback is the only place that runs
exactly once, as soon as the teardown ends, whoever was cancelled. The store
checks are a backstop that costs one attribute read.

Out of scope: `_run_driver` releasing the lock on cancel while its thread is
still driving affects every tool, not only retirement. Today the next waiter
can interleave with a cancelled request's thread. That is a separate issue to
file, not part of this fix.

### What counts as "nothing left worth keeping"

A session is retirable when every live window is either

- a tracked tab that is being closed (close path) or is idle past
  `IDLE_TTL_SECONDS` (sweep path), or
- the backend's **unclaimed launch window**: a window the launch opened that no
  id names (`has_unclaimed_window`, `backend.py:932-934`), and that **still
  shows an unused URL** (`_UNUSED_WINDOW_URLS`, `backend.py:146`).

**The human-window guard.** Any *other* untracked window blocks retirement. On
the default profile Chrome is visible, so in practice this means a window a
human opened. The guard also covers the launch window once the human has
navigated it: `_unclaimed_window` is only cleared when a tab adopts it or it
closes (`backend.py:922-930`, `:936-968`), so a human browsing in it would
otherwise still count as "nobody's". This guard is what lets every profile,
including the visible default one, be idle-retired. browden only ever ends a
Chrome in which every window is one the agent opened and left idle, or one that
nobody has used. That is option D's concern (killing a human's windows) closed
by construction, not by exempting profiles.

The backend needs one more fact for this: *which* handle is the unclaimed one,
and whether it is still unused. Add
`WebNavigatorBackend.unused_launch_window() -> str | None`. It returns the
unclaimed handle only if that window still exists and its URL is in
`_UNUSED_WINDOW_URLS`. It drives (one switch and a URL read, the same steps as
`_claim_launch_window`), so it runs inside the retirement hold, and it is
classified as lifecycle in `test/unit/mcp/test_gated_page_guard.py:24`. It
returns no page content.

### Trigger 1: `close_tab` ends the session when nothing else is left

- Backend: the last-window guard raises a typed **`LastTabError(ValueError)`**
  (new, in `web_navigator/interface.py` next to `TabNotFoundError`) instead of a
  bare `ValueError`. Still a `ValueError` so nothing that catches the old type
  breaks; but the session layer stops catching "any exception" to mean "last
  tab".
- Session: `close_tab(id)` runs one hold that (a) lists handles, (b) if the
  live set minus `{handle, unclaimed}` is empty, retires; otherwise
  (c) `_close_in_hold` as today. Deciding from the live set rather than waiting
  for `LastTabError` also covers (5): closing the only agent tab next to an
  unclaimed launch window retires instead of stranding it. `LastTabError` is
  still caught as the backstop for the window count changing in between (it
  cannot inside one hold, but the human can close a window at any time).
- Return value: `close_tab` returns `{"closed": id, "session_ended": bool,
  "profile_dir": ...}` — `session_ended` always present, like `relaunched` on
  `new_blank_tab` (`:366-370`). The tool docstring says that a later
  `new_blank_tab` on that profile starts a fresh Chrome with the profile's
  cookies intact, both persistent and session cookies (see "Cookies across a
  retirement"). Only the incognito context's cookies are gone, as they are
  whenever its last tab closes.

### Trigger 2: the sweep retires instead of forgetting

`sweep_idle` changes in three ways:

1. **Never relaunch.** First ask `self._backend.is_running()` (which never
   launches, `backend.py:750-758`). If Chrome is not running, every tracked
   handle names a dead window: drop them all, and retire if this session is
   idle-retirable (below). This closes leak (4).
2. **Forget only what is really closed.** A handle is dropped only when
   `close_tab` succeeded or raised `TabNotFoundError`. Any other error keeps it
   tracked so the next tick retries it — which is what the comment at `:659`
   assumed was happening.
3. **Retire when only idle tabs and the launch window remain.** After closing
   the idle tabs it can, if the live set minus the idle handles minus the
   unclaimed window is empty, retire. The common case is exactly the bug:
   one idle tab, `LastTabError` → retire.

Two implementation constraints, both from code as it is:

- **`shutdown` must run off the loop.** `_sweep_idle_locked` calls `sweep_idle`
  *synchronously on the loop thread* (`:621-623`; the docstring at `:632-634`
  accepts that because `list_handles`/`close_tab` are quick). `shutdown` is not:
  `_terminate` waits up to 10 s for Chrome to exit (`backend.py:485-496`). So
  the sweep returns a "retire" verdict and `_sweep_idle_locked` runs
  `_retire_in_hold` via `asyncio.to_thread` while still holding the lock, then
  `_finish_retirement` on the loop.
- **The reaper must stop itself cleanly.** When the retirement is triggered by
  the reaper's own tick, `_finish_retirement` must not `cancel()` the running
  task; `_reaper_loop` (`:690-704`) instead checks `self._retired` after each
  step and returns.

**Which sessions the sweep may retire: all of them, by default.** Per the
user's decision, the default profile, configured profiles and runtime profiles
are treated alike. What makes that safe is two guards, not an exemption list:

- the human-window guard above, which keeps a visible Chrome that a human is
  using from being retired;
- the cookie guarantee below, which ensures a retirement and relaunch keeps
  every cookie the profile had.

The session still takes a live getter, `idle_retirable: Callable[[], bool]`,
passed through the store exactly like `software_webgl`
(`browser_session_store.py:68-110`), so an allowlist edit lands on the next
tick. It now returns True unless the profile opts out.

**Per-profile opt-out: `profiles.<dir>.idle_retire: false` (default true).**
It is kept, because cookies are not the only state a relaunch discards. A
retirement also loses:

- `sessionStorage` and in-memory JS state. These are per tab, and the tabs were
  idle for an hour, so this is usually moot.
- HTTP auth and client-certificate choices cached for the browser's lifetime.
- Anything a site keeps only in a live page.

An operator who knows a profile depends on any of these needs a way to say so
without a code change. It is also the escape hatch if the cookie restore ever
misbehaves for one profile. It costs one optional boolean in
`schema._check_profiles` (`schema.py:417`). The default profile can use it by
being named under `profiles:` by its path, as `list_profiles` already allows.
`close_tab` (trigger 1) retires any profile regardless, because the agent asked
for it explicitly. For an opted-out profile the sweep keeps today's behaviour
for the last tab, **but keeps it tracked** instead of forgetting it.

### Trigger 3: the at-the-cap reclaims can free a session slot

- **Session cap.** The store raises a typed `_AtSessionCap` (a `RuntimeError`
  subclass, so the existing envelope path still works if nothing catches it)
  instead of a bare `RuntimeError`. Server `new_blank_tab` catches it once, runs
  `await _store.reclaim_idle_sessions()` — `asyncio.gather` of every session's
  `_sweep_idle_locked()` with `return_exceptions=True`, each best-effort under
  its own lock timeout, exactly as `_converge_sessions_to_reloaded_config`
  fans out (`server.py:71-78`) — and retries `get_or_create_session` once. The
  final error keeps today's wording, which now honestly means "every session
  is in use", mirroring what the tab-cap reclaim did for tabs (`:299-305`).
- **Tab cap.** Unchanged in shape. One new outcome: with `max_tabs_per_session:
  1` and one idle tab, the reclaim sweep now retires the session (today it
  forgets the tab and the retry fails the cap forever). `attempt()` then raises
  `SessionEndedError`; server `new_blank_tab` catches that, re-resolves the
  session from the store (creating a fresh one) and retries once. For a profile
  with `idle_retire: false`, or one with a human window open, the sweep does not
  retire, so this case stays at the cap as today. See open questions.

### Cookies across a retirement

The user's one condition for idle-retiring every profile is that no cookies
are lost. Here is what the code does today, what was measured, and what this
plan adds.

**How browden launches and stops Chrome (code).**
- Launch: `_chrome_args` (`backend.py:370-439`) passes `--user-data-dir`,
  `--remote-debugging-port`, `--remote-allow-origins`, `--no-first-run` and
  `--no-default-browser-check`. It adds `--password-store=basic` only when no
  secret service is reachable, and the headless/no-sandbox flags only when
  their env vars are set.
- No prefs are written. Nothing in `browden/` touches `Preferences`,
  `Local State`, `exit_type` or `session.restore_on_startup`. So Chrome's
  default startup applies: open the new-tab page, and do **not** restore the
  previous session.
- Stop: `shutdown()` → `_teardown` (`backend.py:691-726`). It calls
  `self._driver.quit()` (`:710`), then `_terminate(self._chrome_proc)` (`:714`).
  `_terminate` (`:485-496`) sends **SIGTERM** (`proc.terminate()`, `:490`),
  waits **10 s** (`proc.wait(timeout=10)`, `:492`), and only then sends
  **SIGKILL** (`proc.kill()`, `:494`).

**Measured** (2026-12-12, Chrome 159.0.8154.58, `--headless=new`, through
`SeleniumChromeBackend` itself). A local page set `persist=1; Max-Age=86400`
and the session cookie `sess=1`. `shutdown()` ran immediately afterwards, then
the profile was relaunched. The probes are committed as
[`scripts/builder/probes/cookie_probe.py`](../../../../scripts/builder/probes/cookie_probe.py)
and [`quit_probe.py`](../../../../scripts/builder/probes/quit_probe.py); see
their [README](../../../../scripts/builder/probes/README.md) to re-run them:

| step | result |
|---|---|
| `driver.quit()` alone | Chrome **keeps running**. Selenium is only attached over `debuggerAddress`, as the comment in `_teardown` says. So `quit()` is not a graceful shutdown, and SIGTERM is what ends Chrome. |
| SIGTERM | Chrome exits **cleanly**: return code 0 within 0.03–0.10 s, far inside the 10 s wait, so SIGKILL never fires. `Default/Preferences` records `profile.exit_type = "SessionEnded"`. |
| `Default/Cookies` after exit | Contains both `persist` (`is_persistent=1`) and `sess` (`is_persistent=0`). A persistent cookie set under a second before SIGTERM was already on disk, so the exit flushes the cookie store. |
| relaunch, default prefs | `persist` is present, **`sess` is gone**. At startup Chrome deletes non-persistent cookies when it is not restoring a session. |
| relaunch with `session.restore_on_startup = 1` written first | Both are present. (Headless did not reopen the old tab. Headful restore does, which is option G's problem.) |

So **persistent cookies are safe** on the normal path: SIGTERM is a clean exit
and the flush happens. **Session cookies are lost** on a plain relaunch. Two
gaps remain, and this plan closes both:

1. **Session cookies.** Closed by H. The hold that decides to retire (before
   `_retired` is set, see "Cancellation") also calls the backend's new
   `export_cookies()`. That is `Storage.getCookies` with no `browserContextId`,
   over the browser-level CDP socket `cdp.py` already opens for incognito. It
   returns every cookie in the profile's default context, including partitioned
   ones with their `partitionKey`. The snapshot goes to the **store**, keyed by
   the profile's digest, so it outlives the evicted manager. It is held in
   memory only and never logged; the log records a count. The next manager for
   that digest receives it, and the backend applies it in `_drv()` right after
   attaching and before `_unclaimed_window` can be handed out, using
   `Storage.setCookies`. So no tab in the new browser ever exists without the
   cookies. Cookies that expired in the meantime are filtered out first. If
   the batch call fails, the cookies are set one by one and any that are
   rejected are logged by name and domain, never by value. The jar is cleared
   only once it has been applied.
   - What gets restored: **session cookies always.** Persistent cookies are
     restored only when the exit was not clean (`_terminate` had to SIGKILL; it
     will report that, see below). After a clean exit they are already on disk,
     and re-setting them from the snapshot could overwrite a value a page wrote
     in the last milliseconds.
   - If the snapshot fails (the browser is wedged and CDP doesn't answer), the
     **idle** retirement is abandoned for this tick and the session is kept and
     tracked, so cookies are never traded for a reclaim. On `close_tab` the tab
     is left open and the tool returns an error saying the session was kept
     because its cookies could not be saved.
2. **The SIGKILL fallback** (the #236 agent's concern). It is real but narrow.
   SIGKILL happens only if Chrome ignores SIGTERM for 10 s, and then the cookie
   store's unflushed writes are lost. The snapshot from (1) already holds every
   cookie as of the retiring hold, so `_terminate` will return whether it had to
   kill, and a kill marks the jar to restore persistent cookies too. The
   suggestion to shut down through CDP `Browser.close` first is **not adopted**:
   - SIGTERM is already a graceful shutdown here (measured: clean exit, flushed
     DB, `exit_type` `SessionEnded`), and `driver.quit()` does not end Chrome at
     all.
   - A Chrome that ignores SIGTERM for 10 s is unlikely to service a CDP
     `Browser.close` either.
   - The snapshot covers that case regardless of why Chrome hung.

   What is adopted: a warning log line and a counter when SIGKILL fires. If that
   ever shows up in production, `Browser.close` is the next lever. The e2e test
   `test_cookies_survive_idle_retirement_and_relaunch` (see the
   [test plan](../test-plans/233-session-reclaim.md)) sets a cookie immediately
   before retirement and requires it after the relaunch, so a regression in
   either the flush or the restore fails CI.

**What can still be lost (the honest residue).**
- Cookies a page's own JS or in-flight network writes in the milliseconds
  between the snapshot and SIGTERM. The snapshot and the shutdown are in one
  hold, so no browden request runs in between. Persistent ones are still
  flushed by the clean exit; only a *session* cookie set in that window is
  lost.
- Session cookies if the **server process** exits between the retirement and
  the relaunch, because the jar is in memory. That is no regression: a server
  restart today ends every Chrome and loses their session cookies anyway.
- Incognito cookies. Deliberately: an incognito context is discarded with its
  last tab today, and a retirement does the same.
- A browser that **crashed** or was stopped by the Chrome-update or WebGL
  restart was not snapshotted. Those paths lose session cookies today, and this
  plan does not change them.

**Verdict on session cookies:** with H they survive an idle retirement and
relaunch within the same server process. The only exception is a session cookie
written in the sub-second window between the snapshot and Chrome's exit. Without
H, Chrome's defaults (no restore) drop every session cookie at relaunch.

### What does not change

- **`list_tabs` H2** (`:233-267`): an off-list *last* tab is still left open and
  unlisted rather than retiring the session from inside a listing. A read-only
  tool killing a (possibly human-visible) browser is the wrong side effect, and
  the reaper or `close_tab` will retire it later. The `except Exception` at
  `:253` narrows to `LastTabError`.
- **The Chrome-update and WebGL restarts** (`_stop_browser_if_locked`,
  `:762-779`) keep the manager in the store: those browsers are wanted. With the
  sweep no longer relaunching (change 1), such a session stays down until a
  tool uses it, and, unless it opted out, is retired by the next tick. A browser
  stopped that way was not snapshotted, so the cookie guarantee for it is
  Chrome's own clean exit, which is the same as today (see "What can still be
  lost" above).
- **`close()` / `_shutdown` at exit** — a retired manager's backend is already
  down, and `shutdown` is idempotent (`interface.py:166-174`).

## Implementation steps

1. **`browden/web_navigator/interface.py`**
   - Add `LastTabError(ValueError)`.
   - Add the abstract methods `unused_launch_window()`, `export_cookies()` and
     `restore_cookies_on_launch(cookies, include_persistent)`.
   - `shutdown()` now returns `bool` (True when Chrome exited without SIGKILL).
   - Update `close_tab`'s docstring to say it raises `LastTabError` if it is the
     last window.
2. **`browden/web_navigator/selenium_chrome/backend.py`**
   - `close_tab` (`:1006-1030`) raises `LastTabError`.
   - Add `unused_launch_window()`, which checks the unclaimed handle still
     exists and shows a URL in `_UNUSED_WINDOW_URLS`.
   - `_terminate` (`:485-496`) returns whether it had to SIGKILL, and logs a
     warning plus a counter when it does. `_teardown` and `shutdown` pass that
     result through.
   - `export_cookies()` and `restore_cookies_on_launch()`. The restore runs in
     `_drv()` (`:760-784`) right after attach, before `_unclaimed_window` is
     recorded as adoptable. It filters out expired cookies first, and clears
     the pending jar only once the cookies have been applied.
2a. **`browden/web_navigator/selenium_chrome/cdp.py`**: add `get_cookies(port)`
   and `set_cookies(port, cookies)` (`Storage.getCookies` / `Storage.setCookies`
   with no `browserContextId`, i.e. the default context). Use the same `_Socket`
   as `create_browser_context` (`:89`).
2b. **`browden/configs/loader/schema.py`** (`_check_profiles`, `:417`) and
   `runtime_configuration.py`: accept an optional boolean
   `profiles.<dir>.idle_retire` (default true), and expose
   `idle_retire_for(profile_dir)`.
3. **`browden/mcp/validator/errors.py`** — add `SessionEndedError` (not a
   `RuntimeError` subclass, so `new_blank_tab`'s `except RuntimeError` cannot
   swallow it before the retry).
4. **`browden/mcp/session_management/browser_session_manager.py`**
   - constructor: `on_retired: Callable[[], None]`, `idle_retirable:
     Callable[[], bool]`, `self._retired = False`;
   - `_driver_lock`: raise `SessionEndedError` once retired (release first);
   - `_retire_in_hold`, idempotent `_finish_retirement`, a `_begin_retirement`
     that sets `_retired` on the loop and starts the owned `_retirement` task
     with `_finish_retirement` as its done-callback, the `retired` property and
     `wait_retired()`;
   - `close_tab`: decide close-vs-retire in one hold. The deciding hold also
     takes the cookie snapshot; if the snapshot fails, the tab is kept and an
     error is returned. Return `{"session_ended": ...}` for the server to merge;
   - the constructor also takes `save_cookie_jar: Callable[[list, bool], None]`
     (store-provided). `_begin_retirement` hands the snapshot to it before
     `_retired` is set. The SIGKILL flag from `shutdown()` later upgrades the
     jar to "restore persistent too";
   - `sweep_idle`: `is_running` first; forget only on success/`TabNotFoundError`;
     return a retire verdict; `_sweep_idle_locked` acts on it off-loop;
   - `_reaper_loop`: exit when retired;
   - `list_tabs`: narrow the close `except` to `LastTabError` (+ the rest logged);
   - module docstring: sessions now end; describe the three triggers.
5. **`browden/mcp/session_management/browser_session_store.py`** — pass
   `on_retired` / `idle_retirable` / `save_cookie_jar` into new managers;
   `_evict(digest, session)`; `_AtSessionCap`; `async reclaim_idle_sessions()`.
   Add `_cookie_jars: dict[digest, CookieJar]`, which outlives eviction. A new
   manager's backend gets `restore_cookies_on_launch(...)` from it before its
   first drive.
6. **`browden/mcp/server.py`**
   - `new_blank_tab` (`:348-404`): catch `_AtSessionCap` → reclaim → retry once;
     catch `SessionEndedError` → re-resolve → retry once; pass
     `idle_retirable=lambda: _refresher.runtime_configuration.idle_retire_for(<profile>)`
     (True unless the profile opts out);
   - `close_tab` (`:405-413`): return `{"closed": id, "session_ended": ..., "profile_dir": ...}`;
     the docstring says cookies are kept across the restart;
   - `_tool`: map `SessionEndedError` to `tab_gone_envelope(id)`.
7. **Docs** — `README.md` tool table / `close_tab` description; a CHANGELOG
   `[Unreleased]` entry (Fixed: sessions are reclaimed; Changed: `close_tab` on
   the last tab ends the session and reports `session_ended`); flip this doc to
   **implemented** with a short "Invariants" section (listed in
   [PR 4](../prs/233-pr4-session-cap-reclaim.md)).

## Risks / open questions

1. **Decided (user, 2026-12-12): every profile is idle-retirable, provided no
   cookies are lost.** This replaces the earlier runtime-only recommendation.
   It widens #236. Its `storage_sweep` is configured on `profiles:` entries, so
   its post-session sweep (#236 PR 4) now also runs when the reaper retires a
   configured profile after an hour of agent idleness. Before this change it
   ran only on an explicit `close_tab`. #236's sweep guards every cookie, login
   and session-restore path itself (3f247d5). The shutdown-side guarantee it
   relies on is the "Cookies across a retirement" section here.
2. **The default profile's Chrome can now restart mid-day.** After an hour with
   no agent activity and no human window open, the reaper retires it, and the
   visible Chrome window **disappears**. The next agent request (`new_blank_tab`)
   brings it **back**: a fresh process, a blank tab, the same cookies. A human
   watching the screen sees the browser vanish and reappear. Nothing they had
   open is lost, because a window they opened blocks retirement. A human who
   only ever looks at agent tabs may still be surprised. If that is unwanted,
   the fix is `idle_retire: false` on the default profile, not a code change.
3. **Headful behaviour is measured only by the live acceptance check.** The
   cookie and exit facts above were measured with `--headless=new`, and CI is
   headless too. The deployed service is headful. The binary and the SIGTERM
   handler are the same, and nothing in the design depends on a headless-only
   behaviour; it explicitly avoids headful session restore (option G). Still,
   the live acceptance items in the
   [test plan](../test-plans/233-session-reclaim.md#live-server-behavioural-checks-after-deploy)
   re-check the cookie survival on the real headful service before this counts
   as done.
4. **`max_tabs_per_session: 1` on a profile that cannot retire** (it opted
   out, or a human window is open) stays wedged once its single tab is idle, as
   today. *Open:* accept that, or have the reclaim navigate the idle last tab to
   `about:blank` and hand it out as the new tab.
5. **Untracked human windows block retirement**, so any profile in which a
   human opened a window keeps its Chrome until they close it. This is the
   deliberate price of the human-window guard (option D rejected). A headless
   profile has no human, so in practice this applies only to the visible
   default profile.
6. **Cookie restore is new code on the login path.** A bug there loses logins,
   which is the one thing the user ruled out. Mitigations:
   - the e2e cookie-survival test gates CI;
   - restore failures are logged by name and domain;
   - an export failure aborts the retirement instead of proceeding;
   - `idle_retire: false` turns retirement off for a profile without a deploy.
7. **Envelope change for ids of a retired session.** Callers holding an old id
   get either the tab-gone or the unknown-id envelope depending on whether the
   profile was reopened. Both already tell the agent to `list_tabs` /
   `new_blank_tab`; no caller can depend on the difference today because
   retirement does not exist.
8. **`close_tab` now has a heavier worst case**: up to `_terminate`'s 10 s wait
   for Chrome to exit, inside the hold. Other requests on that profile wait or
   get `browser session busy`; requests on other profiles are unaffected. This
   is the same cost the restart paths already pay. Once #236's hook lands, a
   profile with `storage_sweep` configured adds that sweep's duration too.
9. **A request that raced the retirement** (queued on the lock, or routed
   between the hold and the eviction) is answered with the tab-gone envelope
   rather than relaunching. That is the intended behaviour, but it means a
   `navigate` sent concurrently with a `close_tab` of the last tab fails rather
   than "winning"; the FIFO lock already makes the order deterministic.
10. **`list_profiles` drops a retired runtime profile.** Correct (it has no
   session), but an agent that listed profiles, waited an hour and then reused
   the path still works: a runtime `profile_dir` is accepted by `new_blank_tab`
   whether listed or not. The default and configured profiles are always listed,
   whether or not they are retired.
11. **A `new_blank_tab` that lands during a retirement waits** for the old
   Chrome to exit (up to about 10 s), so a fresh launch never contends for the
   old one's `SingletonLock`. This is slower than relaunching at once, but
   relaunching at once could fail to start Chrome.

## Delivery

Four PRs, in order. Each is a separate public PR with CI, adds its own
CHANGELOG `[Unreleased]` entry, and leaves `main` releasable. Sizes count
source plus tests and are rough.

| PR | Doc | Size | Depends on |
|---|---|---|---|
| 1 | [backend groundwork](../prs/233-pr1-backend-groundwork.md) | M, ~180 LOC + ~200 test | nothing |
| 2 | [retire primitive, `close_tab` ends a session](../prs/233-pr2-retire-primitive.md) | L, ~250 LOC + ~400 test | PR 1, #234 PR 1 |
| 3 | [idle sweep retires every profile](../prs/233-pr3-idle-sweep-retires.md) | M, ~170 LOC + ~300 test | PR 2 |
| 4 | [session-cap reclaim, tab-cap retry, doc flip](../prs/233-pr4-session-cap-reclaim.md) | M, ~80 LOC + ~150 test + docs | PR 3 |

Tests, acceptance spec, live checks and docs checks:
[test-plans/233-session-reclaim.md](../test-plans/233-session-reclaim.md).
Every acceptance box must be ticked on the final merge commit of PR 4.

**Cross-plan order** (see the header):
- **#234 PR 1** (the benchmark close-phase checks) merges **before PR 2 here**,
  so a pre-fix baseline run exists.
- **#234's re-run** (#234 PR 3) happens after PR 4, once this whole plan is on
  `main`. `browsers = 0` at `settle` is expected from PR 2 on; waiting for PR 4
  means the re-run measures the finished server.
- **#236's end-of-session hook** (#236 PR 4, `sweep_storage()` after
  `shutdown()` in `_retire_in_hold`) needs **PR 2** to exist. From **PR 3** on,
  every profile is idle-retirable, so the hook also fires when the reaper
  retires a configured profile, not only on an explicit `close_tab`. #236 should
  expect its sweep to run about once per idle hour per profile.
- **#236 PR 3** adds `sweep_storage` to the `LIFECYCLE` set in
  `test/unit/mcp/test_gated_page_guard.py:24`, and PR 1 here adds
  `unused_launch_window`, `export_cookies` and `restore_cookies_on_launch` to
  that same set. Each PR owns only its own name; the two conflict textually at
  most. Whichever merges second rebases.
- **#235** (scripting the guides, uv editable sweep;
  [235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md))
  shares no code with this plan and has no ordering constraint. Its PRs 3 and 5
  rewrite other sections of `README.md` and `test/e2e/README.md` than PR 2-4
  here touch, so at most a rebase. The acceptance commands stay spelled
  `uv run --extra dev …` (what CI runs); #235's `scripts/builder/check.sh` and
  `e2e.sh` are equivalent wrappers, not a replacement.
