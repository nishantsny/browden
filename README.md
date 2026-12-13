# browden

[![CI](https://github.com/nishantsny/browden/actions/workflows/e2e.yml/badge.svg)](https://github.com/nishantsny/browden/actions/workflows/e2e.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP server](https://img.shields.io/badge/MCP-server-1f6feb.svg)](https://modelcontextprotocol.io)

**A local, cross-platform MCP shell that puts mechanical guards on an agent accessing a live Chrome browser.**

Agents are highly intelligent and we want them to act in our best interests. 
But that same capability makes an agent susceptible to prompt injection as it crawls the web. 

Browden solves that problem by encapsulating CDP around an authorization layer.
- **mechanical** — it never relies on the intelligence it is containing;
- **fine-grained** — it supports a myriad of controls, from read-only, through named write
  actions on named controls, to full write access inside a dedicated profile of its own;
- **auditable** — every decision it makes leaves a trail, and the policy it enforces is one
  file you can read, diff and review before the agent ever runs.

This lets you turn an agent loose, on your own logged-in Chrome, with every action gated behind an extensible, default-deny rules.

_Short demo video: https://youtu.be/q-W3Z9nlj58_

## Disclaimer

**With great power comes great responsibility**: Only point this MCP to sites whose Terms of Service permit automated access.

## The gates are not intelligent, on purpose

A prompt injection works by *persuading*. browden's gates cannot be persuaded, because there
is no model anywhere in them — only regexes over the host, the URL path, and the visible text
of the control being acted on, each evaluated default-deny:

| Gate | What it mechanically checks | Default |
| --- | --- | --- |
| `denylist` | host → path regexes; checked first, wins over every grant below | — |
| `read` | whether a host may be read at all: the [Tranco](https://tranco-list.eu/) top-sites snapshot plus your own `website_overrides` | the ranked web only |
| scheme | `file://` and plaintext `http://` reach only hosts you name explicitly | https only |
| `click`, `write-text`, `press-key`, `upload-file` | per host: which paths, and a regex the control's **visible label** must fully match | deny |
| `allowed_upload_locations` | the only directories a file may be read from to send to a site | nothing uploadable |
| `max_upload_bytes` | the largest file an `upload-file` rule sends unless the rule sets its own `max_bytes` (no ceiling) | 1 MiB (1048576 bytes) |

There are no coarse modes to choose between. Read-only *is* the default — name no write
section and every write action default-denies — and you widen it one action, one host, one
label at a time. "Let the agent click *Add to cart* on this one store, nothing else" is a
three-line grant, and it is the entirety of what the agent can then do.

## Letting it roam: scratch profiles

Rules are scoped per **browser profile**, and a profile is a real Chrome `--user-data-dir`.
One config therefore gives you two postures at once:

- **Your logged-in profile, kept narrow.** The agent reads your authenticated pages and stays
  structurally unable to click "Buy", send mail, or delete anything.
- **A scratch profile with `allow_all: true`.** Every write action on every page it may read —
  but in its own Chrome profile, with its own cookies and its own sessions, so nothing it does
  there touches your logins.

`allow_all` is the widest setting there is, and it is still not unconditional — which is the
point. Reads stay bounded by the Tranco check, switched *on* for such a profile unless you
explicitly say `read: {tranco: {enabled: false}}`, so broad browsing covers the established web
while a typosquat or a domain registered yesterday still takes a deliberate act. The denylist
still wins, the scheme gate is unmoved, and uploads still need `allowed_upload_locations`.
Three mechanical floors remain under even the most permissive configuration. See
[Scoping rules to a profile](#scoping-rules-to-a-profile) for the full mechanics.

Defer to richer automation tools when you need to *drive* the browser rather than gate it.

## When NOT to use browden

| If you need… | Consider |
| --- | --- |
| Full write automation and agentic task loops | [browser-use/browser-use](https://github.com/browser-use/browser-use) |
| A complete Playwright tool surface over MCP (click, type, fill, upload) | [microsoft/playwright-mcp](https://github.com/microsoft/playwright-mcp) |
| Cloud browsers at scale, or natural-language act/extract/observe | [browserbase/mcp-server-browserbase](https://github.com/browserbase/mcp-server-browserbase) |

## Key Features

- **Read-only by default.** The agent gets a small, audited surface: list/open/
  close/select tabs, navigate, read the DOM, screenshot. All write actions must be allowlisted
  by each domain, each action and each element on which action is being taken.
- **A trusted-website perimeter for reads.** Even *reading* untrusted websites exposes your agent to
  a myriad of prompt-injections. The MCP **allowlists readable websites** using [Tranco top sites](https://tranco-list.eu/) and an overridable list.
- **Safe on your logged-in Chrome.** Because the agent *can't* take write actions on
  your browser, you can point browden at your primary Chrome profile and
  let it reuse your existing logins — the agent can read your logged-in pages but
  cannot click "Buy", change settings, send mail, or delete anything.
- **Rules can be scoped per browser profile.** The credentialed profile stays
  narrow while a scratch profile browses freely — widening one never widens the
  other. See [Scoping rules to a profile](#scoping-rules-to-a-profile).
- **No data exfiltration, all local.** It runs entirely on your machine and drives a Chrome on your
  machine. No cloud, no proxy — nothing about your browsing leaves the host.
- **One-click install for Linux/Mac (minimal for Windows).** A single setup script installs a background service and
  prints the exact config block to paste into your agent.
- **Platform-agnostic.** The same setup script and tool surface run on Linux,
  macOS, and Windows, each using the OS's native service manager (systemd /
  launchd / Task Scheduler).
- **Modest resource usage.** The server process holds to ~150 MB — see [perf_benchmark](perf_benchmark/).

## Quick start

```bash
git clone --branch stable https://github.com/nishantsny/browden.git
cd browden
python3 setup/onetime_setup.py
```

> `--branch stable` installs the **latest release** — the `stable` channel only ever
> advances to tagged releases, never mid-flight `main`. To track development instead,
> clone without `--branch stable` (that follows `main`). To update later:
> `git -C browden pull --ff-only`.

The setup script will print a MCP config (sample below), paste that into your agent's MCP config (e.g. `~/.claude.json`)

```json
"mcpServers": {
  "browden": {
    "command": "/path/to/browden/.venv/bin/python",
    "args": ["-m", "browden.mcp.server", "--allowlist", "/home/you/.browden/allowlist.yaml"],
    "env": { "DISPLAY": ":0" }
  }
}
```

For quick test, restart your agent and ask it to open a tab and read a page. 

If you prefer a persistent mcp process, use `setup/onetime_setup.py --mode service`, details in [Installation reference](#installation-reference).

## Dependencies

Requires **Python ≥ 3.11** and **Google Chrome** on the host. Setup is the same
clone-and-run on every OS; the notes below only cover what differs per platform.

### Linux

- Run the setup command with `python3`.
- Headed Chrome needs an X11 `DISPLAY` (the `env` block in the stdio config); on
  a machine with no display, set `BROWDEN_HEADLESS=1`.
- `--mode service` installs a **systemd user** unit.
- **If the first navigation after each browser launch takes ~25 s**, the host's
  `xdg-desktop-portal` cannot be activated: Chrome's password-store code path
  asks D-Bus to start the secret portal and waits out D-Bus's 25 s reply timeout.
  `setup/onetime_setup.py` checks for this and browden logs a warning, or confirm
  it directly — this returns in milliseconds on a healthy host and times out on a
  broken one:

  ```bash
  systemctl --user status xdg-desktop-portal.service      # "failed" is the tell
  time dbus-send --session --print-reply --reply-timeout=25000 \
      --dest=org.freedesktop.DBus / org.freedesktop.DBus.StartServiceByName \
      string:org.freedesktop.portal.Desktop uint32:0
  ```

  The usual cause is a portal configured to prefer a backend it cannot run (a
  GNOME backend on a session that is not really GNOME). Name a usable one in
  `~/.config/xdg-desktop-portal/portals.conf`:

  ```ini
  [preferred]
  default=gtk;
  org.freedesktop.impl.portal.Secret=gnome-keyring;
  # Interfaces GTK does not implement must be named too, or they fall back to
  # the unusable backend via the deprecated UseIn key and time out again.
  org.freedesktop.impl.portal.Background=none;
  org.freedesktop.impl.portal.Clipboard=none;
  org.freedesktop.impl.portal.InputCapture=none;
  org.freedesktop.impl.portal.RemoteDesktop=none;
  org.freedesktop.impl.portal.ScreenCast=none;
  org.freedesktop.impl.portal.Screenshot=none;
  org.freedesktop.impl.portal.Wallpaper=none;
  ```

  Note that `systemctl --user mask xdg-desktop-portal.service` does **not** fix
  it: D-Bus falls back to the `Exec=` line in the service file and spawns the
  portal directly, which hangs the same way. `BROWDEN_PASSWORD_STORE=basic` does
  avoid the wait, but it re-keys the profile's cookie encryption and Chrome
  **permanently drops every cookie already stored**, logging that profile out of
  every site — so fix the portal instead.

### macOS

- Run the setup command with `python3`.
- Chrome is found at `/Applications/Google Chrome.app` (or `~/Applications`); no
  `DISPLAY` is needed.
- `--mode service` installs a **launchd** LaunchAgent.

### Windows

- Run in **PowerShell** (or Windows Terminal), and use `py -3` instead of
  `python3` — e.g. `py -3 setup\onetime_setup.py`. No administrator rights are
  needed.
- Chrome is found under `Program Files`.
- `--mode service` installs a **Task Scheduler** logon task.

## Tools

browden exposes tools over a swappable `WebNavigatorBackend`
(Selenium + Chrome by default). Each tool that acts on a specific tab takes the
tab's `id` — the value returned by `new_blank_tab` / `list_tabs`. Pass it back
verbatim; it is globally unique and routes itself to the right profile (multiple user profiles are supported).

| Tool | What it does |
| --- | --- |
| `list_profiles` | List the profiles: each one's `profile_dir`, its `source` (`allowlist`, or `runtime` for a profile only named by a `new_blank_tab` call since the server started), its `description` (verbatim from the allowlist; `none, created at runtime` for runtime ones), and which is the default. Call it to pick a profile before `new_blank_tab` |
| `list_tabs` | List every open tab across all profiles |
| `new_blank_tab` | Open a new tab (optionally in a chosen `profile_dir`; `incognito: true` for a tab that starts signed out, with its own cookie jar discarded when the last incognito tab closes — same profile, so the same rules apply) |

An incognito tab is asked for in a window of its own, so it does not sit indistinguishably beside the profile's credentialed tabs. **Do not read the window's appearance as the authority on isolation either way**: Chrome's dark incognito chrome and badge belong to windows it opened as incognito itself, and whether it styles a window holding an off-the-record context created over DevTools is not something browden can promise. `list_tabs` reports `incognito` per tab, and that is the answer to trust.
| `select_tab` | Focus a tab by `id` |
| `navigate` | Point a tab at a URL (gated by the read allowlist), bounded by `infra.page_load_timeout_seconds` |
| `close_tab` | Close a tab by `id` |
| `get_element_by_id` | `document.getElementById`, server-side |
| `get_elements_by_class_name` | `document.getElementsByClassName`, server-side |
| `query_selector` | `document.querySelector`, server-side |
| `query_selector_all` | `document.querySelectorAll`, server-side (paginated) |
| `screenshot` | PNG of the tab's current viewport |
| `invalidate_dom_cache` | Drop a tab's cached DOM so the next read re-fetches the live HTML (no page load — JS-built state survives) |
| `force_reload_tab` | Reload a tab and refresh its cached DOM |
| `switch_to_frame` | Focus a tab on the `<iframe>` matched by a CSS selector, so the DOM-read tools and `screenshot` see the frame's contents instead of the top page. **Same-origin frames only** (the exact origin: scheme, host and port): the frame's `src` must be readable before the switch, and the landed document must be readable **and** same-origin with the top page after it, or the focus goes back to where it was. A frame the page wrote itself (`srcdoc`, or an `about:blank` frame filled in by script) is judged by the page that wrote it. **Cross-origin (cross-domain) embedded frames are never entered**, visible or hidden, in every profile including `allow_all`: the refusal says "cross-domain frame ignored". The boundary is the exact origin, not the registrable domain, so a frame from another `*.google.com` host inside `docs.google.com` is ignored too. A hidden or zero-size iframe (a common injection vector) is entered only when a `write-text` or `press-key` rule for the page it sits in names it in `hidden_frames` (CSS selectors matched against the iframe element, e.g. Google Docs' `iframe.docs-texteventtarget-iframe`); `allow_all` may enter any same-origin hidden frame. |
| `switch_to_parent_frame` | Move a tab's focus up one frame level. The landed frame is checked again (readable and same-origin), since it may have navigated while focus was deeper; if it fails, the tab goes back to its top document. |
| `switch_to_default_content` | Return a tab's focus to its top document, checking that the top page is still readable. |
| `click` | **A write action, off by default** — click a control (a `<button>`, `<a>`, `<input type=submit|button>`, `role="button"`, or an ARIA widget entry: `role` `menuitem` / `menuitemradio` / `menuitemcheckbox` / `option` / `tab` / `treeitem`) on a host listed in the `click` allowlist; each host declares a **required** `label` regex the control's visible text must fully match (`.*` to allow any). The click is a real pointer sequence, so menus that act on mousedown/mouseup (Google Docs, Closure) work. A refusal as "not a clickable control" is structural, not a missing rule: see [When a write is refused as not a clickable or focusable control](#when-a-write-is-refused-as-not-a-clickable-or-focusable-control). No host is listed out of the box. |
| `press_key` | **A write action, off by default** — focus a focusable control (natively focusable, `tabindex`, or a `contenteditable`) and press one key or chord (`Enter`, `Shift+ArrowRight`, `Control+Alt+m`, `F5`, `a`, …) — only one the matching `press-key` rule lists in `keys`, or any if it lists `'*'`. There is no built-in list of refused keys: a listed character key types text (bypassing `write-text`'s label gate) and a listed `Control+v` pastes this machine's clipboard. An `allow_all` profile may send every key. A refusal as "not a focusable control" is structural, not a missing rule: see [When a write is refused as not a clickable or focusable control](#when-a-write-is-refused-as-not-a-clickable-or-focusable-control). No host is listed out of the box. |
| `insert_text` | **A write action, off by default** — type text into a single visible, non-readonly text field (`<textarea>`, a text `<input>`, or a `contenteditable`) on a host listed in the separate `write-text` allowlist section; the field's visible label (placeholder / aria-label / associated `<label>`) must fully match that host's **required** `label` regex. A rule with `hidden_editor: true` also admits a hidden or zero-size `contenteditable` (an editor's text-event target, e.g. Google Docs'), typed into at the editor's caret. |
| `upload_file` | **A write action, off by default** — attach a local file to a single visible, non-readonly `<input type=file>` on a host listed in the separate `upload-file` allowlist section (a hidden one, as most sites use behind their own picker button, only when its rule sets `hidden_input: true` and names it, by `id`/`name` in `field_ids` or, for an input with neither, by its exact `accept` attribute in `accept`). Additionally gated by `allowed_upload_locations`: the file must resolve to a regular file under a directory you listed, so an upload can never become an arbitrary local-file read. The file must also fit the size cap: the largest cap among the rules admitting the control (a rule's `max_bytes`, else the top-level `max_upload_bytes` (**1 MiB by default**, down from the fixed 25 MiB of earlier releases)). No host and no root are listed out of the box. |

Frame focus sticks to the tab until you move it or the tab navigates or
reloads. Every later call re-enters the frame only while it is still the one
admitted: the top page hasn't moved and the frame still holds a document of the
origin it had on entry. While a tab is inside a frame, every read and write
tool is judged by the frame's own URL, not the top page's. Writes work there
too (`click`, `insert_text`, `press_key`), each under its own rules for the
frame's URL; a frame the page wrote itself (`srcdoc`) has its parent page's
URL, so the parent's rules apply. A `screenshot` inside a frame also needs the
top page to be readable, since the capture shows it. If the frame's URL can't
be read, the frame has been removed or changed, or a read's expired snapshot
made browden reload the page (which returns the tab to its top document), the
call is refused rather than answered from the top page. The tab is then at its
top document: call `switch_to_frame` again.

### Reading the DOM

`text` is the element's text as a human reads it on screen: text split by an
inline element — `<span>`, `<b>`, `<a>`, `<u>` and the rest of HTML's phrasing
content — is joined with nothing, so a word whose first letter sits in its own
span (Google Docs underlines a menu entry's mnemonic that way) reads as one
word. A block boundary (`<div>`, `<p>`, `<li>`, `<td>`, a heading, `<br>`)
separates. Whitespace is then collapsed to single spaces. This is also the text
a `click` rule's `label` regex is matched against, so a regex written against
what the screen shows is what the gate judges.

The four read tools return *serialized nodes*, and every one of them truncates:
`text` is capped at **2000 chars** unconditionally — `limit` / `offset` paginate
matched *elements*, never the content of one element — attribute values at 256
chars, and `html` is opt-in behind `include_html`. `max_html_bytes` caps `html`
alone and does nothing unless `include_html=True`.

So to pull a large payload out of a page — a JSON endpoint rendered in Chrome's
`<pre>`, a long article body — ask for the HTML and raise its cap:

```jsonc
query_selector("pre", id=tab, max_html_bytes=5000000)
→ {"text_length": 698676, "text_truncated": true, "text": "…2000 chars…"}   // ✗ include_html defaults to false

query_selector("pre", id=tab, include_html=true, max_html_bytes=5000000)
→ {"html_truncated": false, "html": "<pre>…698 KB…</pre>"}                  // ✓
```

Check `html_truncated == false` rather than trusting the returned length: the cap
cuts UTF-8 bytes and decodes with `errors="ignore"`, so a truncated `html` ends
silently. **[docs/dom-reads.md](./docs/dom-reads.md)** documents every cap and
every field of a returned node.

Reads answer from a per-tab cached snapshot of the page, not the live DOM.
`navigate`, every write action and every frame switch drop that snapshot, so the
read after a `click` or `press_key` fetches the live page: it sees what the
action changed, and whatever else the page did up to that moment. That read's
snapshot then answers the reads after it. browden does not watch the page, so
what the page changes on its own *after that read* (a response that renders
late, a timer) is not seen until `invalidate_dom_cache` or the next write. The
same page lists
[everything that drops the snapshot](./docs/dom-reads.md#the-dom-cache-which-page-a-read-sees).

## Profiles

A **profile** is equivalent to Chrome's `--user-data-dir`: one browsing session with its own
cookies, storage, and logins. The crucial rule:

> **One profile = one Chrome window at a time.** A profile directory can be held
> by only a single Chrome process (it's guarded by Chrome's `SingletonLock`).

browden keeps **one browser session per profile**, launched lazily on
first use. That has two consequences:

- **Different profiles run in parallel.** Give a request its own `profile_dir`
  and it gets an independent Chrome process — so separate profiles can be driven
  concurrently.
- **Within one profile, the agent drives one tab at a time — but concurrent
  requests are safe.** A single session has one focused window, so browden
  serializes every request to that profile behind a per-session lock: each one
  waits its turn, then re-selects its own tab before acting, so a burst of
  parallel calls to ten tabs returns ten correct answers instead of racing over
  the shared window. Concurrency here buys safety, not speed — the calls still
  run one after another. For genuine parallelism, use separate profiles. A
  request that waits more than **10s** for its turn gives up and returns
  `{"error": "browser session busy — ...", "id": ...}`; it's safe to retry.

Because a profile is a real security boundary, the allowlist can scope rules to
one: see [Scoping rules to a profile](#scoping-rules-to-a-profile) for keeping
the credentialed profile narrow while a scratch profile browses freely.

**Which profile should I use?**

- **Let the agent create one** (or pass a fresh `profile_dir`) when you just want
  the agent to drive a browser. This is the normal, friction-free path. 
  The profile is persisted, so login will persist across restarts.
- **Point it at your real Chrome profile** to reuse your existing logins. Since
  that profile can only be open in one window, browden *becomes* that
  window: you can watch it, but you shouldn't also run your everyday Chrome on
  the same profile at the same time, and the window is there for the agent to
  drive — not for you to click around in. Note that the read perimeter is
  enforced on the whole window: a tab parked on a site outside the read
  allowlist is **closed** when the agent lists tabs (so it can neither read it
  nor learn it exists) — don't keep tabs you care about open in a
  browden-driven window.

**A `profile_dir` must be absolute.** A relative one resolves against the
*server's* working directory, so the same name means a different profile
depending on how the server was launched — and under the shipped systemd unit
that directory is the repo checkout, where `new_blank_tab("research")` would
write a whole Chrome profile, cookies and live logins included. It is refused,
naming the spelling. (The config has always refused a relative `profiles:` key
for the same reason.)

## Safety: the allowlist

Every URL is checked before Chrome is told to go there, and it is read with a
**WHATWG URL parser** — the same standard the browser implements — so the host
and path that get judged are the ones Chrome will actually request. (`urllib.parse`
splits URLs by different rules, and three of those differences were bypasses: a
backslash ends the authority, a backslash separates path segments, and a host is
percent-decoded and UTS-46-mapped before it is resolved.) Merely *navigating* to a
hostile page is risky. Each page's content is fed to the LLM and can lead to prompt injection. 
The "allowlist" policy has **four layers**. The first three are evaluated in order
(first match wins); the fourth bounds `upload_file` alone, and is additional to — never
a substitute for — the third:

1. **denylist** — host/path rules that are **always refused**, before anything
   else. Wins over the allowlist below, even when reads are disabled. Empty by
   default.
2. **read allowlist** — a URL may be read/navigated only if it is allowed by:
   - **website_overrides** — explicit `(host, path)` regexes (host `*` = any host).
     An override for a host **triumphs over Tranco**: once a host is listed here,
     its rule alone decides — so you can allow a host Tranco doesn't rank, *or*
     path-scope (or effectively block) one Tranco would otherwise wave through
     (`reddit.com: ["^/r/pics/"]`). Setting `"*": [".*"]` re-opens the whole web.
   - **Tranco top-sites** — for any host *without* an override, a local, offline
     snapshot of the top ~1m most-visited domains (fetched next to your
     allowlist by setup, not committed). A listed domain covers its
     subdomains (`google.com` ⇒ `mail.google.com`) but not lookalikes
     (`google.com.evil.co`). The cutoff (`top_n`) is configurable, and the whole
     read allowlist can be switched off (`read.enabled: false`) for a trusted
     throwaway profile. **Popularity is a proxy for _established_, never a
     guarantee of _safe_** — reputable sites host untrusted content too, so this
     shrinks attack surface rather than removing it.
   - **scheme** — orthogonal to host: only `https` is accepted, so `file://` /
     `ftp://` / `data:` can never reach Chrome even on a permissive host rule. A
     non-https scheme is allowed only for a host you name **explicitly** in
     `website_overrides` — e.g. `localhost: [".*"]` re-enables `http://localhost`,
     and `"": ["^/home/me/.*"]` re-enables `file://` under that path. A blanket
     `"*": [".*"]` opens the web for https but does **not** silently re-enable
     non-https everywhere.

   Navigation also re-checks the URL the browser *lands* on after any redirect,
   so an open redirect on an allowlisted site (or a server-side 302) can't
   silently park the tab off-allowlist — an off-list landing resets the tab to
   `about:blank`.
3. **write actions** — `click`, `insert_text`, `press_key` and `upload_file` are
   all default-deny, each gated by its **own** allowlist section (`click`,
   `write-text`, `press-key`, `upload-file`), so permitting typing never implies
   permitting clicks, or the reverse. Each action
   must be enabled per domain. On each domain, the allowlist mandates a `label` regex, 
   which must match the control's user-visible text (for `click`) or the field's user-visible label (for `insert_text`).
   An associated `<label>` is resolved the way a browser resolves it — `for=`
   names the *first* element in the document with that id, and a wrapping
   `<label>` labels its *first labelable descendant* — so a page cannot make a
   second field answer to a label it does not carry.
   Any control can be explicitly enabled via `label: '.*'`. The
   denylist vetoes both too; page-injected agent-targeted decoys are always
   refused regardless of the label.

   A control with no visible label can instead be named exactly: `write-text`
   and `upload-file` rules take `field_ids` (the control's `id` or `name`), and
   `upload-file` rules also take `accept`, the file input's exact `accept`
   attribute, for an input that has no `id` or `name` either. Most sites hide
   the real `<input type="file">` behind their own picker button; an
   `upload-file` rule reaches such an input only with `hidden_input: true` plus
   `field_ids` or `accept`. TikTok Studio's only upload control, for example, is
   `<input type="file" accept="video/*" style="display: none;">`:

   ```yaml
   upload-file:
     www.tiktok.com:
       - path: ['^/tiktokstudio/upload$']
         label: '.*'
         hidden_input: true
         accept: ['video/*']
         max_bytes: 104857600   # 100 MiB; the 1 MiB default is too small for video
   ```

   `id`, `name` and `accept` are page markup a human never reads, so they are
   honoured only on the host and path you allow-listed and only for the exact
   value you wrote (whitespace around commas in `accept` is ignored; there is no
   regex). An `accept` value names a file type rather than a control, so it
   reaches only an input with no `id` and no `name`, and only when that input is
   the one such file input on the page carrying the value; `*`, `*/*` and empty
   comma parts are refused at load. Decoy, `disabled` and `readonly` inputs are
   refused regardless.
   **ARIA menus, key chords and hidden editors (Google Docs).** Script-built
   menus mark their entries with ARIA roles instead of `<button>`: a Google Docs
   menu entry is a `<div class="goog-menuitem" role="menuitemradio">` with no
   `tabindex`. `click` accepts `menuitem`, `menuitemradio`, `menuitemcheckbox`,
   `option`, `tab` and `treeitem` as it accepts `role="button"`. A role is page
   markup like any other, so this widens nothing your `label` regex does not
   still decide; `aria-disabled`, `aria-hidden`, decoy markup and an entry
   inside a closed (undisplayed) menu all refuse.

   `press-key` sends any key or chord a matching rule lists in `keys` —
   `Shift+ArrowLeft`, `Backspace`, `Control+h`, `Control+Alt+m` — or anything
   at all when the rule lists `'*'`. **There is no built-in list of refused
   keys**, so weigh two things before listing them: a character key (or `'*'`)
   lets `press_key` type text, which bypasses `write-text`'s label gate, and
   `Control+v` / `Meta+v` (or `'*'`) pastes this machine's clipboard into the
   page. An `allow_all` profile authorizes every key press, paste included.
   Every `keys` entry must be a key or chord (W3C names such as `Escape`,
   `Enter`, `Control+h`, `Shift+End`) or `'*'`; anything else fails the config
   load, so a typo never silently grants nothing. An uppercase letter under a
   modifier means the letter plus Shift (`Control+H` = `Control+Shift+h`).
   `insert_text` refuses text carrying a WebDriver special-key code point
   (U+E000–U+E05D), which the driver would press as a key.

   A rich editor that paints its own surface takes input in an editing host it
   keeps out of sight — Google Docs types into a zero-size `contenteditable`
   inside `iframe.docs-texteventtarget-iframe` — which the visibility checks
   refuse. A `write-text` or `press-key` rule with `hidden_editor: true` admits
   a hidden or zero-size `contenteditable` that its `label` (or `field_ids`)
   names. Only an editing host qualifies, never an `<input>`/`<textarea>`
   (a hidden form field is the classic honeypot, and is submitted with its
   form), and decoy, disabled and readonly ones still refuse. Reach it with
   `switch_to_frame`; since Docs keeps that frame zero-size, the rule must also
   name it in `hidden_frames` — `switch_to_frame` refuses a hidden frame
   otherwise, because a frame the human cannot see is a common way to slip
   content past them. Scope it all to one document:

   ```yaml
   click:
     docs.google.com:
       - path: ['^/document/d/DOCUMENT_ID(/.*)?$']
         label: '(?is)(edit|insert|(editing|suggesting)\b.*|find and replace|replace|comment|reply|cancel)'
   write-text:
     docs.google.com:
       - path: ['^/document/d/DOCUMENT_ID(/.*)?$']
         label: '(?i)(find|replace with|comment|reply)'
       - path: ['^/document/d/DOCUMENT_ID(/.*)?$']
         label: '.*'
         hidden_editor: true          # the text-event target
   press-key:
     docs.google.com:
       - path: ['^/document/d/DOCUMENT_ID(/.*)?$']
         label: '.*'
         hidden_editor: true
         hidden_frames: ['iframe.docs-texteventtarget-iframe']
         keys: ['Enter', 'Escape', 'Tab', 'ArrowRight', 'End', 'Control+Home',
                'Shift+ArrowLeft', 'Control+Shift+ArrowLeft', 'Backspace',
                'Control+h', 'Control+Alt+m', 'Control+Alt+z']
   ```

4. **allowed upload locations** — a fourth layer that exists for `upload_file` alone, because
   that action is the one that reads **your filesystem** and sends the bytes to a
   website. `allowed_upload_locations` lists the directories a file may be taken from, and is
   required: with none configured nothing is uploadable, including in an
   `allow_all` profile. It is deliberately not per-host — it bounds what may
   leave the machine at all, independently of where it is going. A path is
   expanded and fully resolved before it is compared, so neither `../` nor a
   symlink planted inside one reaches outside it. The resolved path is what the
   browser is handed, so the path that was checked is the path that is sent. The
   file's *contents* are not pinned: whoever can write inside an allowed location
   can still change the file between the check and the browser reading it.
   The file must also fit a size cap: the top-level `max_upload_bytes` (1 MiB when
   absent), or, for a control an `upload-file` rule with its own `max_bytes`
   admits, that rule's cap — the way to let one page take a video without raising
   the cap everywhere. Rules are additive, so when several admit the same control
   the largest cap wins (`max_bytes` raises the cap; it cannot tighten a control
   a broader rule also admits). The size is read when the upload is checked, so
   it is a sanity bound, not a guarantee against a writer of the location:

   ```yaml
   max_upload_bytes: 1048576        # optional; the default shown
   upload-file:
     www.tiktok.com:
       - path: ['^/tiktokstudio/upload$']
         label: '.*'
         max_bytes: 104857600       # 100 MiB, for this rule only
   ```


To refresh the Tranco snapshot, use `python3 setup/fetch_tranco.py` and restart the MCP server.

### When a write is refused as not a clickable or focusable control

Past the host check, `click` and `press_key` can refuse a target at two different
gates (numbered as in `browden/mcp/validator/write_gates.py`), and only one of them is
the allowlist's to fix:

- **No rule names it (Gate 3).** `no press-key rule authorizes key 'Enter' on this
  control for host/path` or `control text does not match any click label configured
  for host/path`. The element is fine; add or widen a rule.
- **The element itself fails the integrity check (Gate 2).** `selected element is not
  a clickable control (or is a hidden/disabled/decoy element)` or `selected element is
  not a focusable control (or is a hidden/disabled/decoy element)`. **No allowlist
  rule waives this.** A rule's `path`, `label` and `keys` are consulted only after the
  element has passed, so adding a rule for the page changes nothing. This is the
  mistake to avoid: the text reads like a missing permission, and it is not one. (The
  message does not say *which* property failed; the lists below are the checks.)

Gate 2 judges the element and the page's own markup, never intent. For `click` the
element must be a `<button>`, `<a>`, `<input type=submit|button>`, a `role` in
`button` / `menuitem` / `menuitemradio` / `menuitemcheckbox` / `option` / `tab` /
`treeitem`, or a `<label>` bound to a radio/checkbox. For `press_key` it must be natively focusable (`<input>`, `<button>`,
`<select>`, `<textarea>`, an `<a>` with `href`), a `contenteditable`, or carry a
`tabindex` (any value, `-1` included). **A `role` does not make an element
focusable**: a `<div role="option">` or `<div role="menuitem">` with no `tabindex` is
refused by `press_key` however it is allowlisted. For both, `aria-hidden`, `hidden`,
`disabled` / `aria-disabled`, inline `display:none` and agent-targeted decoy markup
refuse, and so does a target that is not actually displayed when the action runs,
as the rows of a closed listbox usually are not. An `allow_all` profile keeps all of
it. The one rule flag that touches Gate 2 is `hidden_editor: true` (which `allow_all`
carries): it excuses the *visibility* check for a hidden `contenteditable` editing host
(Google Docs, above), and never makes a non-focusable element focusable.

**Driving an ARIA composite widget (combobox, listbox, menu, tab strip, tree, grid).**
These widgets keep keyboard focus on one *owning* control and move a pointer over the
entries, `aria-activedescendant`, instead of focusing each of them. The entries are
therefore exactly what Gate 2 refuses for `press_key`, and the owner is exactly what it
accepts. A review-rating filter on a product page (Yotpo, observed on huckberry.com)
is the worked case:

```html
<div role="combobox" tabindex="0" aria-haspopup="listbox" aria-expanded="false"
     aria-controls="dropdown-…" aria-activedescendant="…-option-5">…</div>
<!-- in the listbox it owns: -->
<div role="option" aria-label="Filter reviews by 1 star">…</div>   <!-- no tabindex -->
```

`press_key` on the `role="option"` row is refused; `press_key` on the `role="combobox"`
is accepted, and so is the whole selection, driven from the owner:

1. `press_key` `Enter` on the combobox to expand it. Read it back and check
   `aria-expanded` is now `"true"`; if it is not, nothing opened, and further keys
   would be sent into a closed widget.
2. `press_key` `ArrowDown` / `ArrowUp` to move `aria-activedescendant` onto the option
   you want, re-reading the attribute after each press rather than counting presses.
   Many listboxes wrap, so `ArrowUp` from the top lands on the **last** option, which
   is often the cheapest way to reach it.
3. `press_key` `Enter` to commit the highlighted option.
4. `invalidate_dom_cache`, then read the widget again. A write drops the snapshot,
   but a widget like this re-renders in place and not necessarily before the next
   read (see [Reading the DOM](#reading-the-dom)), so a read taken right after the
   commit can still show the old list, and a selector that matched a child of the
   old list may no longer match anything. Re-select from the fresh read.

Each press is its own Gate 3 decision, against the **combobox** and the key, so the
rule must list all three keys, and its `label` is matched against the owner, not the
option. The owner's own text usually shows the current selection and so changes at
step 3; match a stable `aria-label`, or use `'.*'`:

```yaml
press-key:
  www.example.com:
    - path: ['^/products/.*']
      label: 'COMBOBOX_LABEL_REGEX'      # the combobox's label, not an option's
      keys: ['Enter', 'ArrowUp', 'ArrowDown']
```

Because the gate sees the combobox and never the option the arrows land on, a rule
like this lets the agent commit *any* option of that widget; it cannot name one. That is
a decision about the widget, so make it knowingly. Nothing here widens authority:
Gate 2 still refuses the options, and each press on the owner is a fresh Gate 3
evaluation.

`click` is the other route, and it is gated differently: Gate 2 does accept
`role="option"`, so while the rows are displayed a `click` rule whose `label` fully
matches a row's text or `aria-label` can authorize one, and that rule *can* name which
options are allowed. Rows inside a closed (undisplayed) listbox are refused, so expand
it first (step 1). Whether a given widget answers a pointer click on its rows, rather
than only keys, is the page's business.

The same shape turns up wherever the visible affordance is itself neither a control
`click` accepts nor focusable. Opening a result leg on Google Flights is `press_key`
`Enter` on the focusable overlay, because `role="link"` is not a control `click`
accepts either. When a write is refused at Gate 2, look for the focusable element that
owns, or sits over, the thing you wanted, and drive that.

### Scoping rules to a profile

All three layers can be scoped to a single **[profile](#profiles)** — the Chrome
`--user-data-dir` that holds one browsing identity's cookies, extensions and
logins. Without that, loosening a rule for one kind of work loosens it for the
browser holding your real sessions too.

A `profiles:` block takes the *same* rule vocabulary, keyed by profile directory:

```yaml
denylist:                                   # global: the floor every profile gets
  "*": ['^/(account|settings)/security.*']
read:
  tranco: {enabled: true, top_n: 1000000}

profiles:
  ~/.cache/browden/chrome-profile:          # the credentialed profile: narrow
    description: Holds real logins. Use for Splitwise; read-mostly.
    click:
      secure.splitwise.com:
        - path: ['^/expenses.*']
          label: 'Save'

  ~/.cache/browden/chrome-research:         # a scratch profile: everything, here
    description: Scratch profile, no logins. Use for open-ended research.
    allow_all: true
```

- **`description` tells the agent what a profile is for.** The `list_profiles`
  tool returns each profile's `profile_dir` with its `description` copied
  verbatim, and the server instructions tell the agent to call it before
  opening a tab. It is optional and gates nothing; when present it must be a
  non-empty string.

- **A profile's rules are additive over the global ones.** A profile with no
  entry gets exactly the global rules — so a config written before this existed
  behaves identically — and widening one profile never widens another.
- **The denylist is unioned and still wins**, global entry or profile entry.
- **`read` settings are inherited** unless the profile restates them, so a
  profile can move `top_n` (or drop the popularity net *for itself*) without
  repeating the rest.
- **Keys are canonicalized** the way a caller's `profile_dir` is, so
  `~/.cache/browden/p` and its resolved path are one profile. A *relative* key
  is refused at load — it would depend on the server's working directory. A
  profile directory that doesn't exist yet is fine; Chrome creates it on first
  launch.
- **`infra` stays global** (one process, one set of caps) and is rejected inside
  a profile block rather than silently ignored.
- Edits hot-reload like every other rule, including for profiles already driving
  a live Chrome.

**`allow_all: true`** is the shorthand for "this is a scratch profile: let the
agent work in it" — every write action on every page, and every read of a host
the read gate would otherwise *rank*. Two things it deliberately keeps:

- **The Tranco net stays on** (turned on for that profile even if the global
  config had it off). Broad browsing across established sites is the low-risk
  case that motivates the flag; an unranked host — a typosquat, a domain
  registered yesterday, a paste site reached from a search page — still takes a
  deliberate act: `read: {tranco: {enabled: false}}` in the same block, or a
  named override.
- **The scheme gate is unmoved.** `file://` and plaintext `http://` are admitted
  only for a host named *explicitly* in `website_overrides`, which `allow_all`
  never does.

`press_key` under `allow_all` may send **every key and chord** — character keys,
editing keys, shortcuts, and `Control+v` / `Meta+v`, which **pastes this
machine's clipboard into any page the profile opens**. That was a deliberate
choice for scratch profiles; keep the clipboard free of secrets while one runs.
The element-integrity checks on the target still apply.

The denylist still vetoes everything under it, and `allow_all` is only valid
inside a profile — it describes one browsing identity, never all of them.

### Protecting browden's own files

The policy only holds if the agent can't rewrite it. That means the allowlist,
the Tranco/PSL snapshots next to it, *and* browden's source — an agent that edits
any of them widens its own access. Setup prints both steps at the end:

1. **Deny agent edits to every browden file** (`~/.browden/**` and the install
   tree) in your agent's settings — `"ask"` if you'd rather approve each edit,
   never auto-approve.
2. **Lock them down at the OS level.** Permission rules only gate the agent's
   *file* tools; any shell it runs (`Bash`, `python -c`, `sed -i`) writes to them
   directly, and command rules are trivially rephrased around. Make the files
   root-owned and read-only instead — browden only ever reads them:

   ```bash
   sudo chown -R root:root ~/.browden
   sudo find ~/.browden -type d -exec chmod 755 {} +   # +x = traverse, keep it
   sudo find ~/.browden -type f -exec chmod 444 {} +   # data, never executable
   ```

   Afterwards, refreshing the snapshots takes `sudo`.

### Sample allowlists
- [`read_only_on_popular_websites.yaml`](configs/samples/read_only_on_popular_websites.yaml) — the shipped default: Tranco reads, no writes.
- [`allow_grocery_cart_manipulation.yaml`](configs/samples/allow_grocery_cart_manipulation.yaml) — a worked example enabling `click`/`write-text` on a few storefronts.
- [`allow_label_activation.yaml`](configs/samples/allow_label_activation.yaml) — `click` a `<label>` to drive a radio/checkbox the page hid in CSS, authorized by the label's own visible text.
- [`allowlist-read-deny.yaml`](configs/samples/allowlist-read-deny.yaml) — a fully-commented tour of the read/deny system.
- [`profile_scoped_rules.yaml`](configs/samples/profile_scoped_rules.yaml) — scope rules per browser profile: a narrow credentialed profile, an `allow_all` scratch profile, a dev-server profile.
- [`allow_iframe_access.yaml`](configs/samples/allow_iframe_access.yaml) — read and act inside same-origin `<iframe>`s: frames are judged by their own URL under the usual read and write rules, and cross-origin frames stay refused however readable.
- [`allow_press_key_activation.yaml`](configs/samples/allow_press_key_activation.yaml) — enable `press-key`: pick a keyboard-operable result row with Enter and the arrows.
- [`allow_google_docs_suggestions.yaml`](configs/samples/allow_google_docs_suggestions.yaml) — suggested edits, inserts, comments and replies on one Google Doc: `click` on ARIA menu entries, `hidden_editor` typing and `press-key` chords in the text-event iframe, all scoped to a single document path.
- [`allow_receipt_upload.yaml`](configs/samples/allow_receipt_upload.yaml) — enable `upload-file`: attach a local receipt to a Splitwise expense, bounded by `allowed_upload_locations`.
- [`allow_local_file_reads.yaml`](configs/samples/allow_local_file_reads.yaml) — opt `file://` local-file reads in (scoped by path).
- [`allow_localhost_dev_server.yaml`](configs/samples/allow_localhost_dev_server.yaml) — read a local `http://localhost:PORT` dev server.


## Technical design

The agent never touches Chrome directly. Every tool call crosses the same
audited path: the **MCP server** validates and routes it, a per-profile
**session** serializes it onto the **backend**, and only the backend speaks to
Chrome (over the DevTools protocol on a private debugging port). The agent only
ever sees the tools and their JSON results.

```mermaid
sequenceDiagram
    actor Agent as LLM agent
    participant MCP as MCP server (MCPServer)
    participant Store as SessionStore
    participant Session as Session (per profile)
    participant Backend as Chrome backend
    participant Chrome as Chrome (real profile)

    Agent->>MCP: navigate(url, id)  · via SSE/stdio
    MCP->>MCP: validate_url(url) against the allowlist
    MCP->>Store: route(id)
    Store-->>MCP: session_handle, tab_id
    MCP->>Session: session_handle.navigate(url, tab_id)
    Note over Session: one driver op at a time<br/>(off the event loop)
    Session->>Backend: drive.navigate(url, tab_id)
    Backend->>Chrome: DevTools/CDP on the debug port
    Chrome-->>Backend: rendered page
    Backend-->>Session: TabInfo / parsed DOM
    Session-->>MCP: JSON (with id)
    MCP-->>Agent: result
```

Key points of the flow:

- **The MCP process** owns policy (URL allowlist, write-action gating) and the
  set of sessions. It resolves a request's `profile_dir` to a concrete path,
  builds a backend for it, and hands that to the session store.
- **The session store** keeps one **session** per profile and routes each tab
  `id` (a `<profile>-<handle>` composite) back to the session that owns it.
- **The session** is the async coordinator: it runs the synchronous, non-thread-
  safe Selenium backend off the event loop, one operation at a time, and manages
  the per-tab DOM cache and idle-tab cleanup. Cleanup is a background pass on a
  timer (`infra.reap_interval_seconds`, 2h by default) — never work done on a
  tool call — that closes tabs the agent hasn't touched in an hour and forgets
  tabs the human closed in the browser. A tab is therefore closed between 1h and
  1h + one interval after its last use; only *agent* activity counts as use.
  The same tick also restarts a Chrome that was **updated under it**: a package
  upgrade replaces the binary on disk but not the browser already running, which
  keeps the old version (and its unpatched holes) until it exits. When the
  version the running Chrome reports differs from what the binary's `--version`
  prints, the tick stops it (never mid-request: it takes the driver lock) and
  drops its tabs; the next launch runs the new version. Every tab of that
  profile closes with it, along with logins held only in session cookies. Turn
  it off with `infra.auto_restart_on_chrome_update: false`. Not on Windows,
  where Chrome's `--version` prints nothing.
- **Navigation is bounded.** `navigate` and `force_reload_tab` return when the
  page's **load event** fires — every subresource in, not merely the document
  parsed. A page whose load event never fires is ordinary (one dead tracking
  pixel, one hung ad iframe), and since the driver lock is held for the whole
  navigation, an unbounded wait froze every other request on that profile with
  `browser session busy`. So the wait is capped by
  `infra.page_load_timeout_seconds` (**15 s** by default; Chrome's own default is
  the W3C 300 s). The cap is re-read on every driver hand-out, so an edit reaches
  a session already running. On expiry the tool returns an error naming the page
  title, the document's `readyState` and the subresources still outstanding, with
  `load_timed_out: true` — and the tab is left **on** the page, with its landing
  re-gated and its cached snapshot dropped exactly as a completed navigation
  does, so a read may well still work and an off-allowlist landing is still
  bounced. Raise it for a genuinely slow page on a slow link. See
  [`docs/design/page-load-timeout.md`](docs/design/page-load-timeout.md).
- **The backend** is the only code that imports a browser library. It launches
  Chrome *itself* — a plain `google-chrome --user-data-dir=… --remote-debugging-
  port=…` subprocess — and *attaches* Selenium over the DevTools port. It
  deliberately avoids letting ChromeDriver spawn Chrome, because ChromeDriver
  injects automation switches (`--enable-automation`, `AutomationControlled`)
  that set `navigator.webdriver = true` and show the "controlled by automated
  software" banner. Launching Chrome ourselves keeps the window
  indistinguishable from an ordinary, human-run browser.

## Installation reference

`python3 setup/onetime_setup.py` creates a venv at `.venv` and installs browden
into it (via `uv sync --frozen`, pinned by the committed `uv.lock`; falls back
to stdlib `venv` + `pip` when uv is absent), copies the sample
allowlist to `~/.browden/allowlist.yaml` (never overwriting an existing one),
fetches the Tranco snapshot next to it, and prints the JSON block to add to your
agent plus the hardening steps in
[Protecting browden's own files](#protecting-browdens-own-files). It's
idempotent, and **defaults to stdio** (shown in
[Quick start](#quick-start)) — pass `--mode service` for the persistent SSE
service below.

Useful flags: `--mode` (`stdio` default, or `service`), `--config-dir`, `--venv`
and `--python` (use your own interpreter and skip venv creation), `--display`,
and — for service mode — `--port` and `--service-name` (stand up a second
instance without touching the first).

### Background service over SSE

Runs browden as a background service via the host's **native service manager** —
systemd (Linux), launchd (macOS), or Task Scheduler (Windows) — so the Chrome
session stays warm across agent restarts, serving SSE on port **22001** pinned to
the venv.

```bash
git clone --branch stable https://github.com/nishantsny/browden.git
cd browden
python3 setup/onetime_setup.py --mode service
```

The same command works on all three platforms — each writes its native
service description:

| OS | Service manager | What gets written |
| --- | --- | --- |
| Linux | systemd (user) | `~/.config/systemd/user/<name>.service` |
| macOS | launchd | `~/Library/LaunchAgents/<name>.plist` |
| Windows | Task Scheduler | a logon-triggered task running a windowless launcher |

(Chrome is located on `PATH`, then at the OS's canonical install location — macOS
`/Applications`, Windows `Program Files`; point `BROWDEN_CHROME_BINARY` at it if
it lives elsewhere.)

Then paste the printed block into your agent's MCP config:

```json
"mcpServers": {
  "browden": {
    "type": "sse",
    "url": "http://127.0.0.1:22001/sse"
  }
}
```

<details>
<summary><b>Refreshing the allowlisted domains</b></summary>

The Tranco top-sites list the read allowlist uses is an offline snapshot fetched
into your config dir next to `allowlist.yaml` (not committed), so it doesn't
update on its own. Refresh it, then restart the service to load the new list:

```bash
python3 setup/fetch_tranco.py                    # re-download the top-1m snapshot
systemctl --user restart browden.service   # reload it into the running server
```

`fetch_tranco.py` writes the snapshot into your config dir (`~/.browden` by
default) — the very file the server reads — so the restart is all it takes to load
the new list. Pass `--top-n N` to keep a different number of domains, `--config-dir`
if you installed elsewhere, and use your own `--service-name` in the restart if you
installed under one. (If you instead
did a non-editable install, point `--out` at that copy, or reinstall.) On the
default stdio setup there's no service to restart — just restart your agent, which
relaunches the server on its next call.

</details>

<details>
<summary><b>stdio config notes</b> — allowlist fallback &amp; DISPLAY</summary>

stdio is the default the [Quick start](#quick-start) sets up; the block it prints
looks like:

```json
"browden": {
  "command": "/path/to/browden/.venv/bin/python",
  "args": ["-m", "browden.mcp.server", "--allowlist", "/home/you/.browden/allowlist.yaml"],
  "env": { "DISPLAY": ":0" }
}
```

`--allowlist` is optional (it falls back to `~/.browden/allowlist.yaml`
then the repo sample). `DISPLAY` is only needed when launching headed Chrome
from a non-graphical parent process. Restart the agent to register the server.

</details>

## Development

Requirements: Python ≥ 3.11 and Google Chrome on the host. Runtime deps are
`mcp[cli]`, `selenium` (bundles Selenium Manager, so ChromeDriver auto-
downloads), `beautifulsoup4`, `pyyaml`, `publicsuffix2`, and `ada-url` (a
WHATWG-conformant URL parser — the gate has to read a URL the way the browser
reads it, and `urllib.parse` does not; see `browden/common/url.py`).

```bash
uv sync --extra dev                     # locked install from uv.lock (or: python -m venv .venv && pip install -e ".[dev]")
uv run pytest test/unit/                # never launches a browser
uv run pytest test/e2e/                 # drives a real Chrome
BROWDEN_HEADLESS=1 uv run pytest test/e2e/   # on a machine with no display
```

Dependency versions are pinned in the committed `uv.lock`; `uv sync` installs
exactly that set. After changing dependencies in `pyproject.toml` — or bumping
`version` — run `uv lock` and commit the updated lockfile (CI installs with
`--locked` and fails on drift).

The e2e suite renders inline `data:` pages in a throwaway profile (no network,
no allowlisted host) and includes a harness that stands the real MCP server up
on an ephemeral port. The same suites run on every push/PR via the
[`e2e` workflow](.github/workflows/e2e.yml).

**[`DEVELOPMENT_GUIDE.md`](./DEVELOPMENT_GUIDE.md) is the guide to making a
change here** — the branch-to-merge loop, which layer a test belongs in, the
[review rules](./review_rules/README.md) to read once before reviewing a diff,
and the worktree lifecycle (create one per change, delete it when its PR
merges). [`CONTRIBUTING.md`](./CONTRIBUTING.md) covers issues, scope and
releases.

## Future work

- **Non-Chromium browsers** — extend the `WebNavigatorBackend` interface beyond
  Selenium/Chrome (e.g. Firefox) so the same guarded tool surface drives other
  engines.
- **Expose debugging APIs** — surface read-only console, network, and performance
  signals (browser logs, request/response metadata) so an agent can inspect a page,
  not just read its DOM.
- **Expose more write actions** — grow the gated write surface beyond `click`,
  `insert_text`, `press_key` and `upload_file` (e.g. select/checkbox), each held
  to the same allowlist-and-label policy.

All feedback is welcome — please [open an issue](https://github.com/nishantsny/browden/issues).

## Attribution

The read allowlist's default top-sites list is the **Tranco** ranking — fetched
at setup time, **not** redistributed in this repo:

> V. Le Pochat, T. Van Goethem, S. Tajalizadehkhoob, M. Korczyński, W. Joosen.
> *Tranco: A Research-Oriented Top Sites Ranking Hardened Against Manipulation.*
> NDSS 2019. <https://tranco-list.eu>

Tranco aggregates several upstream rankings whose licenses govern the resulting
data — notably **Majestic** (CC BY 3.0) and **Chrome UX Report** (CC BY-SA 4.0),
which require attribution, and **Cloudflare Radar** (CC BY-**NC** 4.0), which is
**non-commercial**. Because the default combined list may include the NC/SA
sources, if you intend **commercial** use, generate a list restricted to
permissively-licensed sources at <https://tranco-list.eu/configure> and pin its
permanent list ID via `fetch_tranco.py --url <permalink>` — which also makes your
allowlist reproducible. This is attribution guidance, not legal advice.

## License

[Apache License 2.0](./LICENSE) — a permissive license with an explicit patent
grant. You can use, modify, and redistribute browden, including in proprietary
products, provided you preserve the license and attribution notices. This
governs browden's code; the Tranco data carries its own terms (see
[Attribution](#attribution)).
