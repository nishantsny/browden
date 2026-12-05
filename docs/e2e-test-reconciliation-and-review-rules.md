# Reconcile the e2e suite against the unit suite, and write the review rules down

- **Status:** accepted
- **Date:** 2026-12-05
- **Supersedes / superseded by:** —

## Context

The e2e suite had grown to **210 collected cases taking 1346.57s (22:26)** on the
deploy box. It gates every push and PR, so that is a cost paid on every change,
forever.

A five-way review of the suite — one reviewer per group, no tests executed —
inventoried every test function and tagged it. The headline finding:

> **~85 of ~200 cases (42%) were duplicates of unit tests, or needed no browser
> at all.**

The cause is structural rather than careless. A gate decision is a pure function
of `(rules, url, node)`. Once a node has been captured, real Chrome contributes
nothing to the verdict — but the e2e suite re-ran much of the decision table
through a browser anyway. `test/unit/mcp/validator/test_write_gates.py` alone
holds 131 tests over the same real rules, and the review found verbatim twins
for most e2e refusals.

Three further findings mattered independently of runtime:

1. **Some negative assertions could pass while the behaviour was broken.** Tests
   asserting a refusal as `assert "cross-origin" not in msg` or
   `assert not await _navigate_refused(...)` are satisfied by *any* unrelated
   failure — a renamed tool, a missing selector, a server that died at startup.
   These were security gates whose tests reported that a frame-origin check, a
   scheme check and a PSL reduction held, when all they had observed was that
   something went wrong in a different way.
2. **`test/e2e/README.md` claimed "All tests are offline and deterministic."
   That was false.** `test_setup_script.py` downloaded
   `https://publicsuffix.org/list/public_suffix_list.dat` and asserted its
   checksum, so it hard-failed with no network.
3. **A build-gating wall-clock assert was set about 2x above the noisiest
   measurement in the suite** — an 8.0s budget covering a full Chrome launch.

The mechanical tell that unified most of the waste turned out to be a single
question: **if a test's assertion path never loads a page, it is not an e2e
test.** That one rule caught 9 gating tests, 7 upload refusals, a 12-way
sample-config boot, and several write-gate refusals.

## Decision

### 1. Reconcile the suite, by value over effort

Delete, merge or relocate the duplicated and browser-free tests; fix the weak
assertions regardless of their cost. Coverage moves **down** a layer rather than
away: where a deleted e2e test asserted something the unit suite did not already
cover, a unit test was written at the named boundary first.

The standard for what stays in `test/e2e/` is what only a real browser can
establish: live visibility and layout, real origin boundaries and frame-context
resets, `send_keys` into a non-displayed file input, `multiple`-input append
semantics, ChromeDriver's own error wording and classes, Chrome's last-window
guard, real cookie jars, real `/proc` argv, real orphan processes after a
signal, real PNG pixels, the per-session driver lock's content cross-talk, and
the page-load-abort timing fields.

### 2. Write the review rules down, in the repo

Add [`review_rules/`](../review_rules/README.md): one folder per rule, each
holding `rule.md` (the requirement and the concrete failure it prevents),
`examples.md` (a good and a bad case from this repo) and `for.md` (the globs it
applies to). Seven rules, each earned by a finding in this review:

| Rule | Requires |
| --- | --- |
| `e2e-must-load-a-page` | An e2e test's assertion path must depend on a page that really loaded |
| `assert-refusals-positively` | A refusal is asserted by its own phrase, never as `"x" not in msg` |
| `assert-browdens-behaviour-not-the-fixtures` | Assertions must be able to fail from a browden change |
| `no-unconditional-sleeps` | Tighten the interval and poll to a deadline; never sleep a fixed wait |
| `offline-and-deterministic-tests` | No test reaches the real network |
| `parametrize-near-twin-tests` | Tests differing only in a value are one parametrized test |
| `fake-only-external-boundaries` | Fake the driver, network and clock — never private methods or module state |

A reviewer reads every `rule.md` once at the start of a review, then reads the
diff with all of them in hand.

### 3. Record how the runtime is measured

Add [`docs/measuring-e2e-runtime.md`](./measuring-e2e-runtime.md), with the
command, the conditions a comparable number requires, and a table of recorded
measurements. It lives in this repo because it documents this repo's suite.

## Why these, and not the alternatives

**Why not just run the e2e suite in parallel?** It would hide the problem rather
than fix it, and the suite is not written for it: shared session-scoped server
fixtures, real ports, and a per-profile browser-session lock. It would also keep
paying for tests that assert nothing a unit test does not already assert, and
the duplicated tests would still be read as coverage.

**Why not keep the duplicates "for defence in depth"?** Two reasons. The weak
negative assertions show that an e2e copy can be *worse* than no copy: it
reported a security gate as holding when it had only observed an unrelated
failure. And a duplicate's cost is not neutral — it is minutes on every push,
which pushes people toward skipping the suite, which is the real coverage loss.

**Why rules in the repo rather than in a reviewer's head or a CLAUDE.md?** Every
one of these findings had already been made at least once and then
re-discovered. `for.md` makes a rule addressable to a diff, and `rule.md`'s
**Why** section is what makes a finding reportable as a failure rather than a
preference. Keeping them next to the code means they are versioned with it, and
a new rule has to justify itself against the same bar (step 1 of
`review_rules/README.md`: start from a real finding).

