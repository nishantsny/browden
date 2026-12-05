# Page load timeout

**Status:** implemented · **Applies to:** `navigate`, `force_reload_tab`, and
every other tool on the same profile while one of those is running

## Context

`navigate` is `drv.get(url)`, and `force_reload_tab` is `drv.refresh()`. Both
return when the **load event** fires — not when the document is parsed, but when
every subresource the document pulled in has arrived.

Two facts about the surrounding system matter more than that one:

- **The driver is held under a lock for the whole call.** Each profile's Chrome
  serves one request at a time behind a FIFO `asyncio.Lock`. A request that waits
  more than 10 s for its turn returns `browser session busy`.
- **browden set no page load timeout.** No `set_page_load_timeout`, no `timeouts`
  capability, anywhere in the tree. So chromedriver's default applied, which is
  the W3C default: **300 seconds.**

## Problem

A page whose load event never fires is ordinary. One dead tracking pixel, one ad
iframe that hangs, one font from a host that is down — the document is parsed and
interactive in under a second, and `load` simply never comes.

What that did:

1. `drv.get` blocked for **five minutes**.
2. The session lock was held throughout, so *every* other call on that profile —
   any tab, read or write — returned `browser session busy`. The whole session
   looked dead, not just the one navigation.
3. The MCP client gave up long before 300 s, so the agent usually saw a
   tool-call timeout and no browden error at all.
4. When the 300 s did expire, `drv.get` raised Selenium's `TimeoutException`.
   `navigate` caught only `NoSuchWindowException`, so it surfaced as an unmapped
   driver error with a stack trace.
5. Nothing in any of that said *the load event never fired*.

So the failure was both maximally disruptive and undiagnosable. The realistic
operator response is to reconnect browden, restart the service, hit it again, and
conclude the site cannot be automated.

## Decision

**Bound the wait, and make the expiry say what happened.**

1. **`infra.page_load_timeout_seconds`, default 15.** A positive integer, like
   the other `infra` caps. 15 s is past a slow page on a slow link and well short
   of looking hung — and the choice is bounded on both sides by a real cost, not
   just by taste: because expiry *aborts* the pending requests (see below), too
   high a bound spends the whole wait holding the session's driver lock and
   failing every other request on the profile, while too low a one kills a load
   that would have finished. 15 s sits between those. The number is also spelled in
   `selenium_chrome/backend.py` as `DEFAULT_PAGE_LOAD_TIMEOUT_SECONDS`, because
   `web_navigator` does not depend on the config layer (the same reason
   `_software_webgl` has a plain default); a test pins the two equal.

2. **Asserted on every driver hand-out**, not once at launch. `_drv()` calls
   `_enforce_page_load_timeout`, which sets the bound only when it differs from
   what is in force, so a hot-reloaded config reaches a session that is already
   running at the cost of one W3C round trip on change. This is possible here and
   not for `software_webgl`: a page load timeout is a runtime setting the live
   driver accepts, while a Chrome flag needs a relaunch.

3. **`PageLoadTimeoutError` carries a diagnosis — read from fields that survive
   the abort.** This is the part that needed measuring rather than reasoning.

   Chromedriver answers an expired bound by **aborting the load**, and the abort
   *completes the document*. Measured against a page holding an `<img>` open:

   ```
   readyState:  "complete"          ← not "interactive"
   img:         complete: true, naturalWidth: 0
   ```

   So the obvious signals all report a healthy page. A first implementation of
   this diagnosis read `document.readyState` and looked for resource entries
   still in flight; it produced an empty list and the message *"Nothing
   identifiable is still in flight, so the page may be waiting on a request the
   browser never started"* — exactly backwards, on a page that was in fact
   waiting on `/hang`. A diagnosis that confidently says the wrong thing is worse
   than no diagnosis.

   Two fields do survive, and the diagnosis is built on them instead:

   ```
   navigation entry:  loadEventEnd: 0, domContentLoadedEventEnd: 0
   resource entry:    /hang  responseStart: 0, responseEnd: 3999.6
   ```

   * `loadEventEnd` / `domContentLoadedEventEnd` stay **0** for events that never
     happened, so they — not `readyState` — say what occurred.
   * An aborted request keeps a resource entry whose `responseStart` is **0**:
     the response headers never arrived. A request that genuinely completed
     always has `responseStart > 0`, so this cleanly separates the two.

   The message therefore names the title, says the document parsed but the load
   event had not fired, and lists what the page was still waiting on (capped at
   five, deduplicated). Every probe is wrapped: the browser has just failed to
   finish a navigation, so a diagnosis that raised would replace a useful error
   with a useless one.

4. **The landing gate still runs.** This is the part with teeth. `GatedPage.navigate`
   used to be `tab = backend.navigate(url)` followed by the landing re-check, so
   an exception from the backend skipped both the re-check and the cache
   invalidation — leaving the tab parked whereever it had reached, possibly a
   redirect target the gate had never seen. Both the navigate and reload paths now
   catch `PageLoadTimeoutError`, invalidate the cache, gate the landing, and
   report the timeout only if the landing is admitted. **A bounce outranks a
   timeout:** off-allowlist is the more serious answer, and reporting "it timed
   out" while leaving the tab off-list is exactly the bug this ordering prevents.

5. **It is an error, not a success.** The agent asked for a loaded page and did
   not get one. But the envelope carries the real `url` and `title`,
   `load_timed_out: true`, and the `pending` list, and says the document may be
   readable — because it usually is, and the next read applies the read gate
   anyway.

