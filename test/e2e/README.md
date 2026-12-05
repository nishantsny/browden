# End-to-end test suite

Every test here drives **real headless Chrome** (and, for the server-level
tests, a **real MCP server subprocess**), so the whole chain runs the way the
deployed service does. The deploy smoke test (`~/scripts/deploy.sh`) runs this
entire directory (`pytest test/e2e`) after every restart, so anything added here
is automatically part of the post-deploy gate.

Run locally with headless Chrome:

```bash
BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e -q
```

All tests are **offline and deterministic**: pages are inline `data:` documents,
a temp `file://`, or an in-process `http.server`; the snapshots setup would
otherwise fetch (Tranco, the public suffix list) are pre-seeded; and the few
"allowed" made-up hosts merely fail DNS, which is asserted as
`net::ERR_NAME_NOT_RESOLVED` — a message only reachable *past* the read gate,
so it is a positive signal that the gate admitted the URL rather than the
absence of a refusal.

## What belongs here

**If a test's assertion path never loads a page, it is not an e2e test.** A gate
decision is a pure function of `(rules, url, node)`; once a node is captured,
real Chrome contributes nothing to the verdict, so it belongs in
`test/unit/mcp/validator/` (real rules) or over `test/unit/mcp/gated_fakes.py`
(canned URL, real gate, real rules). Keep **one** end-to-end smoke per wiring
path — YAML → loader → policy → server → browser — rather than one per verdict:
the smoke proves the chain, the unit tests prove the table.

What earns a place here is what only a real browser can establish: live
visibility and layout, real cross-origin / `srcdoc` / opaque origins and
frame-context resets, `send_keys` into a non-displayed `<input type=file>`,
`multiple`-input append semantics, ChromeDriver's own error messages and
classes, Chrome's last-window guard, real cookie jars, real `/proc` argv, real
orphaned processes after a signal, real PNG pixels, the per-session driver
lock's content cross-talk, and the page-load-abort timing fields.

Before adding or changing a test here, read
[`review_rules/`](../../review_rules/README.md) once —
`e2e-must-load-a-page`, `assert-refusals-positively`,
`no-unconditional-sleeps` and `parametrize-near-twin-tests` all exist because of
findings in this directory.
[ADR 0001](../../docs/adr/0001-e2e-test-reconciliation-and-review-rules.md)
records why the suite is shaped this way;
[`docs/measuring-e2e-runtime.md`](../../docs/measuring-e2e-runtime.md) is how to
measure what it costs.

## Test inventory