**Why not delete the latency-budget test instead of loosening it?** Its intent
is sound and unique: it is the only test that catches the order-of-magnitude
regressions that actually shipped (#182's 25s portal stall, #180's missing
`page_load_strategy`, #181's 500ms title wait), all invisible to every
outcome-asserting test. The fix is to set the cold budget where it catches those
and nothing else, keep the tight warm/cached budgets as hard asserts, and keep
printing the timing report so gradual drift stays visible.

## Consequences

**Good.**

- The suite collects **101 cases instead of 210** and runs in **752.44s (12:32)
  instead of 1346.57s (22:26)** — 594s saved, -44%, measured on the same host
  under the same conditions and recorded in `docs/measuring-e2e-runtime.md`.
- Eight files are gone and one was relocated — `test_fetch_tranco_pipeline.py`
  faked `urlopen` and never touched Chrome, a server or the network, so it was a
  unit test misfiled in `test/e2e/` and now lives in `test/unit/setup/`.
- Five security-gate assertions that could pass on an unrelated failure now
  assert the positive refusal phrase, or the positive success outcome.
- The README's offline claim is now true.
- The build-gating timing assert is no longer ~2x the cost of the thing it
  measures.
- **The deletions were verified by mutation testing, not by name matching** —
  80 mutations over the removed behaviours, 1 genuine coverage hole found and
  closed. See "Verifying the deletions" below.

**Costs and risks, stated plainly.**

- **This trades confidence for wall-clock.** Every deletion rests on a unit twin
  existing. All 54 twins the review named were checked to exist before anything
  was deleted, and the four facts with no twin got unit tests written first —
  but a *future* deletion of a unit twin will not make the e2e suite go red.
  `docs/measuring-e2e-runtime.md` says to run the unit suite in the same
  sitting for exactly this reason.
- **A merged test is a worse bisect target.** Where two tests became one with a
  second act-and-assert block, a failure now names a larger test. This was
  accepted only where the two shared a whole setup.
- **Dropping a parametrize case assumes the branch analysis is right.** Each
  dropped parameter carries a comment naming why it reached no new branch and
  where its verdict is still pinned, so the reasoning is reviewable rather than
  implicit.
- **The review itself was five independent readings with nothing executed.** It
  was treated as a specification to verify, not to trust: the duplicate claims
  were checked, and one — that the `accept:`/`max_bytes:` loader round-trip had
  no unit twin — turned out to be wrong, so no test was added for it.

## Verifying the deletions: mutation testing

### Why the original check was not enough

The reconciliation above rested on a claim: every deleted e2e test had a unit
twin that covered the same behaviour. That claim was checked by **finding a test
with a matching name** — all 54 the review named do exist. But a name is not
coverage. A twin could assert something adjacent, use a fixture that masks the
regression, or test a weaker version of the property. Nothing had demonstrated
that the twin would actually *fail* if the behaviour broke.

So each removed behaviour was mutation-tested.

### Protocol

For each deleted test, dropped parametrize case and merged-away assertion:

1. Make the **smallest** change in `browden/` that the deleted e2e test would
   have caught — a real inversion or removal of the behaviour (flip a
   comparison, drop a guard, return early, skip a gate call), never a syntax
   error. A mutation that merely breaks imports proves nothing.
2. Run **only the named unit twin**. It must FAIL. If it does, the behaviour is
   genuinely covered a layer down.
3. If the twin passes, run all of `test/unit`. If something else catches it, the
   *mapping* was wrong but coverage holds. If nothing catches it, that is a real
   coverage hole.
4. Revert, and assert `git status --short` is empty before the next mutation.

Where one deleted test asserted several distinct facts, each fact was mutated
separately — one mutation that kills a whole file proves much less than one per
claim. That is why, for example, the deleted `test_psl_read_gate.py` yields four
mutations (PSL reduction, lookalike reduction, bare suffix, and the positive
"a listed domain covers its subdomains") rather than one.

**Three inert control mutations** were included — an unused method added to
`allowlist.py`, to `key_chord.py` and to `schema.py`. All three had to leave the
suite green, and all three did. Without them, a harness bug that reported every
run as a failure would have produced a flawless-looking sheet.

### Results

**80 mutations: 77 behavioural, 3 controls.**

| Outcome | Count | Meaning |
| --- | --- | --- |
| Named twin failed | 69 | The twin is real coverage, not a name match |
| Caught elsewhere in `test/unit` | 5 | The mapping was wrong; coverage holds |
| **Genuine hole** | **1** | Nothing in `test/unit` caught it — fixed, see below |
| Weak mutation, re-done | 2 | My first attempt was too weak; the corrected one is covered |
| Controls (expected to survive) | 3 | All survived, as required |

### The one genuine hole

**`SoupCache.invalidate` dropping every tab's entry instead of the named tab's
passed the whole `test/unit` suite.**

```python
    def invalidate(self, handle: str) -> None:
        self._entries.clear()        # was: self._entries.pop(handle, None)
```

1357 unit tests passed with that in place. Every test in
`test/unit/web_navigator/test_soup_cache.py` uses a **single handle**, so none
of them could observe that invalidating one tab spares the others — and the
deleted `test/e2e/test_dom_cache_invalidation.py::test_invalidate_drops_only_the_named_tabs_snapshot`
had been the only coverage of it anywhere.

The consequence is not a security failure: a cleared cache is re-fetched, so no
gate falls open. It is a silent correctness and cost regression — every other
tab re-fetches and re-parses its page on its next read, including a tab the
agent is mid-way through paginating.

**Resolved by writing the missing unit test**, not by restoring the e2e one:
cache keying is a property of the store, needs no browser to observe, and
`test_soup_cache.py` is where the review itself said it belonged. The fix is
`test_invalidate_drops_only_the_named_tabs_entry`, and the mutation was re-run
afterwards to confirm the new test fails on it — closing the loop rather than
assuming.

### Two mutations that were too weak, and what they showed

Worth recording, because they are the failure mode this exercise is prone to:

- **`invalidate_dom_cache` is not read-gated.** The first mutation added an
  optional `gate=None` parameter that nothing passed, so it changed no
  behaviour and produced a false "hole". Re-done at the layer that actually
  wires the tool (`server.py`), it was caught by
  `test_invalidate_dom_cache_tool_delegates_without_driving_the_browser`.
- **`new_blank_tab`'s incognito default.** Flipping the *session manager's*
  default from `False` to `True` broke nothing — because the MCP tool always
  passes the flag explicitly, making that default unreachable. Flipping the
  **tool's** own default, which is the user-visible contract, was caught.

A mutation that changes no reachable behaviour reports a hole that is not there.
Both are now recorded as covered, at the layer that governs the contract.

### Five mutations whose twin was the wrong one

In these the named twin survived but other unit tests failed, so coverage holds
and only the review's mapping was off. Recorded because the mapping is what a
future deletion would lean on:

| Mutation | Named twin (survived) | What actually caught it |
| --- | --- | --- |
| Denylist veto removed from `ReadPolicy.is_allowed` | `test_ensure_url_allowed_false_under_denylist` | 5 other denylist tests, incl. `test_denylist_vetoes_even_tranco` |
| Page-scope demotion removed | `test_read_overrides_can_path_scope` | `test_override_triumphs_over_tranco_and_can_restrict` |
| `press-key` page selectors ignored | `test_press_key_chord_does_not_leak_to_another_document` | `test_sample_google_docs.py::test_the_selection_keys_pass` |
| Upload size cap lent across rules | `test_the_cap_is_that_of_the_rule_that_admits_the_control` | `test_a_hidden_input_rule_on_a_hidden_control_does_not_borrow_a_label_rules_cap` |
| Frame path kept after retreating to top | `test_retreat_to_top_forgets_the_path` | `test_an_ascent_to_the_top_falls_back_to_current_url_when_script_cant_run` |
| `close_tab` liveness check skipped | (none named) | `test_closing_an_already_gone_tab_reports_it_gone_even_as_the_only_handle` |

### What this does and does not establish

It establishes that for 76 of the 77 removed behaviours, a unit test genuinely
fails when that behaviour breaks — the deletions did not drop coverage, they
relocated it. The remaining one is now covered too.

It does **not** establish that the unit suite is a complete substitute for the
e2e suite. Mutation testing can only probe behaviours that are expressible as a
source change in `browden/`. The items on the keep-list — ChromeDriver
accepting `send_keys` on a non-displayed input, Chrome's last-window guard, real
opaque origins, real PNG pixels, real orphaned processes — are properties of
*Chrome*, not of this repo's source, and no mutation here can stand in for them.
That is exactly why they stayed in `test/e2e/`.

It also does not protect against the reverse risk: if one of these unit twins is
ever deleted or weakened, nothing will go red. That is the standing caveat in
`docs/measuring-e2e-runtime.md`, and the reason to run the unit suite alongside
any future change to the suite's shape.

### Reproducing it

The mutations are not committed — a mutation reaching a branch would be far
worse than the finding that produced it. Each is a one-line, exactly-anchored
source edit, described in the table below precisely enough to re-apply by hand.
The harness that drove them applied one mutation, ran the named twin, reverted
with `git checkout --`, and asserted a clean tree before continuing; it refuses
to start at all if the tree is dirty.

### Full results

| # | Mutation (file: what changed) | Deleted e2e test it stands for | Named unit twin | Outcome |
| --- | --- | --- | --- | --- |
| 1 | `web_navigator/selenium_chrome/backend.py`: The backend's own live visibility check is removed, so it acts on a non-displayed element the gate never admitted as hidden | test_upload_file.py::test_the_backend_still_refuses_a_hidden_input_the_gate_did_not_admit_as_hidden; test_page_snapshots.py::test_a_hidden_target_is_refused | `hidden or displayed` | twin failed ✓ |
| 2 | `web_navigator/selenium_chrome/backend.py`: The backend acts on a disabled element | test_page_snapshots.py::test_a_hidden_target_is_refused (disabled sibling claim) | `hidden or displayed or disabled` | twin failed ✓ |
| 3 | `mcp/validator/write_gates.py`: Gate 1 for a write action is removed, so a click is attempted on a readable page that has no click rule at all | test_page_scoped_rules.py::test_click_refused_on_readable_page_with_no_click_rule | `test_shipped_default_denies_click_everywhere` | twin failed ✓ |
| 4 | `mcp/validator/write_gates.py`: The denylist no longer vetoes a write action, so a denied host the human opened becomes actionable | test_page_scoped_rules.py / test_profile_scoped_rules.py denylist halves | `deny` | twin failed ✓ |
| 5 | `mcp/validator/write_gates.py`: Gate 3 for click is removed, so a control whose visible text matches no configured label is clicked | test_gdocs_suggestions.py::test_menu_entries_the_gates_refuse (label-miss half); test_page_scoped_rules.py::test_click_label_is_scoped_to_its_page (mirror half) | `test_click_a_menuitem_whose_text_misses_the_label_is_refused` | twin failed ✓ |
| 6 | `mcp/validator/write_gates.py`: The clickable-control integrity check is removed, so an aria-disabled entry or a decoy element is clicked | test_gdocs_suggestions.py::test_menu_entries_the_gates_refuse (aria-disabled + decoy halves) | `test_click_an_inert_or_decoy_menuitem_is_refused` | twin failed ✓ |
| 7 | `mcp/validator/write_gates.py`: An `<a>` anchor's navigation target is no longer checked against the read allowlist, so a click can leave for any site | test_anchor_click.py::test_anchor_reveals_then_insert_text_zeroes_labelless_field (anchor-gate half) | `anchor` | twin failed ✓ |
| 8 | `dom/query.py`: get_elements_by_class_name matches elements carrying ANY of the named classes instead of all of them | test_dom_queries.py::test_get_elements_by_class_name | `class` | twin failed ✓ |
| 9 | `dom/query.py`: next_offset is never None, so a client paginating to the end loops forever | test_dom_queries.py::test_query_selector_all_paginates | `test_query_selector_all_envelope_and_pagination` | twin failed ✓ |
| 10 | `dom/query.py`: The limit is ignored, so query_selector_all returns every match regardless of the cap | test_dom_queries.py::test_query_selector_all_paginates (limit half) | `test_query_selector_all_envelope_and_pagination` | twin failed ✓ |
| 11 | `dom/query.py`: Invalid CSS is swallowed and reported as a miss, so a typo'd selector looks like an absent element | test_dom_queries.py::test_query_selector_invalid_css_is_structured_error | `test_invalid_css_returns_error_dict` | twin failed ✓ |
| 12 | `mcp/session_management/gated_page.py`: A write no longer invalidates the cached snapshot, so the read after it answers from a parse of the page before the write | test_dom_cache_invalidation.py::test_a_write_drops_the_snapshot_so_the_next_read_sees_what_it_changed; ::test_a_write_that_fails_after_acting_still_drops_the_snapshot | `test_a_write_drops_the_cached_page_and_the_next_read_fetches_it_again` | twin failed ✓ |
| 13 | `mcp/session_management/browser_session_manager.py`: invalidate_dom_cache no longer verifies the tab exists, so a closed tab reports a bogus success | test_dom_cache_invalidation.py::test_invalidate_on_a_closed_tab_reports_tab_gone | `test_invalidate_dom_cache_on_dead_page_returns_error_and_drops_it` | twin failed ✓ |
| 14 | **`web_navigator/soup_cache.py`: invalidate drops every tab's cached snapshot instead of only the named tab's** | test_dom_cache_invalidation.py::test_invalidate_drops_only_the_named_tabs_snapshot | `test_soup_cache.py` | **HOLE** |
| 15 | `web_navigator/soup_cache.py`: RETEST after writing the missing unit test: invalidate drops every tab's snapshot instead of only the named tab's | test_dom_cache_invalidation.py::test_invalidate_drops_only_the_named_tabs_snapshot | `test_invalidate_drops_only_the_named_tabs_entry` | twin failed ✓ |
| 16 | `web_navigator/soup_cache.py`: The cache answers for a tab regardless of which URL the entry was fetched from, so a read can be served from a page the tab has left | test_dom_cache_invalidation.py::test_invalidate_makes_the_next_read_see_a_page_side_dom_change (keying premise) | `test_soup_cache.py` | twin failed ✓ |
| 17 | `mcp/session_management/browser_session_manager.py`: invalidate_dom_cache starts read-gating, which would break the cheap cache drop on a non-allowlisted tab (the inverse of the deleted test's claim) | test_dom_cache_invalidation.py::test_invalidate_is_not_read_gated_but_reads_still_are | `invalidate` | weak mutation — nothing passed the new param, so no behaviour changed; re-done at `server.py` (row 18) |
| 18 | `mcp/server.py`: invalidate_dom_cache starts consulting the read gate, so dropping a stale snapshot on a tab the gate refuses now fails | test_dom_cache_invalidation.py::test_invalidate_is_not_read_gated_but_reads_still_are (the 'not gated' half) | `test_invalidate_dom_cache_tool_delegates_without_driving_the_browser` | twin failed ✓ |
| 19 | `web_navigator/selenium_chrome/backend.py`: switch_to_default_content no longer forgets the frame path, so the backend replays a stale descent on the next read | test_iframe_inspection.py::test_default_content_returns_to_top | `test_retreat_to_top_forgets_the_path` | caught by `test_an_ascent_to_the_top_falls_back_to_current_url_when_script_cant_run[switch_to_default_content]` |
| 20 | `web_navigator/selenium_chrome/backend.py`: switch_to_parent_frame does not pop the recorded path, so the path no longer matches where focus actually is | test_iframe_inspection.py::test_parent_frame_steps_back_up_one_level | `parent` | twin failed ✓ |
| 21 | `web_navigator/selenium_chrome/backend.py`: _forget_frames stops clearing the recorded path, so a navigation leaves a stale frame path to be replayed | test_iframe_inspection.py::test_navigate_resets_frame_focus | `test_leaving_on_purpose_clears_a_lost_frame_silently or test_closing_a_tab_forgets_its_frames` | twin failed ✓ |
| 22 | `web_navigator/selenium_chrome/backend.py`: document_url returns an empty string, so the gates judge the wrong URL (or none) for the focused document | test_document_url.py::test_document_url_equals_top_url_when_not_in_a_frame | `test_document_url_at_the_top_still_falls_back_to_current_url` | twin failed ✓ |
| 23 | `web_navigator/selenium_chrome/backend.py`: A closed tab's missing window no longer becomes TabNotFoundError, so a dead handle reports an empty URL instead of an error | test_document_url.py::test_a_closed_tab_cannot_be_focused_to_read_its_url | `test_switch_failure_becomes_page_not_found or window` | twin failed ✓ |
| 24 | `mcp/validator/popularity.py`: PSL reduction dropped: a host now inherits any listed suffix's rank, so evil.github.io rides on github.io | test_psl_read_gate.py::test_psl_refuses_public_suffix_and_lookalike_subdomains (shared-hosting half) | `test_shared_hosting_subdomains_are_not_covered` | twin failed ✓ |
| 25 | `mcp/validator/allowlist.py`: Allow rules prefix-match instead of fullmatching, so ^/products also admits /products-secret-admin | test_page_scoped_rules.py::test_read_override_is_page_scoped (whole-path anchoring half) | `test_path_regex_must_match_whole_path` | twin failed ✓ |
| 26 | `mcp/validator/allowlist.py`: A host with a page-scoped override is no longer demoted, so Tranco re-admits every page on it | test_page_scoped_rules.py::test_read_override_is_page_scoped (page-scoping half) | `test_read_overrides_can_path_scope` | caught by `test_override_triumphs_over_tranco_and_can_restrict` |
| 27 | `mcp/validator/allowlist.py`: allow_all silently disables the Tranco check, so a freshly-registered typosquat is admitted in a scratch profile | test_profile_scoped_rules.py::test_allow_all_keeps_the_popularity_net_on_unless_told_otherwise | `test_allow_all_turns_tranco_on_even_when_the_global_config_had_it_off` | twin failed ✓ |
| 28 | `mcp/validator/read_gates.py`: The same-origin frame check is removed, so a read-allowed cross-origin embed can be entered | test_gdocs_suggestions.py::test_allow_all_ignores_a_cross_domain_embed_too; test_iframe_gates.py::test_allow_all_ignores_a_cross_origin_frame_visible_or_hidden[hidden-cross] | `test_allow_all_does_not_relax_same_origin_frame_entry` | twin failed ✓ |
| 29 | `mcp/validator/read_gates.py`: hidden_frames selectors are collected ignoring the page path, so a rule for one document opens hidden frames on every page of the host | test_iframe_gates.py::test_a_hidden_frame_no_rule_names_is_refused[hidden-plain] | `test_hidden_frame_selectors_come_from_the_rules_matching_the_page` | twin failed ✓ |
| 30 | `mcp/validator/read_gates.py`: A denied host still hands out its hidden_frames selectors | test_iframe_gates.py hidden-frame matrix (denied-host half) | `hidden_frame` | twin failed ✓ |
| 31 | `mcp/validator/popularity.py`: Lookalike host admitted: substring match on the Tranco list, so google.com.evil.test passes | test_psl_read_gate.py::test_psl_refuses_public_suffix_and_lookalike_subdomains (lookalike half) | `test_lists_top_sites_and_their_subdomains` | twin failed ✓ |
| 32 | `mcp/validator/popularity.py`: An empty/bare host is reported as listed instead of refused | test_psl_read_gate.py::test_psl_refuses_public_suffix_and_lookalike_subdomains (bare suffix half) | `test_bare_public_suffix_and_empty_never_match` | twin failed ✓ |
| 33 | `mcp/validator/popularity.py`: A listed registrable domain no longer covers its subdomains (mail.google.com refused) | test_psl_read_gate.py::test_psl_allows_subdomain_of_listed_registrable_domain | `test_lists_top_sites_and_their_subdomains` | twin failed ✓ |
| 34 | `mcp/validator/allowlist.py`: override_has_host honours the '*' wildcard, so a blanket override re-opens file:// and http:// everywhere | test_read_scheme_gate.py::test_wildcard_https_does_not_reopen_nonhttps_schemes | `test_wildcard_override_does_not_re_enable_non_https` | twin failed ✓ |
| 35 | `mcp/validator/read_gates.py`: The https-only scheme gate is skipped entirely, so file:///etc/passwd and ftp:// are admitted | test_read_scheme_gate.py::test_file_scheme_refused_without_opt_in | `test_non_https_rejected_by_default_even_with_open_web` | twin failed ✓ |
| 36 | `mcp/validator/allowlist.py`: The denylist veto is removed from ReadPolicy.is_allowed, so a denied host an override allows gets through | test_read_scheme_gate.py::test_denylist_vetoes_wildcard_allowed_host | `test_ensure_url_allowed_false_under_denylist` | caught by `test_load_builds_working_runtime_configuration` |
| 37 | `mcp/validator/allowlist.py`: An explicit override is consulted before the denylist, so a triumphing override beats a deny rule | test_read_scheme_gate.py::test_denylist_vetoes_wildcard_allowed_host (precedence half) | `test_denylist_still_beats_a_triumphing_override` | twin failed ✓ |
| 38 | `mcp/session_management/browser_session_manager.py`: new_blank_tab defaults to incognito, so an agent that asked for a normal tab silently gets an isolated one (losing the profile's logins) | test_incognito_tabs.py::test_a_normal_tab_is_the_default_and_keeps_its_cookies | `test_incognito_defaults_to_false` | weak mutation — this default is unreachable (the MCP tool always passes the flag); re-done at the tool's own default (row 39) |
| 39 | `mcp/server.py`: The new_blank_tab MCP tool defaults to incognito, so an agent that did not ask for isolation silently gets a signed-out tab | test_incognito_tabs.py::test_a_normal_tab_is_the_default_and_keeps_its_cookies | `new_blank_tab or incognito` | twin failed ✓ |
| 40 | `web_navigator/selenium_chrome/backend.py`: Asking for the WebGL mode already in force relaunches Chrome anyway, so every new_blank_tab and every reaper tick kills the browser | test_software_webgl.py::test_an_unchanged_config_keeps_the_tabs | `test_asking_for_the_mode_already_in_force_does_nothing` | twin failed ✓ |
| 41 | `mcp/session_management/browser_session_manager.py`: A session nobody opens tabs in never converges to the configured WebGL mode | test_software_webgl.py::test_a_reaper_tick_converges_a_session_nobody_opens_tabs_in | `test_reaper_relaunches_a_chrome_whose_webgl_mode_is_stale` | twin failed ✓ |
| 42 | `mcp/session_management/browser_session_manager.py`: The auto_restart_on_chrome_update opt-out is ignored, so an operator who turned it off still gets their Chrome restarted | test_restart_on_chrome_update.py::test_tick_leaves_an_outdated_chrome_running_when_the_key_is_off | `test_reaper_never_checks_when_auto_restart_is_off` | twin failed ✓ |
| 43 | `web_navigator/registry.py`: idle_pages reports every tracked tab, so one reaper tick reaps tabs that were just used | test_idle_reaper.py::test_one_tick_reaps_exactly_the_tabs_past_the_ttl | `test_sweep_idle_closes_invalidates_forgets_idle_pages` | twin failed ✓ |
| 44 | `web_navigator/registry.py`: The TTL boundary flips from >= to >, so a tab exactly at the TTL is spared | test_idle_reaper.py::test_one_tick_reaps_exactly_the_tabs_past_the_ttl (boundary half) | `test_sweep_idle_closes_invalidates_forgets_idle_pages or ttl` | twin failed ✓ |
| 45 | `mcp/session_management/browser_session_manager.py`: The at-the-cap reclaim treats every tab as idle, so an over-eager sweep closes tabs that are in use | test_tab_cap_reclaim.py::test_cap_still_refuses_when_nothing_is_idle | `test_the_cap_sweep_only_runs_when_the_session_is_full or cap` | twin failed ✓ |
| 46 | `mcp/session_management/browser_session_manager.py`: The tab cap binds one tab early, so a session can never reach its configured tab count | test_resource_caps.py::test_tab_cap_frees_a_slot_when_a_tab_closes | `test_tab_cap_is_on_live_count_so_closing_frees_a_slot` | twin failed ✓ |
| 47 | `mcp/session_management/browser_session_manager.py`: list_tabs filters an off-list tab out of the listing but never closes it in Chrome, so the page keeps running | test_list_tabs_h2.py::test_an_off_list_tab_is_closed_in_chrome_and_not_listed | `test_list_tabs_closes_an_off_list_tab_in_the_same_hold` | twin failed ✓ |
| 48 | `mcp/session_management/browser_session_manager.py`: list_tabs stops gating, so a tab parked on a non-allowlisted site is listed and becomes readable | test_list_tabs_h2.py::test_an_off_list_tab_is_closed_in_chrome_and_not_listed (gate half) | `test_list_tabs_closes_an_off_list_tab_in_the_same_hold` | twin failed ✓ |
| 49 | `web_navigator/selenium_chrome/backend.py`: list_tabs marks every tab as selected, so the agent cannot tell which tab the driver is actually focused on | test_tabs.py::test_list_pages_marks_exactly_one_selected | `selected or list_tabs` | twin failed ✓ |
| 50 | `web_navigator/selenium_chrome/backend.py`: close_tab no longer establishes the tab exists before judging the last-window case, so a dead handle stays tracked and keeps being listed | test_tabs.py::test_close_page_removes_only_that_tab; test_list_tabs_h2.py::test_a_tab_gone_before_its_close_counts_as_closed (unit side) | `close` | caught by `test_switch_failure_becomes_page_not_found` |
| 51 | `web_navigator/selenium_chrome/backend.py`: list_tabs reports every tab as non-incognito, so an agent cannot tell an isolated tab from a signed-in one | test_incognito_tabs.py::test_list_tabs_says_which_tabs_are_incognito | `test_list_tabs_reports_which_tabs_are_incognito` | twin failed ✓ |
| 52 | `mcp/session_management/browser_session_manager.py`: force_reload_tab never reloads and reports reloaded=False, so the tool silently does nothing | test_dom_queries.py::test_force_reload_page | `force_reload` | twin failed ✓ |
| 53 | `mcp/server.py`: The SIGTERM handler is not installed, so the process dies from the signal's default disposition, atexit never runs and every Chrome it launched is orphaned holding its profile's SingletonLock | test_sigterm_reaps_chrome.py::test_signal_to_the_server_alone_reaps_its_chromes[SIGINT] (the dropped parametrize case) | `test_sigterm_teardown.py` | twin failed ✓ |
| 54 | `configs/loader/refresher.py`: An unparseable config edit drops the last-good policy instead of keeping it, so a mid-edit save takes the gates down | test_hot_reload.py::test_broken_edit_keeps_last_good_policy | `test_invalid_edit_keeps_last_good_and_stops_retrying` | twin failed ✓ |
| 55 | `configs/loader/refresher.py`: A valid config edit is parsed but never swapped in, so hot reload silently does nothing and a restart is required | test_hot_reload.py::test_edit_to_allowlist_takes_effect_without_restart | `reload` | twin failed ✓ |
| 56 | `configs/loader/refresher.py`: The (mtime, size) signature check is skipped, so the config is re-parsed on every poller tick | test_hot_reload.py (unchanged-file half) | `test_refresher.py` | twin failed ✓ |
| 57 | `configs/loader/schema.py`: The file-load schema stops accepting the hidden_frames rule key, so a shipped sample using it is rejected on load and the deployed server dies at startup | test_sample_configs_boot.py::test_shipped_sample_boots_server (12-way parametrize) | `test_sample_configs_load.py` | twin failed ✓ |
| 58 | `mcp/validator/write_gates.py`: The allowed_upload_locations containment check is removed, so any readable file (~/.ssh/id_rsa) can be uploaded | test_upload_file.py::test_the_real_gate_refuses_a_file_outside_the_allowed_upload_locations | `test_a_file_outside_every_allowed_location_is_refused` | twin failed ✓ |
| 59 | `mcp/validator/write_gates.py`: Gate 2 for upload-file is removed, so a hidden/disabled/decoy element is treated as an uploadable file input | test_upload_hidden_by_accept.py::test_without_accept_the_hidden_input_is_refused_as_live | `test_a_hidden_id_less_input_is_refused_without_accept` | twin failed ✓ |
| 60 | `mcp/validator/write_gates.py`: With no allowed_upload_locations configured the gate no longer fails closed | test_upload_file.py::test_the_real_gate_refuses_a_file_outside_the_allowed_upload_locations (unconfigured half) | `upload and location` | twin failed ✓ |
| 61 | `mcp/validator/write_gates.py`: A file genuinely under an allowed location is refused (the admit path inverted) | test_upload_file.py::test_the_real_gate_admits_a_file_under_an_allowed_location | `test_a_file_under_an_allowed_location_passes` | twin failed ✓ |
| 62 | `mcp/validator/write_gates.py`: The upload size cap is not enforced, so a file over the 1 MiB built-in default or a rule's max_bytes is uploaded | test_upload_size_cap.py::test_with_no_size_config_a_file_just_over_one_mib_is_refused; ::test_a_file_over_the_rule_max_bytes_is_refused | `test_a_file_over_the_rule_max_bytes_is_refused_naming_it` | twin failed ✓ |
| 63 | `mcp/validator/write_gates.py`: The admitting-rule set returned for the size cap becomes every rule on the page, so a bigger cap on an unrelated rule is lent to this control | test_upload_size_cap.py::test_a_bigger_cap_on_another_rule_is_not_lent_to_this_control | `test_the_cap_is_that_of_the_rule_that_admits_the_control` | caught by `test_a_hidden_input_rule_on_a_hidden_control_does_not_borrow_a_label_rules_cap` |
| 64 | `mcp/validator/write_gates.py`: The hidden_input opt-in is no longer required, so any named file input is admitted while hidden | test_upload_file.py::test_a_hidden_input_without_the_opt_in_uploads_nothing | `test_a_hidden_input_is_refused_without_the_opt_in` | twin failed ✓ |
| 65 | `mcp/validator/write_gates.py`: An accept admission with no page survey fails open instead of closed | test_upload_hidden_by_accept.py::test_a_second_input_with_the_same_accept_value_is_refused (survey half) | `accept` | twin failed ✓ |
| 66 | `mcp/validator/write_gates.py`: An accept value admits an input even when several id-less inputs on the page share it, so the agent picks whichever it likes | test_upload_hidden_by_accept.py::test_a_second_input_with_the_same_accept_value_is_refused | `test_an_accept_admission_is_judged_against_every_file_input_on_the_page` | twin failed ✓ |
| 67 | `mcp/validator/intent.py`: accept_matches ignores the input's own accept attribute, so a rule naming image/* admits a video/* input | test_upload_hidden_by_accept.py::test_a_different_accept_value_is_refused; ::test_without_accept_the_hidden_input_is_refused_as_live | `test_a_hidden_input_with_a_different_accept_value_is_refused` | twin failed ✓ |
| 68 | `mcp/validator/write_gates.py`: Gate 3 for press-key removed: any key reaches any focusable control a rule mentions | test_gdocs_suggestions.py::test_keys_the_rule_does_not_list_are_refused | `test_press_key_unlisted_character_key_rejected` | twin failed ✓ |
| 69 | `mcp/validator/access_rule_set.py`: rules_for ignores the page selector, so a rule written for one document authorizes its control and keys on every page of the host | test_gdocs_suggestions.py::test_control_h_is_refused_where_the_rule_does_not_list_it; ::test_rules_for_one_document_do_not_reach_another; test_page_scoped_rules.py::test_click_label_is_scoped_to_its_page (mirror half) | `test_press_key_chord_does_not_leak_to_another_document` | twin failed ✓ |
| 70 | `mcp/validator/write_gates.py`: rule_lists_key is dropped from the press-key admission test, so a rule listing only Enter sends any key | test_gdocs_suggestions.py::test_a_wildcard_rule_sends_a_character_key_and_paste | `test_press_key_wildcard_rule_sends_any_key or test_press_key_unlisted_control_key_rejected` | twin failed ✓ |
| 71 | `mcp/validator/write_gates.py`: The hidden_editor opt-in is no longer required on the press-key path, so a zero-size editor is driven by any matching rule | test_gdocs_suggestions.py::test_the_hidden_editor_is_refused_without_the_opt_in | `test_hidden_editor_is_refused_without_the_opt_in` | twin failed ✓ |
| 72 | `mcp/validator/write_gates.py`: Same opt-in dropped on the write-text path (the hidden editor insert_text takes) | test_gdocs_suggestions.py::test_the_hidden_editor_is_refused_without_the_opt_in (write-text side) | `test_hidden_editor_is_refused_without_the_opt_in` | twin failed ✓ |
| 73 | `mcp/validator/write_gates.py`: The focusable/non-decoy integrity check for press-key is removed, so a decoy element accepts keys | test_gdocs_suggestions.py::test_menu_entries_the_gates_refuse (decoy + aria-disabled halves, press-key side) | `test_press_key_decoy_rejected` | twin failed ✓ |
| 74 | `mcp/validator/write_gates.py`: check_typed_value no longer refuses U+E000-U+E05D, so insert_text can press Control/Enter/paste | test_gdocs_suggestions.py::test_insert_text_with_webdriver_special_code_points_is_refused[v and x] | `test_insert_text_refuses_webdriver_special_code_points` | twin failed ✓ |
| 75 | `mcp/validator/write_gates.py`: A newline into a single-line <input> is allowed, so the driver presses Enter and submits the form | test_gdocs_suggestions.py::test_a_newline_into_the_find_input_is_refused | `test_a_newline_into_a_single_line_input_is_refused` | twin failed ✓ |
| 76 | `mcp/validator/write_gates.py`: Duplicate shape of W1 by a different edit, as a cross-check that the twin keys on the refusal and not on the edit | test_gdocs_suggestions.py::test_keys_the_rule_does_not_list_are_refused (cross-check) | `test_press_key_label_mismatch_rejected` | twin failed ✓ |
| 77 | `mcp/validator/write_gates.py`: An ambiguous selector is no longer refused, so a write acts on an arbitrary one of several matches | test_upload_file.py::test_an_ambiguous_selector_uploads_nothing; test_insert_text.py::test_fill_refuses_ambiguous_selector | `test_upload_ambiguous_selector_rejected` | twin failed ✓ |

The three control mutations are not in the table: they are inert by
construction, so they have no deleted test and no twin. They were an unused
method added to `mcp/validator/allowlist.py`, to `common/key_chord.py` and to
`configs/loader/schema.py`, and each had to leave the suite green. Each did.

Rows 14 and 15 are the same mutation before and after the fix: 14 is the hole as
found, 15 is the same source change re-applied once
`test_invalidate_drops_only_the_named_tabs_entry` existed, confirming the new
test fails on it.

## References

- `review_rules/README.md` — the rules and how to add one
- `docs/measuring-e2e-runtime.md` — the measurement procedure
- `DEVELOPMENT_GUIDE.md` — where the review-rules pass sits in the workflow
- `test/e2e/README.md` — what the suite covers and what it guarantees
- `docs/design/gate-atomicity.md` — why the one-script page snapshot is
  load-bearing, and so stays in e2e