## What the timeout leaves behind

Measured, because every part of this was easy to guess wrong. A page with an
`<img>` the server answers after 8 s, and a script that `fetch`es at t+6 s,
against a 4 s bound:

| | t+4 s (bound fires) | t+10 s | t+16 s |
|---|---|---|---|
| `slow-img` resource entry | `rs=0 re=4002` | `rs=0 re=4002` | `rs=0 re=4002` |
| `img.naturalWidth` | 0 | 0 | 0 |
| the script's `fetch('/ping')` | not yet | `rs=6020` → DOM updated | DOM updated |
| `loadEventEnd` | 0 | 0 | 0 |
| `readyState` | `complete` | `complete` | `complete` |

Three facts follow, and they decide what an agent should do next:

1. **The load does not continue. It is cancelled.** The image was aborted at
   4002 ms — the bound — and although the server answered it at t+8 s, it is
   still absent at t+16 s. Chromedriver's answer to an expired bound is
   `Page.stopLoading`, so anything in flight is dead and is never retried.
   **Waiting longer cannot complete it.**
2. **The page itself is fully alive.** Its timers fire, its scripts run, and
   requests they start *after* the abort succeed normally. The DOM, the JS
   context and the tab are untouched — nothing is torn down, nothing is
   navigated away, nothing is reset to `about:blank`.
3. **`loadEventEnd` stays 0 for the life of that document.** The load event will
   never fire for that navigation, so no amount of re-reading will make the page
   look "finished".

So "come back to it later" is sound for a page that fills itself in — a SPA
fetching its own data after `DOMContentLoaded` will keep arriving, and a later
read will see more than the first one did. It is useless for whatever was in
flight when the bound expired; the only retry for that is a fresh `navigate`.
The error message says both, because the right next action differs and the agent
cannot tell which case it is in from a bare timeout.

## Alternatives considered

**`pageLoadStrategy: eager`** (issue #180, PR #222 — rejected). Returning at
DOMContentLoaded instead of the load event would dodge the hang entirely. Two
reasons it is not the fix:

- It does not pay for itself on performance. Measured interleaved against the
  real backend so network drift cancels, `eager` saved **0.32 s** inside
  `drv.get`. And it gains *nothing* when a page's tail is a parser-blocking
  `<script src>`, because that delays DOMContentLoaded too — only
  load-event-only resources (images, iframes) separate the strategies at all.
- As an escape hatch for the hang, it was **unreachable**. Nothing told the
  operator the load event was the problem, so nobody would set it. A lever is
  worth nothing if the failure that calls for it is undiagnosable.

A strategy knob may still be worth adding later, as the remedy *this error names*
— after the diagnosis exists, not before.

**Catch the timeout and return success.** The tab is usually usable, so this is
tempting. Rejected: the agent cannot tell a fully loaded page from one still
fetching, and silently calling an incomplete load a success is how a read gets
taken against a half-built page. The error carries enough to proceed
deliberately.

**A per-call timeout argument.** More flexible, and more surface: every caller
would have to choose, and the wrong default would still be the one in force.
A process-wide `infra` cap matches how the other resource bounds work.

**Shortening the lock hold instead.** The real cost of the old behaviour was the
lock, so releasing it around `drv.get` would address the blast radius. Rejected:
the lock exists because Selenium is not thread-safe and the driver is shared
state, and a navigation is exactly when the page is changing underneath everyone
else. Bounding the wait fixes the duration without weakening the serialization.

## Tradeoffs taken

- **15 s is a judgement, not a measurement.** No page browden has been pointed
  at takes that long to fire `load` when it is going to fire at all, but a slow
  link on a heavy page could. It is the one number here with no evidence behind
  it, which is why it is configurable and why the error names the setting.
- **A navigation can now fail that previously succeeded**, on a page that genuinely
  needs more than 15 s. The error says what to raise, and the tab is left on the
  page rather than bounced, so the agent can often read it and carry on.
- **The diagnosis is best-effort.** Resource Timing can miss a request the
  browser never started, and a browser that will not answer the probe leaves
  everything empty. The message then degrades to naming the bound and the
  setting, and explicitly says the cause is *not a subresource browden can name*
  rather than implying the page is fine — which is the mistake the first
  implementation made.
- **`readyState` is still reported, but nothing is decided from it.** It is in the
  error because it is occasionally informative, and in the tests because its
  value (`"complete"`) is the trap worth pinning.
- **Five entries, not all of them.** This goes in an error message. The server log
  has the full picture.
- **A cancelled subresource is not recoverable in place.** Because the abort is
  how the bound is enforced, a page that needed one more second gets its request
  killed rather than paused. Raising the bound is the fix; there is no "resume".
  This is the cost of bounding the wait at the driver, and it is why the bound is
  configurable rather than hard-coded.

## Invariants for new tools

- **Any backend call that can navigate must bound its wait.** `drv.get` and
  `drv.refresh` are covered by the session's page load timeout. A tool that
  navigates another way (a click that commits a navigation, a CDP call) is
  responsible for its own bound.
- **Never let an exception skip a landing gate.** If a call can move the tab, its
  failure path must still re-check where the tab ended up and invalidate the
  cached snapshot, before reporting anything else. The timeout path here is the
  worked example; see also `docs/design/gate-atomicity.md`.
- **A bounce outranks any other error** when both are true at once.