| File | Layer | What it covers |
| --- | --- | --- |
| `test_tabs.py` | backend | `navigate` reuses the active tab and `current_url` reflects the load; `select_tab` really moves the driver's window focus |
| `test_screenshot.py` | backend | screenshot returns real PNG bytes (only real Chrome renders pixels) |
| `test_page_snapshots.py` | backend | one-script URL+HTML atomicity (`docs/design/gate-atomicity.md`); the **live** match count the write gates rest on; ChromeDriver's own invalid-selector message and class; a real click firing `onclick`; a stale ref raising instead of landing on its replacement |
| `test_dom_queries.py` | session-mgr | the live chain smoke: real Chrome's snapshot HTML parses and queries, through every read entry point, on one tab |
| `test_dom_cache_invalidation.py` | session-mgr | the two facts no fake produces: Chrome's snapshot returns the JS-**mutated** DOM, and invalidate re-reads where force_reload re-fetches (so JS-built state survives one and not the other) |
| `test_insert_text.py` | session-mgr | write-text `clear()`+`send_keys` replaces rather than appends, on an input and a textarea |
| `test_anchor_click.py` | session-mgr | a real Selenium click on `<a href="javascript:void(0)">` fires its onclick |
| `test_label_activation.py` | session-mgr | clicking a `<label>` activates its hidden input (issue #146); the hidden input itself stays unreachable to `click` and `press_key` |
| `test_press_key.py` | session-mgr | WebDriver modifier down/up sequencing and **release**; `press_key` reaching a `<li tabindex>` click cannot; the three focus-theft guards (same document, parent frame, modifier keydown) with a positive control |
| `test_upload_file.py` | session-mgr | `send_keys` loads a file and fires `change`; it works on a **non-displayed** input at full size (W3C `strictFileInteractability` off — a Chrome upgrade flipping it breaks every YouTube/TikTok upload); a `multiple` input appends unless cleared |
| `test_iframe_inspection.py` | session-mgr | reads see only the focused document; Chrome resets frame context on `switch_to.window`, so the backend must replay the frame path |
| `test_iframe_gates.py` | MCP server | frame focus really moves and returns; a real cross-origin child refused **after** the switch with focus restored; a frame judged by the tab's own profile; an ancestor moved cross-origin losing the frame; a **write** judged by the frame's URL, not the top page's; inherited origins (`srcdoc`, script-written `about:blank`, zero-size); opaque sandboxed origins; the hidden-frame opt-in and what `allow_all` does and does not relax |
| `test_incognito_tabs.py` | session-mgr | real cookie jars: isolation both ways; two incognito tabs share one jar that dies with the last of them; an incognito tab is still governed by the profile's read gate |
| `test_list_tabs_h2.py` | session-mgr + MCP server | Chrome quits when its only window closes, so the last tab is hidden rather than closed; a tab gone mid-hold counts as closed (real `NoSuchWindowException`); through the real server, a tightened allowlist closes a now-off-list tab |
| `test_tab_cap_reclaim.py` | session-mgr | hitting the tab cap sweeps idle tabs and the retry really gets capacity back, past the last-window guard |
| `test_resource_caps.py` | MCP server | the tab cap binds and surfaces as an `error` dict, not an MCP protocol error; the session cap counts live sessions, so a reused profile burns no slot |
| `test_relaunch_tab_bookkeeping.py` | session-mgr | **a relaunch's own window**: the launch's window becomes the tab the agent asked for, so a cap of 1 is usable, a relaunch at a cap of 1 doesn't wedge the session (#212), and repeated relaunches never grow the window count |
| `test_idle_reaper.py` | session-mgr | the reaper's real timer closes an idle tab in Chrome and spares a used one |
| `test_software_webgl.py` | session-mgr | the flag follows the key on the **real process** (`/proc` argv, off→on→off); the replaced session still drives; a push really kills the old Chrome and forgets its tabs |
| `test_restart_on_chrome_update.py` | session-mgr | a tick restarts Chrome once the installed version changes — the running driver's version against the binary on disk, via a `BROWDEN_CHROME_BINARY` wrapper only possible e2e |
| `test_sigterm_reaps_chrome.py` | MCP server | signalling the server pid **alone** reaps its Chromes (#183: `atexit` is skipped on a signal's default disposition, orphaning a `SingletonLock`) |
| `test_page_load_timeout.py` | backend | a page whose load event never fires is cut short rather than blocking for chromedriver's 300s default, and the tab is left readable |
| `test_read_scheme_gate.py` | MCP server | the grants that are **exercised**, not merely adjudicated: a `file://` opt-in really loads and reads back (path-scoped); a localhost plaintext dev server likewise; `about:blank` readable *and surviving* `list_tabs` under a deny-all policy |
| `test_page_scoped_rules.py` | MCP server | a `match_on: url` hash route survives the real load with its fragment intact and re-gates clean; a click label scoped to its page |
| `test_profile_scoped_rules.py` | MCP server | two concurrent real profiles, one policy: the same button allowed in one and refused in the other; a per-profile rule added live takes effect with no restart; `list_tabs` keeps a tab only its own profile may read; a real 302's **landing** re-gated against the tab's own profile |
| `test_gdocs_suggestions.py` | MCP server | a Google-Docs-like page (`pages/gdocs_like.html`): `click` on Closure-style `role=menuitem(radio)` entries that react only to mouse events; find-and-replace by menu and by `Control+h`; keys and text into a zero-size contenteditable inside a zero-size script-written iframe; replies on cards; an entry in a `display:none` menu refused by the **live** visibility check; a cross-domain embed refused with focus rolled back to the top; a frame that moves cross-domain **after** entry |
| `test_allowlist_reload.py` | MCP server | **live reload**, all three directions on one server at a 0.2s interval: a tightening edit refuses (killing any memoized `PopularityAllowlist.contains` allow), a loosening edit admits again, and a corrupt save keeps the last-good policy without stopping the poller |
| `test_sample_configs_boot.py` | MCP server | the sample the installer writes boots a real server process — `main()`'s `ConfigError` → `parser.error` → non-zero exit wiring |
| `test_mcp_endpoint.py` | MCP server | the tool-name set, over the **real SSE socket transport** in a real subprocess, plus MCP image content-block encoding for a real PNG |
| `test_mcp_concurrent_profiles.py` | MCP server | two clients / two profiles: isolation, id namespacing across profiles, cross-profile `list_tabs` aggregation, id-only routing, and the garbage-id error envelope |
| `test_concurrent_requests_one_session.py` | MCP server | **driver lock**: 10 tabs in ONE session, read all at once — each returns its own document (without the lock, reads steal each other's focus; documented 6/10 failures) |
| `test_navigate_latency_budget.py` | MCP server | order-of-magnitude latency regressions that actually shipped (#182 / #180 / #181), invisible to every outcome-asserting test |
| `test_setup_script.py` | setup | `onetime_setup.py` service mode (needs a systemd **user** session, so skipped on GitHub runners) and stdio mode |

## Notes on duplication

The suite was reconciled against the unit suite in
[ADR 0001](../../docs/adr/0001-e2e-test-reconciliation-and-review-rules.md):
about 42% of cases were duplicates of unit tests or needed no browser. What
remains of the deliberate overlap:

- `test_mcp_concurrent_profiles.py` (full MCP server) and
  `test_concurrent_requests_one_session.py` (one session) cover the two halves
  of the concurrency contract: requests on **different** profiles stay
  independent, requests on the **same** profile serialize instead of racing.
  The former backend-level `test_concurrent_profiles.py` was deleted — it
  advertised parallelism but asserted no timing at all, so a regression
  serializing every profile behind one global lock would still have passed it,
  at a cost of five simultaneous Chrome launches.
- `test_resource_caps.py` and `test_tab_cap_reclaim.py` both touch the tab cap,
  at different layers and for different claims: the error envelope through the
  real server, versus idle reclaim needing a clock seam a subprocess cannot
  offer.
- `test_software_webgl.py`'s push test and `test_restart_on_chrome_update.py`
  both kill a real Chrome and forget its tabs, triggered by different config
  keys. The third copy (a webgl reaper tick) was dropped.
