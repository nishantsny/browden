# Changelog

All notable changes to browden are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Only the latest release is supported
(see [SECURITY.md](./SECURITY.md)).

## [Unreleased]

### Documentation
- **The README says that "not a clickable / focusable control" is not an allowlist
  problem, and how to drive an ARIA widget instead.** A refusal from `click` or
  `press_key` that reads `selected element is not a focusable control (or is a
  hidden/disabled/decoy element)` reads like a missing permission, and both a
  human and an agent took it for one and reached for an allowlist rule. No rule
  waives it: that check (`is_clickable_control` / `is_focusable_control`) is
  structural, and a rule's `path`, `label` and `keys` only come into play once
  the element has passed it. A new README section, linked from the `click` and
  `press_key` rows of the tool table, tells the two refusals apart and lists
  what the integrity check requires. For ARIA composite widgets it records the
  working pattern: the option rows (`<div role="option">`, no `tabindex`) can
  never be focused, but the control that owns them (`<div role="combobox"
  tabindex="0">`) can, so `press_key` `Enter` expands it, `ArrowUp` / `ArrowDown`
  move `aria-activedescendant` onto the wanted option, `Enter` commits, and
  `invalidate_dom_cache` precedes the next read because the widget re-renders in
  place. It also states what that costs: the gate sees the combobox, not the
  option the arrows land on, so a rule cannot name which option may be chosen.
  This is documentation only; part of #240. Making the refusal message itself say
  which property failed, and name the focusable owner, is a code change and is
  not made here, so #240 stays open for it.

## [1.14.0] — 2026-12-05

### Fixed
- **`deploy.sh --cut` no longer reports a merge that worked as a failure.**
  Cutting v1.13.0 squashed and merged the prep PR, and then stopped with
  `ERROR: could not merge #229 — merge it yourself, then re-run to resume`,
  leaving the version on `main` but untagged. `gh pr merge --squash
  --delete-branch --admin` does three things and exits non-zero if any of them
  fails; the one that failed was the purely local branch delete it does last,
  because the temp prep worktree still had `release/v1.13.0` checked out — and
  the script read that exit code as "the merge did not happen". A non-zero exit
  there now triggers a question to GitHub about the PR's actual state: if it is
  `MERGED` the run continues and logs `gh`'s own complaint, and only a PR that
  genuinely did not merge is fatal, with a message that distinguishes the two.
- **The prep worktree is torn down before the merge, not after.** Nothing after
  the prep PR exists reads that worktree, and while it holds the release branch
  `--delete-branch` can never delete it locally — so the old order guaranteed
  the failure above on every cut that built a prep worktree.
- **A leftover prep worktree is cleaned up on every `--cut` path.** When the
  version is already settled on `main` the prep phase is skipped, so a cleanup
  living inside the merge stage never ran: `.git/browden-release-prep-1.13.0`
  and its local branch survived the release and would have broken the next one
  too. The teardown now runs on the `--cut` path whichever branch it takes, and
  is a no-op when there is nothing to clean up.
- **A `@@CLEANUP@@` placeholder left in the script by an earlier rewrite.** It
  sat where the teardown belonged, passes `bash -n` (bash reads it as a command
  name) and would have failed at runtime after the merge, on a path no test
  reached and no `--cut` had got to yet.

### Added
- **Tests for the merge, the teardown and the phase order.** Every one of the
  four bugs this script has shipped was an untested `gh` invocation found by a
  human in a real release, so `merge_prep_pr` and `remove_prep_worktree` are
  functions driven by `test/unit/maintainers/test_merge_prep_pr.py` with `gh`
  stubbed and against real git worktrees — including the live transcript above,
  and the `cannot delete branch` git failure the ordering fix exists to avoid.
  `test_cut_phase_order.py` gains the teardown-before-merge ordering, the
  cleanup-on-every-path invariant, and a check that no unexpanded placeholder
  is left in the script.

## [1.13.0] — 2026-12-05

### Changed
- **The e2e suite was reconciled against the unit suite: 210 collected cases
  down to 101, and 1346.57s (22:26) down to 752.44s (12:32)** — 594s saved
  (-44%) on the same host under the same conditions. A five-way review found that ~42% of e2e cases were duplicates
  of unit tests or needed no browser at all — a gate decision is a pure function
  of `(rules, url, node)`, and much of the decision table was being re-run
  through real Chrome on every push. Coverage moved *down* a layer rather than
  away: every one of the 54 unit twins the review named was verified to exist
  before anything was deleted, and the facts that genuinely had no twin (the
  backend's own `require_displayed` check, `allow_all` not relaxing same-origin
  frame entry, and the per-sample config schema check) got unit tests written
  first. Eight files were deleted; `test_fetch_tranco_pipeline.py` moved to
  `test/unit/setup/`, since it fakes `urlopen` and never touched Chrome, a
  server or the network. No item on the "only real Chrome can establish this"
  keep-list was dropped. See
  [ADR](./docs/e2e-test-reconciliation-and-review-rules.md).

- **The deletions were verified by mutation testing rather than by name
  matching.** The original check confirmed a unit test with a matching name
  existed; it did not show that test would fail if the behaviour broke. 80
  mutations (77 behavioural + 3 inert controls) were applied to `browden/`, one
  per removed claim, running only the named twin each time. 69 named twins
  failed as required, 5 behaviours were caught by a different unit test than the
  review had named, and **one genuine coverage hole** turned up: replacing
  `SoupCache.invalidate`'s `pop(handle)` with `clear()` passed all 1357 unit
  tests, because every test in `test_soup_cache.py` used a single handle. Fixed
  by adding `test_invalidate_drops_only_the_named_tabs_entry`, with the mutation
  re-run afterwards to confirm it catches it. Full protocol and results table in
  `docs/e2e-test-reconciliation-and-review-rules.md`.

### Fixed
- **Five security-gate assertions could pass while the behaviour was broken.**
  Tests asserting a refusal as `"cross-origin" not in msg` or
  `assert not await _navigate_refused(...)` are satisfied by *any* unrelated
  failure — a renamed tool, a missing selector, a server that died at startup —
  so the suite was reporting that a frame-origin check, a scheme check and a PSL
  reduction held when all it had observed was that something went wrong in a
  different way. They now assert the refusal's own phrase, or the positive
  success outcome. One of them turned out to be testing a different gate than
  its comment claimed: `test_frame_whose_src_is_not_readable_is_refused` is
  refused on **scheme**, not on the allowlist, which both of its negatives had
  hidden.
- **`test/e2e/README.md` claimed "All tests are offline and deterministic" while
  one test downloaded a file on every run.** `test_setup_script.py` fetched
  `https://publicsuffix.org/list/public_suffix_list.dat` and asserted its
  checksum, so it hard-failed with no network or during a publicsuffix.org
  outage. Both snapshots it needs are now pre-seeded (the PSL from the installed
  `publicsuffix2` package) and the test asserts the skip branch, so the README's
  claim is true.
- **The build-gating latency assert was set about 2x above the noisiest
  measurement in the suite.** `test_navigate_latency_budget.py` runs on every PR
  with no `continue-on-error` and no retry, and its 8.0s cold budget covered a
  full Chrome launch — a flaky build gate rather than a latency check. The cold
  budget is now 20s, still under the 25s stall of #182 that it exists to catch;
  the tight 3s/2s warm and cached budgets stay hard asserts, and the timing
  report is still always printed so gradual drift stays visible.
- **~40s of unconditional sleeps.** `test_hot_reload.py` held an
  `await asyncio.sleep(25)` and two `list_tabs` tests each sat through the real
  10s config poller, because none of their fixtures set
  `BROWDEN_RELOAD_INTERVAL` the way `test_allowlist_reload.py` already did.
  Those tests now tighten the interval and poll to a deadline.

### Added
- **`review_rules/`** — the seven findings from the test review that recurred
  often enough to be worth writing down once, each as a folder with the rule and
  the concrete failure it prevents, a good and a bad example from this repo, and
  the globs it applies to. A reviewer reads them once at the start of a review.
  `parametrize-near-twin-tests` also asks the forward question: before adding
  an e2e test, name the existing test that could not carry the case, since a
  new e2e test costs a Chrome launch on every future deploy — with the
  counter-pressure stated, because pytest stops at the first failed assertion,
  so an over-extended test hides its own later claims.
- **`DEVELOPMENT_GUIDE.md`** — the branch-to-merge loop, which test layer a
  change belongs in, the review-rules pass, and the worktree lifecycle (one per
  change, deleted when its PR merges, so a checkout stops accumulating them).
  Linked from `README.md`.
- **`docs/measuring-e2e-runtime.md`** — how to measure the e2e suite's wall
  clock, the conditions a comparable figure requires, and a table of recorded
  measurements, so a claimed saving can be re-checked rather than believed.
- **`docs/e2e-test-reconciliation-and-review-rules.md`** — the decision record
  for the review-rules setup and the test reconciliation.

### Changed
- **`deploy.sh` cuts a release by default, and tells you what to do next.**
  Running it with no arguments used to redeploy and stop; it now works out the
  next version, opens and merges the version-bump PR, deploys, runs the e2e and
  tags — the whole job. It asks once to confirm the version before anything is
  created, and `-y` (or `--yes` / `--no-prompt`) skips that. **If stdin is not a
  terminal and `-y` was not given it refuses**, so a cron or a pipe cannot
  publish unattended. The old deploy-and-stop behaviour is `--dry-run`, which is
  also the only mode that accepts e2e test paths — naming tests without it is
  refused rather than reinterpreted as "publish a release". Unknown options are
  refused too, instead of being passed through to pytest as paths. Every run
  opens with the mode it is in and the other commands available, and ends with a
  block saying what happened and what to do next, including on the "checks still
  running, re-run to resume" exit. Those menus name the command as it was
  actually invoked, since the file in the repo is `release_new_version.sh` and
  `deploy.sh` is only the installed symlink's name — a hardcoded `deploy.sh`
  printed examples for a command that does not exist when the checked-in copy is
  run directly.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **`--cut` pushed the prep branch and then failed to open its PR.**
  `gh pr create` has no `--json` / `--jq` flag — it prints the new PR's URL — so
  asking it for `--json number` failed with "unknown flag". `2>/dev/null` on that
  call hid the message, the fallback `gh pr list` found nothing (no PR had been
  created), and the run died with only *"opened the branch but could not find its
  PR"*, leaving `release/vX.Y.Z` on origin with no PR. The number is now read out
  of the URL `gh` prints, `gh`'s own output is logged when it fails instead of
  being discarded, the fallback goes through the tested `prep_pr_state`, and the
  error — if it still cannot find a PR — says how to recover. The
  branch-pushed-without-a-PR state is itself recoverable on a re-run.

- **`deploy.sh --cut` could not create a prep PR at all: it reported the checks
  of a PR called `#null` as failed.** `gh pr list --jq '.[0] | "\(.number) \(.state)"'`
  returns the literal string `"null null"` when no PR matches, because `.[0]` of
  an empty list is null and interpolating null stringifies it. The guard tested
  for an empty string and for `"null"`, so `"null null"` passed both and the
  script took the "a PR already exists" branch with `prep_num=null`. It then
  waited for `#null`'s checks; `gh pr checks null` answers *"no pull requests
  found"*, which is not its exit code 8 for pending, so the run died reporting
  that the prep PR's checks had failed — having created nothing. This broke the
  first real `--cut` run, i.e. every release from a clean start. The filter is
  now `.[0] // empty`, the detection moved into a `prep_pr_state` function so it
  could be tested with `gh` stubbed, and a non-numeric PR number is treated as
  "no PR" (recoverable) rather than as a PR whose checks failed (fatal).

### Changed
- **The release flow is a resumable script, not a Claude skill.**
  `maintainers/github-release/SKILL.md` is deleted; everything it said now lives
  in `deploy.sh --help`, and the steps it used to drive by hand are
  `deploy.sh --cut`. That works out the next version (minor bump from the latest
  tag, or `--cut=vX.Y.Z` for an exact one), opens the CHANGELOG/version-bump PR,
  merges it once CI is green, then deploys, runs the full e2e and only on green
  tags the tested commit and publishes. It is resumable: every run re-derives its
  phase from git and `gh`, so repeating the same command after any interruption
  continues from wherever it got to, and there is no state file to go stale.
  Exit 75 means "not finished, nothing wrong, re-run" — the prep PR's checks are
  still going. The motivation was token cost (issue #215): a skill's description
  is loaded into every session whether or not a release is happening, while help
  text is read only when asked for.
  `deploy.sh --status` is a new read-only report (main's HEAD, the latest tag,
  main's pyproject version, the version `--cut` would pick, the release
  checkout's state, the service, the current `[Unreleased]` notes and any prep
  PR). The CHANGELOG rewrite moved into `close_unreleased.py` so it could be
  unit-tested; it refuses rather than guesses on an empty `[Unreleased]`, an
  already-cut version or a reshaped compare link, which is what makes it safe to
  re-run. `deploy.sh --release=<tag>` is unchanged and remains the low-level
  escape hatch for a version already settled on main.
  A run that pushed `release/vX.Y.Z` and then died before opening its PR no
  longer wedges the next one. `--cut` now also probes for the branch on origin,
  but never adopts it: the prep is always rebuilt from today's `origin/main`, so
  a stall that let other PRs merge cannot ship release notes missing their
  `[Unreleased]` entries. The existing branch only decides what happens next —
  identical to the rebuild, it is reused as it stands; recognisably a previous
  run's prep (one commit, that subject, exactly `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`), it is replaced with `--force-with-lease`; anything else stops
  the release and names the branch, so a hand-pushed commit is never destroyed.
  Reached only when no PR exists, so there is nothing under review to overwrite.

### Documentation
- **`SECURITY.md` states the trust model `allowed_upload_locations` rests on.**
  The setting decides which files may leave the machine by **path**, and
  `send_keys` only populates the file input — Chrome opens the name and reads the
  bytes later, at form submit. So a writer of an allowed location can change what
  is sent, or aim the name outside every allowed location, after the check. That
  was already noted in the README, but it is a precondition on the deployment,
  not a detail of the setting, so it now appears in the out-of-scope list where
  the trust boundary is described: list a narrow directory the agent and the host
  cannot write to. Closes #199, which reported the race as a bug; it is a
  limitation of the model, distinct from the write-gate atomicity bug fixed in
  1.4.0 (GHSA-4mgj), where the attacker was the page and needed no local access.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **A page whose load event never fires no longer freezes the whole profile for
  five minutes.** browden set no page load timeout at all, so chromedriver's W3C
  default of 300 s applied — and the session's driver lock is held for the whole
  navigation, so one dead tracking pixel or hung ad iframe made *every* other
  request on that profile fail with `browser session busy` until it expired. The
  MCP client gave up long before that, and when the 300 s did run out, Selenium's
  `TimeoutException` surfaced as an unmapped driver error, so nothing anywhere
  said the load event was the problem. `navigate` and `force_reload_tab` are now
  bounded by **`infra.page_load_timeout_seconds` (default 15)**, re-read on every
  driver hand-out so an edit reaches a session already running. On expiry the tool
  returns an error naming the page title, whether the document parsed, and what
  the page was still waiting on, with `load_timed_out: true` and the tab left on
  the page —
  the document is usually parsed and readable, so a read may still work. The
  landing is re-gated and the cached snapshot dropped on that path exactly as on a
  completed navigation, so a navigation that both timed out *and* redirected
  off-allowlist is still bounced to `about:blank` rather than merely reported.
  Enforcing the bound *cancels* the load (`Page.stopLoading`), so what was in
  flight is dead rather than paused: measured, a subresource the server answered
  4 s later was still absent 12 s after the abort. The page itself is untouched —
  its timers fire and its own fetches still succeed — so a page that loads its
  own content will have more to read shortly, while anything cancelled needs a
  fresh `navigate`. The error says both, because the right next step differs.
  The diagnosis is read from the navigation entry's `loadEventEnd` and from
  resource entries whose `responseStart` is 0, not from `document.readyState`:
  chromedriver answers an expired bound by aborting the load, and the abort
  *completes* the document, so `readyState` reads `complete` and the hung
  resource reports itself finished. Issue #180 asked for an `eager` page load
  strategy instead; why the wait is bounded rather than shortened is in
  [`docs/design/page-load-timeout.md`](docs/design/page-load-timeout.md).

- **Closing a tab that is already gone reports it gone, even when one window is
  left.** `close_tab` asked "is this the last window?" before establishing that
  the tab still existed, so a handle a human had just closed in Chrome came back
  as the last-tab `ValueError` instead of `TabNotFoundError` when a single window
  survived. The caller drops its registry and cache entries only on the latter,
  so the dead handle stayed tracked and `list_tabs` went on reporting it. Until
  the relaunch fix below, an untracked leaked window kept the count above one and
  hid this.

- **An element's `text` no longer splits a word at an inline element.** The
  serializer joined *every* pair of text nodes with a space, whatever the
  element boundary between them, so a word whose first letter sits in its own
  span — Google Docs underlines a menu entry's mnemonic that way, giving
  `<span><span>S</span>uggesting</span>` — came back as `"S uggesting"`. Browsers
  add whitespace at block boundaries only, and `text` is what `click`'s `label`
  regex is matched against, so an operator's regex written against what the
  screen shows ("suggesting") refused the very control they had authorized; the
  sample allowlist's documented "switch to Suggesting" workflow could not run on
  a real Doc. Inline/phrasing boundaries now join with nothing and block
  boundaries (and `<br>`) separate, which also makes the label gate judge the
  text a human actually reads. The same reading now applies to `<label>` text and
  to `aria-labelledby`. If you worked around this with a regex like
  `s ?uggesting\b.*`, the optional space can go.

### Changed
- **An incognito tab is opened in a window of its own.** `Target.createTarget`
  was called without `newWindow`, so the off-the-record target was placed as a
  tab in the ordinary window — and since Chrome's incognito styling belongs to
  the *window*, not to the tab or the browser context, an isolated tab rendered
  exactly like the credentialed tabs beside it. An operator watching the screen
  could not tell which tabs were isolated, in either direction, and a human
  driving the same Chrome by hand could type into the wrong one. The isolation
  itself was never in question and is unchanged. Note that whether Chrome paints
  such a window dark is **not** claimed here: it is a browser-UI decision about a
  context created over DevTools, it is not observable from a headless run or
  through the DOM, and the README now says plainly that `list_tabs`' `incognito`
  field, not the window's appearance, is the answer to trust.

### Security
- **An `<input>` with no `type` is no longer treated as a clickable button.**
  HTML's default for a type-less `<input>` is `text`, but
  `is_clickable_control` defaulted to `submit`, so a bare `<input>` read as a
  submit button that a host's `click` label rule could then authorize. Clicking
  a text box is harmless in itself; a gate predicate being wrong about what an
  element *is* is not worth keeping.
- **CI workflows declare `permissions: contents: read`.** `unit` and `e2e` had
  no `permissions` block, so each inherited the repository default — which can
  be read-write. (`release` already declared the `contents: write` it needs.)
- **Third-party GitHub Actions are pinned to commit SHAs** rather than mutable
  tags, with the version kept in a trailing comment. A tag can be moved, and a
  moved tag runs new code inside a workflow with the repository's token.
- **The systemd unit sets `NoNewPrivileges=yes`.** Deliberately just that one:
  `ProtectSystem`/`ProtectHome` would cut Chrome off from the profile directory
  it has to write, and `PrivateTmp` would hide the X11 socket in `/tmp/.X11-unix`
  that headed Chrome connects to through `DISPLAY`.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **A blank tab adopts the window its Chrome launched with instead of leaving it
  open beside the new one.** Every launch — a cold start, an
  `infra.software_webgl` change, the `auto_restart_on_chrome_update` restart,
  healing a browser that died — brings up one window, and `new_blank_tab`
  unconditionally opened a second: the first was then tracked by nobody, so
  nothing could ever reclaim it (the idle sweep's reconcile only drops registry
  entries whose window is gone) while it still counted against
  `infra.max_tabs_per_session`. Each relaunch leaked one more, shrinking the
  session's tab budget; at a cap of 1 the first relaunch wedged the session for
  good — every later `new_blank_tab` raised `session limit of 1 tabs reached`
  with nothing idle to reclaim. The tab cap is now judged on the count the
  session would *end up* with, so a request that adopts costs no window. A
  window somebody has already navigated is never taken over, and an incognito
  tab cannot adopt one (it needs a target in its own browser context).
- **A relaunch forgets the replaced browser's tab ids even when the replacement
  never comes up.** The ids were dropped only after the new tab had been opened,
  so a teardown followed by a failed launch (a devtools timeout, a Chrome binary
  replaced mid-upgrade) left every handle of a dead browser in the registry and
  the soup cache; they are now dropped the moment the teardown is known to have
  happened. The next idle sweep's reconcile healed this, so the window was
  bounded — but until then `list_tabs` reported tabs that no longer existed.
- **The PSL provenance checkpoint is spelled `psl_checksum_sha256`**, not
  `pal_checksum_sha256` — it is the Public Suffix List. An existing install's
  block is migrated on the next refresh: the old key is read under the new name,
  so the value carries over and the block does not end up listing both.
- **A relative `profile_dir` is refused instead of resolving against the
  server's working directory.** `canonical_profile_dir` anchors a relative path
  to the process's CWD, so the same `profile_dir` named a different profile
  depending on how the server was launched — "reuse the profile I named last
  time" silently became "write a fresh empty one", with no way for the caller to
  tell which it got. And the shipped systemd unit sets `WorkingDirectory` to the
  repo checkout, so `new_blank_tab("some-name")` wrote a whole Chrome profile —
  its cookies and live logins — into a git checkout. The config has always
  refused a relative `profiles:` key for exactly this reason; the tool surface
  now refuses it too, naming the spelling.
- **A `denylist` rule with `match_on: url` now matches the page it was written
  for.** The schema accepted the page-rule form on a deny rule, but every
  denylist call site passed the path alone — so a rule written against
  `path?query#fragment` was tested against the bare path and could never match.
  It loaded without complaint and denied nothing, which is the one direction a
  silently-inert rule must not fail in; and `match_on: url` is the only way to
  name a page on a hash-routed SPA, where every page shares the path `/`. The
  query and fragment are now threaded through `ReadPolicy`, `is_denied`, the
  write actions' gate 1 and `hidden_frames` lookup. A `match_on: path` rule (the
  default) ignores them, so no existing rule changes what it denies.
### Security
- **Every gate now reads a URL with a WHATWG URL parser (`ada-url`) instead of
  `urllib.parse`.** browden decides whether the browser may go somewhere, so the
  only parse that can be right is the browser's — and `urllib.parse` implements
  different rules than every browser. Three of those differences were allowlist
  bypasses, all measured against Chrome 158:
  - **A backslash ends the authority.** Chrome reads
    `https://evil.example\@allowed.example/` as host `evil.example` with path
    `/@allowed.example/`; `urllib` kept the span in `netloc` and split userinfo
    at the last `@`, reporting `allowed.example`. So a URL nowhere near the read
    allowlist passed validation, and Chrome loaded it in the profile holding the
    real logins. Reachable through `navigate`, and through a page-supplied
    `<a href>` at the click gate — which has no landing re-gate at all.
  - **A backslash separates path segments**, so `/x\../checkout` is requested as
    `/checkout` while a denylist entry for `^/checkout` did not match it.
  - **A host is percent-decoded and UTS-46-mapped before it is resolved**, so
    `ev%69l.example`, fullwidth `ｅvil.example` and `evil。example` all reached a
    host the denylist named.
  The parser also resolves relative `<a href>` targets the way the page would,
  in place of `urllib.parse.urljoin`, and refuses a URL no conforming parser can
  read (`https://ev%5cil.example/`) rather than inventing a host for it. Unicode
  hosts now reduce to their punycode form on both sides, so a rule key typed in
  Unicode matches the host a URL resolves to.
- **The `click` anchor gate runs its target through `validate_url`** rather than
  its own `read_policy.is_allowed` call, so where an anchor would navigate clears
  every check `navigate` applies to the same URL — the parse, the scheme gate and
  the allowlist — and the refusal says which one failed. One intended
  consequence: a plaintext `http://` anchor target now needs the same explicit
  `website_overrides` entry `navigate` needs for it, where before a read-allowed
  host admitted it on any scheme.
- **A `<label>` now labels one control, as the browser decides, not every field
  inside it.** `field_label` is what a `write-text` rule's `label` regex is
  matched against, so a field that read as carrying a label it did not carry was
  a field the operator never authorized. Both associations were resolved in the
  looser direction — "is there a label somewhere that mentions this field" — and
  the page writes the HTML:
  - A wrapping `<label>` labels its **first labelable descendant**. A second
    field dropped into the same `<label>` has no label at all, but inherited the
    first one's, so `label: '^Search$'` authorized `insert_text` into whatever
    else the page had tucked inside that label.
  - `for=` names the **first** element in the document with that id. On a page
    with a duplicate id, every later field answered to the same label while the
    browser labelled only the first.
  - `input[type=hidden]` is not labelable, so it neither takes a label nor
    shields the real field from being labelled.
  A field with no association now reports no label, which denies a label-keyed
  rule — the safe direction.
- **`labeled_control` follows the same rules**, so `is_label_activation` judges
  the control a label would really activate. `for=` is final when present: a
  label whose `for` names nothing, or names something unlabelable, activates
  nothing and no longer falls back to a control it happens to wrap.

### Changed
- **BREAKING: `software_webgl` is no longer a `new_blank_tab` parameter.** It is
  now the single global config key `infra.software_webgl` (a boolean, default
  `false`), hot-reloaded like the rest of the `infra` section. A call that still
  passes `software_webgl` is an error, and no caller can choose the mode per tab
  or per call any more.

  The parameter was a footgun, because each call re-asserted the mode for the
  whole Chrome process: leaving it out on a *later* tab of a session that needed
  it asked for software WebGL to be off again, which relaunched that profile's
  Chrome and closed every tab in it. The thing being chosen was never per-tab
  either — whether this host has a usable GPU is a fact about the machine — so it
  belongs where the other process-wide knobs live, next to
  `auto_restart_on_chrome_update`.

  The server remembers the mode it launched each profile's Chrome with, and an
  edit is **pushed** onto the browsers already running: the config poller that
  hot-reloads the allowlist (~10s) now runs a hook after each successful swap,
  and that hook replaces every live session's Chrome whose launched mode no
  longer matches the key. So turning the key on takes about a reload interval,
  not a tool call and not a reaper interval. The hook is registered by the MCP
  server, which owns both the refresher and the session store; the config layer
  still knows nothing about sessions or browsers.

  Two backstops stay in place for a push that found a session mid-request (it
  waits one driver-lock timeout, then leaves the stale mode alone rather than
  tearing down a browser under a call) or failed outright: `new_blank_tab`
  asserts the configured mode inside the driver hold before it opens the tab,
  and each session's reaper tick re-checks. Because the comparison is against
  what the browser was *launched* with rather than against the previous config
  value, a missed push is self-correcting, and a server restart, a session
  started under an older config and an edit made while nothing was running all
  converge the same way. The check is not gated by
  `auto_restart_on_chrome_update` (that key is about Chrome upgrades), and a
  session already in the configured mode is left strictly alone.

  **A relaunch closes that profile's tabs** and their ids stop working, exactly
  as it did when the parameter caused one, and as a Chrome-update restart does:
  expected collateral of a launch-time flag, documented in the `infra` samples.
  A push-driven relaunch has no call in flight to report it to, so the closed
  tabs are dropped from tracking and a later call on one of those ids gets the
  ordinary tab-gone answer. Turning the key on buys what it always did — on a
  GPU-less host Chrome offers no WebGL at all, and a browser advertising zero
  WebGL is a bot signal that gets order-data XHRs refused ([#29]).
- **BREAKING: the `new_blank_tab` result no longer carries `software_webgl`.**
  The mode is the operator's setting and nothing a caller can act on, so
  reporting it was dead weight in every result. `relaunched` stays, and is the
  one thing a caller does act on: true means this profile's Chrome was restarted
  and its other tabs were closed, so their ids must be re-opened rather than
  retried. For the same reason the WebGL mode is no longer mentioned in the
  model-facing text at all — neither the `new_blank_tab` docstring nor the
  server instructions string, both of which are sent to the agent on every
  session, and neither of which can act on an operator-only setting. (The
  instructions string is now shorter than it was before the parameter existed.)
  The README's mentions are gone too; the key is documented in the `infra`
  samples and the config schema.
- **`navigate` is handed the browser's serialization of the URL it validated.**
  `validate_url` returns what the browser will actually request, so a host-only
  URL gains its root path (`amazon.com` → `https://amazon.com/`) and a space is
  percent-encoded (`?q=hello world` → `?q=hello%20world`). The URL that was
  judged is now literally the URL that is driven.
- **A page selector written with a literal space no longer matches.** Paths reach
  a rule in the form the browser requests them, so `path: ['^/my file$']` must be
  spelled `^/my%20file$`. Dot segments, `%2e` and `\` were already resolved
  before matching; this is the same normalization applied consistently.

## [1.12.0] — 2026-11-29

### Changed
- **A press-key `keys` entry that is not a key now fails the config load**,
  naming the entry. Before, `'Esc'`, `'Return'`, `'control+h'` or
  `'Shift + End'` loaded fine and silently authorized nothing. Write W3C key
  names and `Mod+Key` chords (`'Escape'`, `'Enter'`, `'Control+h'`,
  `'Shift+End'`) or `'*'`. Hot reload keeps the last valid config if a save
  fails this check.
- **An uppercase letter under a modifier is the lowercase letter plus Shift.**
  `Control+H` and `Control+Shift+h` are one key, matching what the driver sends.
- **`insert_text` refuses text containing a WebDriver special-key code point**
  (U+E000–U+E05D), naming it. The driver presses those as keys (U+E009 is
  Control, U+E007 is Enter), so a value like `"\ue009v"` would have pasted the
  host clipboard, or submitted a form, in any field a write-text rule admits,
  without any press-key rule. This predates this release; it matters now that
  keys are rule-gated. `press_key` refuses those code points as a key too.
- **`insert_text` refuses `\t` in any field, and `\n` / `\r` in a
  single-line `<input>`.** The driver presses them as Tab and Enter: Tab moves
  focus, so the rest of the text would land in the next field, and Enter
  submits an `<input>`'s form. Newlines are still typed into a `<textarea>` or
  an editor. Send Tab and Enter with `press_key`.

### Added
- **Enough of the Google Docs editor to post suggested edits, inserts, comments
  and replies: `click` reaches ARIA menu entries, `press_key` sends any key or
  chord a rule lists, and `hidden_editor: true` admits an editor's hidden
  text-event target.** On a real Doc every route was refused at element
  integrity. Menu entries such as "Suggesting" or "Find and replace" are Closure
  `<div class="goog-menuitem" role="menuitem|menuitemradio">` with no tabindex,
  so `click` refused them ("not a clickable control") and so did `press_key`
  ("not a focusable control"). Selecting text in the canvas-drawn body needs
  Shift+Arrow, but `press_key` sent single control keys only. Docs takes typing
  in a zero-size contenteditable, which the visibility checks refuse.
  - `click` accepts the ARIA widget roles `menuitem`, `menuitemradio`,
    `menuitemcheckbox`, `option`, `tab` and `treeitem` as it accepts
    `role="button"`, judged on the first `role` token. The same checks apply:
    one visible, enabled, non-decoy match whose text fully matches the rule's
    `label`. `aria-disabled`, `aria-hidden`, `display:none`, decoy markup and an
    entry inside a closed (undisplayed) menu refuse. The click was already a
    real pointer sequence (pointerdown/mousedown/pointerup/mouseup/click), which
    is what Closure menus listen for.
  - `press_key` sends any key or chord: a named key (Enter, the arrows,
    Backspace, Delete, Insert, F1–F12, …) or one character, under any of
    `Control`/`Alt`/`Shift`/`Meta` (`Shift+ArrowRight`, `Control+Home`,
    `Control+Alt+m`, `Control+Alt+z`). It does so **only** when a matching
    rule's `keys` lists that exact key or chord (modifier order is
    canonicalized) or lists `'*'`, meaning any keyboard command on that rule's
    pages. **There is no built-in list of refused keys.** That opens two things
    an operator must weigh:
    - a listed character key, or `'*'`, lets `press_key` type text, which
      bypasses `write-text`'s label gate;
    - a listed `Control+v` / `Meta+v`, or `'*'`, pastes this machine's
      clipboard into the page.
    The owner chose this design.
  - **Changed: an `allow_all` profile now authorizes every key press**, the same
    as `keys: ['*']`: characters, editing keys, shortcuts and paste of the host
    clipboard into any page that profile opens. The owner chose this.
    Before, it granted the single control keys only. Element integrity, uploads
    (`allowed_upload_locations`), the scheme gate and the denylist are unchanged.
  - `hidden_editor: true` on a `write-text` or `press-key` page rule admits a
    hidden or zero-size `contenteditable` the rule's `label` (or, for
    write-text, `field_ids`) names: an editor's text-event target, such as Docs'
    `iframe.docs-texteventtarget-iframe` (reach it with `switch_to_frame`).
    Only an editing host qualifies, never an `<input>`/`<textarea>`: a hidden
    form field is the classic honeypot and is submitted with its form. Decoy,
    disabled and readonly hosts still refuse. `insert_text` types into such a
    target at the editor's caret without clearing it first. A visible
    `contenteditable` also counts as focusable for `press_key`.
  - On the hidden-editor path, keys go to the browser's focused element, so
    before each step browden checks three things: focus is on the admitted
    element (or inside it), that document has focus, and every ancestor frame
    has that frame focused. A page whose focus handler hands focus to another
    field, or to the parent page, gets nothing. Text goes one character per
    check. In a chord the modifiers go first and focus is checked again before
    the base key, so a modifier's keydown handler cannot redirect it.
    Residual: a page timer that fires between a check and its keys can still
    move focus for that one step, the same window the ordinary path has.
    CDP focus emulation is switched on only while those keys are sent and
    switched off afterwards, also on error. Without it, a window lacking OS
    focus defers focus events until the first key, after the check. A
    *displayed* `contenteditable` takes the ordinary path even under
    `hidden_editor: true`.
  - `allow_all` also admits hidden editors, consistent with its every-key grant.
  - `hidden_frames: [<css selector>, …]` on a `write-text` or `press-key` page
    rule lets `switch_to_frame` enter a hidden or zero-size iframe, on that
    rule's pages, that matches one of the selectors. Docs' text-event frame is
    zero-size, and `switch_to_frame` refused it ("target element is not
    visible"). It still refuses every other hidden frame: a frame the human
    cannot see is a common way to slip content past them, so entering one is
    opt-in, scoped by host and path. The selector is matched by the browser
    against the iframe element itself, not against the agent's selector string.
    An `allow_all` profile may enter any hidden frame (same-origin only, as
    below).
  - **Cross-origin embedded frames are ignored everywhere**, the owner's rule.
    browden already entered same-origin frames only. It judges the frame's live
    URL after load through the read gate (allowlist, Tranco, scheme, denylist),
    treats `about:blank` / `srcdoc` frames as their parent's URL, and re-checks
    the frame's origin on every later call, returning the tab to its top
    document if the frame moved. The refusal now reads "cross-domain frame
    ignored". The boundary is the exact origin (scheme, host, port), not the
    registrable domain: a frame on another `*.google.com` host inside
    `docs.google.com` is ignored too, because same-site is not same-author.
    `allow_all` is not exempt (the owner's decision): such a profile still
    ignores cross-origin frames, visible or hidden, though it may enter any
    hidden same-origin one. New e2e cases cover a hidden frame, visible
    otherwise or cross-origin, a frame that navigates itself cross-origin, an
    inherited `about:blank` hidden frame, and a denylisted frame URL.
  - New sample `allow_google_docs_suggestions.yaml`, scoped to one document
    path, which spells out each workflow. A new e2e runs on a local
    Google-Docs-like page (`test/e2e/pages/gdocs_like.html`) and drives every
    step through the MCP tools: switch to Suggesting; Find and replace from the
    Edit menu or by `Control+h` / `Tab` / `Enter` / `Escape`; select and delete
    a sentence with chords; insert after an anchor found by Find; add a new
    first line with `Control+Home` + `Enter`; read the body back through a
    `Control+Alt+z` screen-reader mirror; comment on a Find selection by
    `Control+Alt+m` or Insert → Comment; reply on a suggestion card with
    `Enter`. The refusals it checks leave the page unchanged.
  - **Proven only on the mock, not on the real Google Docs:** typing into the
    hidden text-event target, the caret and selection chords there, the Find
    match staying selected after Escape (no Google documentation found either
    way), `Control+Alt+m` / `Control+Alt+z`, and the shape of the screen-reader
    DOM.

## [1.11.0] — 2026-11-24

### Added
- **`upload_file` can name a file input that has no id or name, by its
  `accept`.** TikTok Studio's upload page has exactly one file input,
  `<input type="file" accept="video/*" style="display: none;">`, with no id,
  name or label, behind its own "Select video" button. `hidden_input: true`
  needed `field_ids`, and there was nothing to list, so `upload_file` refused it
  at gate 2 ("not a file input (or is a hidden/disabled/readonly/decoy
  element)") even under `label: '.*'`. An `upload-file` page rule may now list
  `accept: ['video/*']`: exact values compared with the input's `accept`
  attribute (whitespace around commas is ignored; no regex). It counts wherever
  `field_ids` counts for `upload-file`: with `hidden_input: true` it admits the
  hidden input, and without it, it authorizes a visible label-less one. Like an
  id, `accept` is page markup, honoured only on a host and path allow-listed for
  `upload-file` and only for a value the operator wrote. Since a value names a
  file type rather than a control, it reaches only an input with no id and no
  name, and only when that input is the one such file input on the page
  carrying the value: two id-less `video/*` inputs refuse, whichever one the
  selector picks. A truncated `accept` value never matches. Decoy, `disabled`
  and `readonly` inputs still refuse, the selector must still match exactly one
  element, and the schema rejects `accept` outside `upload-file`, anything but a
  non-empty list of non-empty strings, an empty comma-separated part, and `*` or
  `*/*`. `hidden_input: true` now needs `field_ids` or `accept`.

### Changed
- **The `upload_file` size cap is now config, and its default drops from 25 MiB
  to 1 MiB.** Behaviour change: with no size setting, a file over 1 MiB
  (1048576 bytes) that uploaded before is now refused with the same
  "over the N-byte upload cap" message. The cap was a hard-coded 25 MiB, so a
  72 MB video could not be attached anywhere, whatever the config said. The new
  top-level `max_upload_bytes: <positive int>` sets the default for every
  `upload-file` rule, and a rule may set its own `max_bytes: <positive int>`
  (no ceiling), which stands in for the default on the controls that rule
  admits, so one video page gets a big cap while receipts stay small. A rule's
  cap holds only for a control that rule admits: another rule on the same page
  cannot lend it a bigger one. When several rules admit the same control the
  largest cap wins (rules are additive), so `max_bytes` raises a cap and cannot
  tighten one. The size is read when the upload is checked; it bounds mistakes,
  not a party that can write inside an allowed upload location. `max_upload_bytes` is process-wide and refused inside a
  `profiles` entry; a profile raises the cap through `max_bytes` on its own
  rules. Both keys refuse a bool, zero, a negative, a float or a string at load.

## [1.10.0] — 2026-11-22

### Added
- **A Chrome left running after an upgrade is restarted on the next reaper
  tick.** apt (or any package manager) replaces the binary on disk, but the
  browser browden launched keeps running the old version, with its unpatched
  security holes, until something stops it, and the idle sweep never closes a
  session's last tab, so that could be weeks. Each reaper tick
  (`infra.reap_interval_seconds`, 2h by default) now compares the version the
  running Chrome reported when Selenium attached with what the binary the next
  launch would use prints for `--version`. When they differ it stops that
  profile's Chrome under the driver lock, so never in the middle of a request,
  and forgets its tabs; the next launch runs the new version. Its tabs
  close and logins held only in session cookies are lost, once per update. A
  version that cannot be read restarts nothing, the at-the-cap reclaim in
  `new_blank_tab` never restarts, and on Windows (where `chrome.exe --version`
  prints nothing) no update is ever detected. On by default; turn it off with
  the new `infra.auto_restart_on_chrome_update: false`, hot-reloaded like the
  other `infra` keys.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **A cancel that landed as the driver lock came free was swallowed on Python
  3.11.** `asyncio.wait_for` there returns the result instead of raising when
  the awaited call finishes in the same loop pass as the cancel, so a cancelled
  request ran its driver section anyway, and a cancelled reaper kept ticking
  (which hung event-loop teardown). The driver lock now waits under
  `asyncio.timeout`. Python 3.12+ was not affected.

## [1.9.0] — 2026-11-22

### Added
- **`upload_file` can reach a hidden file input, per rule.** Most sites hide the
  real `<input type="file">` and draw their own "Select files" button, which
  opens the OS file dialog that browden cannot drive. YouTube Studio's upload
  input, for example, is `display:none` + `aria-hidden`, so every gate refused
  it. An `upload-file` page rule may now set `hidden_input: true`, and its
  `field_ids` then also admit such an input despite `display:none`, the `hidden`
  attribute or `aria-hidden`, and the backend's live "is displayed" check is
  waived for that input only, so an input hidden by a stylesheet class or a
  hidden ancestor works too. Decoy markup, `disabled` and `readonly` still refuse, a
  label regex never admits a hidden input, and the schema rejects
  `hidden_input` outside `upload-file` or without `field_ids`.

### Changed
- **Every read and write tool now says how it stands with the DOM cache.** The
  read tools answer from a per-tab snapshot, and `click`, `insert_text`,
  `press_key` and `upload_file` already dropped it, so that the read after a
  write fetches the live page. No tool description said so, which left a caller
  unable to tell whether a read after a click was fresh without calling
  `invalidate_dom_cache` or `force_reload_tab` first (and a reload throws away
  the state the click has just built). Each write tool's description now states
  that the snapshot is dropped and that the *next read* rebuilds it, not the
  write. Each read tool's states that it answers from a snapshot and what
  retakes it. `invalidate_dom_cache` says it is for changes the page makes on its
  own, and `force_reload_tab` that its snapshot is taken as soon as the page has
  loaded.

  The rebuild stays with the next read on purpose. A snapshot taken inside the
  write would hold the page at the instant after the action, before the request
  a click sends has come back or the modal it opens has rendered, and every later
  read would be answered from that. The read that follows comes later and sees
  more. [docs/dom-reads.md](./docs/dom-reads.md#the-dom-cache-which-page-a-read-sees)
  has a new section listing everything that drops or keeps the snapshot, and how
  to poll a page that reacts late (#193).

- **browden runs on mcp 2.** The `mcp` requirement moves from `>=1.0,<2` to
  `>=2.3,<3`, and `uv.lock` from mcp 1.28.1 to 2.3.0. mcp 2 renamed `FastMCP`
  to `MCPServer` and takes the SSE host and port in `run()`; `MCP_HOST`,
  `MCP_PORT` and `MCP_TRANSPORT` work as before. The tool list a client
  receives (names, descriptions, schemas) and the results of calls are the same
  as under 1.28.1. Two things would have changed and are handled:
  - mcp 2 withholds the message of an exception a tool raises, so a refused
    call would have come back as a bare `Error executing tool navigate`.
    browden's tools still send the reason (`URL not on allowlist: …`,
    `no click rule authorizes …`, the browser's own error), in the same
    `Error executing tool <name>: <reason>` form.
  - The handshake's `serverInfo.version` is now browden's version. Under mcp 1
    it was the SDK's (`1.28.1`), and mcp 2 would have sent an empty string.

  What does differ, all of it mcp 2's own behaviour:
  - A request the client cancels gets no reply. mcp 1 answered it with a
    `Request cancelled` error. The tool call is cancelled either way.
  - A message POSTed to the SSE endpoint may be at most 4 MiB; a larger one
    is answered `413`. mcp 1 had no limit. Only an `insert_text` value of
    several megabytes could reach it.
  - An unknown method is answered `-32601 Method not found`, where mcp 1 said
    `-32602 Invalid request parameters`.
  - `capabilities.experimental: {}` is no longer in the handshake, and results
    carry mcp 2's new fields.
  - The server log gains one INFO line per failed tool call, with the failure's
    message. mcp 1 logged nothing for these.

  The lock drops `httpx`, `httpx-sse`, `httpcore` and `pydantic-settings`, and
  adds what mcp 2 depends on in their place: `httpx2`, `httpcore2`,
  `mcp-types`, `opentelemetry-api` and `truststore`. (#177)
- **A `multiple` file input is no longer refused.** It still holds exactly one
  file: `upload_file` takes one path, refuses any control character in it (the
  only way one path could name a second file to the driver), and empties the
  input first, because ChromeDriver appends to a `multiple` input's file list —
  a retried upload, or a file a human picked earlier, would otherwise go along.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **A write that fails partway no longer leaves the old DOM snapshot answering
  reads.** The snapshot was dropped only after a write returned. A write can
  raise after it has already changed the page: `insert_text` clears the field
  before it types, and on a page that re-renders the field on `change`, the
  typing raises on a node that is gone. The reads that followed were then served
  the page from before the write, until something else dropped the snapshot (a
  later write, a navigate, `invalidate_dom_cache`, the one-hour expiry). The
  snapshot is now dropped once the action has been attempted, whether it
  finished or raised.

  A write stopped before its action starts never touched the page and leaves
  the snapshot alone: one a gate refuses, as before, and now also one whose
  selector is invalid, which used to drop it. A write the browser turns down as
  the action starts (the element is no longer visible or enabled) now drops it,
  which costs the next read one fetch (#193).

## [1.8.1] — 2026-11-18

### Changed
- **`--enable-unsafe-swiftshader` is no longer passed on every launch.** It is
  now opt-in per session, as `new_blank_tab(software_webgl=true)`. The flag hands
  page scripts a software shader JIT — the reason Chrome gates it — so it is
  worth paying only where a site actually demands WebGL, rather than on every
  tab by default.

  What it bought is unchanged and still available: on a GPU-less host, Chrome
  offers no WebGL at all (measured headful on the deployment box — with the
  flag, WebGL 1 and 2 initialise and rasterise correctly; without it both
  `getContext` calls return `null`), and a browser advertising zero WebGL is a
  bot signal that gets order-data XHRs refused ([#29]). Sites that need it now
  need `software_webgl=true`, which is the regression to watch for.

  The parameter is a boolean defaulting to `false`, like `incognito`: every call
  states the mode it wants, so a caller that needs software WebGL passes `true`
  on every tab it opens, and a plain `new_blank_tab()` on the same profile asks
  for it to be off again.

  The flag can only be chosen as Chrome starts, so changing the mode relaunches
  that profile's Chrome and closes its other tabs; their ids are dropped the way
  a reap drops them. Asking for the mode already in force does nothing at all —
  no relaunch, no teardown — which is what keeps the ordinary path free. The
  `new_blank_tab` result reports the mode in force as `software_webgl` and
  whether this call relaunched the browser as `relaunched`.

## [1.8.0] — 2026-11-14

### Added
- **`new_blank_tab(incognito=true)`: a tab that starts signed out.** It gets its
  own cookie jar and storage, cannot see the profile's cookies (so none of its
  logins apply) and is not seen by them, and persists nothing. Useful for reading
  a site as a logged-out visitor, or signing into a second account without
  disturbing the profile's own session. Defaults to `false`, and the ordinary tab
  path is untouched — no CDP call, no new failure mode.

  The tab stays in the **same** profile and session, so the profile's allowlist
  rules govern it exactly as before; routing it to a different `profile_dir`
  would have moved it out from under those rules, which is deliberately not what
  this does. Implemented as an incognito *browser context*, created over Chrome's
  browser-level DevTools socket (`browden/web_navigator/selenium_chrome/cdp.py`)
  because chromedriver's own CDP session is page-scoped and answers
  `Target.createBrowserContext` with `{"code": -32000, "message": "Not allowed"}`.
  Selenium drives the resulting target like any other tab. A session's incognito
  tabs share one context, as incognito windows do; closing the last of them
  disposes it, so a later incognito tab cannot inherit the earlier one's logins.
  `list_tabs` and the `new_blank_tab` result now carry an `incognito` boolean.

## [1.7.0] — 2026-11-10

### Added
- **Latency budgets in the e2e suite.** `test/e2e/test_navigate_latency_budget.py`
  times `new_blank_tab`, `navigate` (cold and warm) and `query_selector_all`
  through the real SSE transport against a page served on `127.0.0.1`, and fails
  if a call crosses a budget set ~5x above the observed median. It is a tripwire
  for order-of-magnitude regressions, not a benchmark: a shared runner is far too
  noisy for tighter assertions. A cold-navigate failure prints the likely cause
  and both remedies. The deploy script runs it as its own post-deploy stage (5b)
  with timings printed into the deploy log, because the known latency faults are
  host state that CI structurally cannot see: a runner has no D-Bus session bus,
  so the portal stall below cannot occur there whether the fault is present or
  not. `BROWDEN_SKIP_LATENCY=1` skips that gate.
- **An install-time portal check.** `setup/onetime_setup.py` now reports whether
  the host's D-Bus secret portal is reachable, so a new deployment hears about
  the ~25 s first-navigation stall on the machine it is being installed on
  instead of rediscovering it as "browden is slow". Best-effort and non-fatal.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **A plain `SIGTERM` no longer orphans every Chrome the server launched**
  ([#183]). Browser teardown hangs off an `atexit` hook, and atexit does not run
  when a process dies from a signal's default disposition — so `kill <pid>` left
  each Chrome running and holding its profile's `SingletonLock`, blocking the
  next server that wanted that profile, while Ctrl-C cleaned up fine because
  `KeyboardInterrupt` unwinds. `main` now installs a SIGTERM handler that raises
  `SystemExit`, giving the signal the same ordinary unwind; the handler stays
  trivial because it runs on the main thread holding whatever locks that thread
  held, and the existing shutdown does the work on the way out. SIGKILL is
  deliberately not covered: `PR_SET_PDEATHSIG` fires when the *creating thread*
  exits, and Chrome is launched from an `asyncio.to_thread` worker, so the
  browser would die when that worker was recycled. The deployed unit's
  `KillMode=control-group` remains the backstop there.

[#29]: https://github.com/nishantsny/browden/issues/29
[#183]: https://github.com/nishantsny/browden/issues/183

- **The post-navigation title wait no longer pays selenium's 500 ms poll
  granularity** ([#181]). `WebDriverWait` checks its condition, then sleeps a
  fixed `poll_frequency` — 0.5 s by default — so a title that appeared just after
  the navigation returned still cost a full tick; py-spy attributed ~0.25 s of
  every navigate to that rounding. The condition is one cheap W3C round trip, so
  it now polls at 50 ms and pays the real wait instead. Measured on flipkart.com
  with a warm connection, the wait is genuinely 0.31 s there, which the old poll
  rounded up to 0.5 s. Behaviour is unchanged: the wait is still best-effort and
  still bounded by `TITLE_WAIT_SECONDS`.

[#181]: https://github.com/nishantsny/browden/issues/181

- **Chrome's password-store detection no longer has to stall the first
  navigation of every browser launch** ([#182]). Chrome asks D-Bus to activate
  the freedesktop secret portal; where that activation never completes — a failed
  or backend-less `xdg-desktop-portal`, the normal state of a non-GNOME or server
  session — Chrome waits out D-Bus's 25 s default reply timeout, and the first
  navigation waits with it (measured: 25.1 s to load a `127.0.0.1` page whose
  TTFB was 4 ms). Chrome's own timeout is not ours to shorten, so browden now
  answers the same question first, with a 1 s bound, and names the password store
  when nothing would be lost by it: with no session bus at all (a container, CI)
  Chrome lands on the basic store anyway, so it is named and the search skipped.
  Where the portal is broken but a secret service does work, browden logs a
  warning naming the remedy and changes **nothing** — switching stores there would cure the stall
  by re-keying the profile, making every cookie already stored undecryptable;
  Chrome drops those rows for good, which on a logged-in profile is a permanent
  logout. `BROWDEN_PASSWORD_STORE` (`basic`, `gnome-libsecret`, `kwallet5`, …, or
  `detect`) overrides the decision for an operator who has weighed that trade.

[#182]: https://github.com/nishantsny/browden/issues/182

## [1.6.0] — 2026-10-18

### Added
- **`list_profiles`: the agent can discover which profile to use.** A
  `profiles:` entry in the allowlist now takes an optional `description`, and
  the new `list_profiles` tool returns every configured profile's `profile_dir`
  with that text verbatim, plus which one is the default. Each entry's `source`
  is `allowlist` or `runtime`: a profile the allowlist doesn't name but a
  `new_blank_tab` call opened since the server started (or the default) is
  listed too, described as `none, created at runtime`. The server
  instructions tell the agent to call it before `new_blank_tab`, so it picks the
  credentialed profile or a scratch one by what each is for instead of guessing
  paths. The tool only reads the live allowlist; it never launches a browser.

### Changed
- **README: the intro now leads with the sandbox thesis rather than "read-only".**
  The opening pitched the project as a read-only shell that happens to be
  configurable, which undersold both halves of it: that the gates are
  deliberately *unintelligent* — host, path and visible-label regexes, with no
  model in them to persuade — and that they are extensive enough for an agent to
  roam and act. The new intro states what a sandbox for an intelligent system has
  to be (mechanical, fine-grained, auditable), tabulates the five gates and their
  defaults, and documents the scratch-profile posture (`allow_all` in its own
  Chrome profile), including what `allow_all` still does *not* relax: the
  denylist, the scheme gate, `allowed_upload_locations`, and the Tranco read
  check, which stays on unless the profile opts out explicitly. Docs only — no
  behaviour change.
- **A merge during the release e2e no longer blocks the tag (maintainers).**
  `deploy.sh --release` refused to tag unless the deployed commit was still
  `main`'s tip, so any PR merged during the ~7-minute e2e aborted a green run.
  It now tags the commit it deployed and tested, provided that commit is on
  `main` — the same ancestry check the `release` workflow makes.
- **Release skill: a merged prep PR is the go-ahead (maintainers).** After the
  `release: cut vX.Y.Z` PR merges, `maintainers/github-release/SKILL.md` now
  goes straight to the `--release` deploy instead of asking again whether to
  run it; it still asks when the version was already on `main`.

## [1.5.0] — 2026-10-04

### Added
- **The DOM-read caps are now visible from the tool schema, and documented.** The
  four read tools truncate `text` at 2000 chars unconditionally, cap attribute
  values at 256, and hide outer HTML behind `include_html` — but none of that
  reached an MCP client, which saw four bare typed params. A caller whose payload
  was one large node (a JSON blob rendered in `<pre>`) would reasonably pass a big
  `max_html_bytes`, get 2000 chars of `text` back, and conclude the tool clamps
  output; `max_html_bytes` in fact caps `html` alone and is inert unless
  `include_html=True`. `include_html`, `max_html_bytes`, `limit` and `offset` now
  carry `description`s in the JSON schema, each tool's docstring states the caps,
  and the new [docs/dom-reads.md](./docs/dom-reads.md) documents every cap and
  every field of a returned node — with a README recipe for reading a large
  payload out of a page. No behaviour change: the caps themselves are
  unchanged (#148).
- **`click` can activate a `<label>` bound to a radio or checkbox.** Pages
  routinely hide the native `<input type=radio|checkbox>` in CSS
  (`position:absolute;left:-9999px`, or `display:none`) and draw the visible
  control as a `::before` on its `<label>`. Every route was refused: the input is
  the wrong tag for `click` and, not being rendered, `press-key` rejected it as
  invisible — and the label was neither a clickable tag nor focusable. Such forms
  were readable but undriveable. A `<label>` is now a clickable control when it
  resolves (by `for=` idref, or by wrapping) to a real, enabled, non-decoy radio
  or checkbox; gate 3 matches the **label's own visible text**, which is the
  string a human reads next to the control and a better authorization surface
  than the hidden input's `id`. Only radio and checkbox qualify: a label bound to
  a text field merely moves focus, and one bound to a submit button would let a
  label's text stand in for a button's own gated text. The relaxation that lets a
  hidden target through applies *only* to the control — the label itself is still
  held to full visibility, so nothing invisible to a human is clickable, and
  decoy/`disabled`/`type=hidden` targets are refused either way. `press-key` is
  unchanged. Worked sample:
  [`configs/samples/allow_label_activation.yaml`](./configs/samples/allow_label_activation.yaml) (#146).
- **`upload-file` write action: attach a local file to an `<input type=file>`.**
  New `upload_file` tool, for the one control no existing action could drive:
  `write-text` excludes `type=file` by design, and clicking a file input opens the
  operating system's own file dialog, which is not part of the page and which
  browden cannot drive. The motivating case is attaching a receipt image to a
  Splitwise expense. It is a section of its own, **never** a widening of
  `write-text`'s accepted input types: reading a file off your disk and handing it
  to a website is a different capability from typing into a box, so a host already
  trusted to receive typed text (`label: '.*'` is common) gains nothing from this.
  Four default-deny gates: host+page, a real visible non-decoy non-readonly file
  input, the control authorized by a matching rule's `label` **or** `field_ids`
  (the id half carries this one — a file input routinely has no visible label at
  all, as Splitwise's does not), and a new filesystem gate. `field_ids` is
  therefore now accepted under `upload-file` as well as `write-text`. The path is
  resolved **once**, by the gate, and that exact path is what the browser is
  handed — never a second resolve of the caller's spelling, which could land
  somewhere the gate never saw if a symlink inside an allowed location were
  replaced in between. A path containing a control character is refused (the
  driver splits a path on newlines, so one would name a second file), and a
  `multiple` input is refused for now, so one admitted path is one file at the
  browser.
- **`allowed_upload_locations`: a new top-level allowlist section bounding what may leave the
  machine.** Required for `upload-file` — with none configured nothing is
  uploadable, **including under `allow_all`**, which grants authority over pages
  and says nothing about the filesystem. Deliberately not per-host: it bounds
  which files may be sent anywhere at all, independently of where they are going.
  Without it, "upload to host X" would mean "exfiltrate `~/.ssh/id_rsa` to host
  X". A path is expanded (`~`) and **fully resolved** — through `..` segments and
  every symlink — before it is compared, so neither a traversal
  in the path the agent passes nor a symlink planted inside one reaches outside it; the file must also exist, be a regular file, and be under a 25 MiB cap. A
  profile's locations are additive over the global ones, like every other rule. Worked
  sample: [`configs/samples/allow_receipt_upload.yaml`](./configs/samples/allow_receipt_upload.yaml) (#147).
- **iframe inspection (#117).** New `switch_to_frame`, `switch_to_parent_frame`
  and `switch_to_default_content` tools focus a tab on an `<iframe>`, so the
  existing DOM-read tools (`query_selector`, `get_element_by_id`, `screenshot`,
  …) can inspect its contents, which were previously invisible (the tools only
  ever saw the top document). The frame focus is replayed across the
  window-refocus that nearly every op performs, and reset on `navigate` /
  reload (#118).

### Security
- **A reload redirected off-list no longer fetches the page it landed on.**
  `force_reload_tab`, and a read whose cached snapshot had expired, reloaded the
  tab and fetched its HTML *before* checking where the reload landed. The agent
  never received that page (the landing was bounced and the request refused),
  but its content still left the browser into browden's memory. The landing is
  now checked between the reload and the fetch.
- **Reads and writes gate what was actually fetched, not just the URL seen first.**
  Inside one driver hold, the page's own JS could still navigate between the
  URL check and the fetch, and a write's gates judged a parse of the page while
  the backend then re-found the selector live. Now a read's HTML and its
  `document.URL` come from one script and that URL is gated; a write's page,
  URL, live match count and element come from one script, the gates judge that
  snapshot, and the action runs on that exact element (a replaced element is
  refused as stale). A screenshot re-checks the URL after the capture. The soup
  cache is keyed by URL, so a tab whose page navigated itself is never answered
  from a snapshot of the page it left.
- **`switch_to_frame` is same-origin only and gates the frame as its own
  document, in the one driver hold that switches.** The focused page must be
  read-allowed, the iframe's declared `src` is checked *before* switching, and
  the frame's actual `document.URL` must be read-allowed **and** same-origin
  with the top page *after* switching. All of it runs in the same hold as the
  switch, so nothing (a concurrent `navigate`, a config hot-reload) can land
  between a check and the move. The frame is recorded only once admitted; on any
  failure, including an error reading the landed URL, the focus is put back
  where it was. Cross-origin frames stay refused in this release: reads and
  writes inside a frame are judged by the frame's own URL, but allowing other
  origins is left to a later change. `switch_to_parent_frame` /
  `switch_to_default_content` **re-verify the landed document on every call**,
  not just on entry: another process may have navigated an ancestor (or the top
  page) to an untrusted URL while we were deeper in the tree. On refusal the
  focus retreats to the top document and the call raises. Inside a frame the
  gates never judge the top page in its place: if the frame's URL can't be
  read, the frame has been removed from the page, or a stale-snapshot reload
  returned the tab to its top document, the call is refused with a
  `FrameFocusError` (once; the tab is then at its top document) and the agent
  re-enters the frame. Same-origin is the exact origin (scheme, host and port), and it holds on
  every call, not only on entry: each call re-enters the frame only while the
  top page is unchanged and the frame still holds a document of its admitted
  origin, otherwise the frame is lost. A `screenshot` inside a frame also gates
  the top page's URL, since the capture shows the whole viewport. Writes inside
  a frame are allowed, each judged by the frame's own URL under its own rules
  (a `srcdoc` frame has its parent page's URL, so the parent's rules apply). Returning to the top page (`switch_to_default_content`, or an ascent that
  reaches it) needs only the read check, so a tab at `about:blank` or an
  override-allowed `file://` page can always be returned to, and
  `force_reload_tab` recovers from a lost frame in one call. A worked sample,
  [`configs/samples/allow_iframe_access.yaml`](./configs/samples/allow_iframe_access.yaml),
  shows which frames a portal page can enter and where writes inside them apply.
  Every frame tool judges against the tab's own profile's rules. A frame the
  page wrote itself (`srcdoc`, or an `about:blank` frame filled in by script)
  has no URL of its own and is judged by the URL of the same-origin page that
  wrote it; one the browser keeps from reading that page (a sandboxed frame's
  opaque origin) keeps its `about:` URL and is refused (#118).

### Changed
- **Local test runs keep temp dirs only for failed tests (maintainers).**
  `tmp_path_retention_policy = "failed"` in `pyproject.toml`. Each e2e test's
  `tmp_path` holds a whole Chrome profile, and pytest's default kept every
  test's for the last three runs: about 1.5-2 GB per full e2e run left in
  `/tmp`. A failing test's dir is still kept for debugging.
- **No test stubs a private method (tests).** 19 stubs in 13 tests replaced a
  private helper: the backend's `_launch_chrome`, `_wait_for_devtools`,
  `_free_port`, `_chrome_args`, `_clear_stale_singletons`, `_terminate` and
  `_wellknown_chrome_paths`, and the session's `_run_driver`. A test that
  stubs a helper keeps passing after that helper is renamed or deleted (the
  patch just recreates it), which is how a removed helper reached CI on #118.
  Each test now fakes only the external boundary underneath:
  `subprocess.Popen`, the DevTools `urlopen` probe, the port, the clock, the
  filesystem, `asyncio.to_thread`, or a constructor argument. The private code
  runs for real. No test was removed.
- **`GatedPage` is the only code that reads page content or acts on a page.**
  Session methods get a `GatedPage` (`session_management/gated_page.py`) for
  every read, write, navigation and reload, and never call the backend's content
  methods themselves. `test/unit/mcp/test_gated_page_guard.py` fails the build
  if any other module does, and every backend method must be classified there as
  lifecycle or content. The soup cache is now a plain store; fetching and
  reloading moved into `GatedPage`. **Backend interface:** `get_tab_html` is
  replaced by `page_snapshot`, `target_snapshot` is new, and
  `click_element` / `insert_text_element` / `press_key_element` are replaced by
  `click_target` / `insert_text_target` / `press_key_target`, which act on the
  element a snapshot returned.
- **One race table for every page-touching tool (tests).**
  `test/unit/mcp/test_gate_races.py` classifies each tool that reads, writes,
  navigates or reloads in a single `TOOLS` table (`READ` / `WRITE` /
  `LANDING`). Each tool runs through every race of its kind: paused at each
  backend call it makes while a concurrent `navigate` to a readable-but-unwritable
  page, or to a URL redirected off-list, queues behind it. After every race
  one invariant is checked: no off-list content left the browser, and no write
  landed on a page without a write rule. This replaces the separate read and
  write race lists. A new tool is covered by adding one entry.
- **`list_tabs` gates and closes off-list tabs in the listing's own hold.**
  The server used to list a profile's tabs, check each URL against the read
  gate, and then close the off-list ones in separate driver holds. The session
  now does all three in one hold, through the `ReadGate` the tool hands it. So
  `server.py` no longer calls any gate predicate itself, and no other request
  can run between the check and the close. The listing behaves the same: an
  off-list tab is closed (best-effort; the last tab can't be) and never listed.
- **The ungated `BrowserSessionManager.document_url()` is removed
  (internal).** It read a tab's URL in a hold of its own, so a check built on it
  was stale by the time anything acted. That's the separate-hold pattern
  GHSA-4mgj-cwrw-795x fixed. The gates already read `backend.document_url()`
  inside the hold they guard, and nothing in browden used the session method.

## [1.4.0] — 2026-10-04

### Changed
- **GitHub Release pages lead with the CHANGELOG section (maintainers).** The
  `release` workflow used `--generate-notes` alone, so a Release page listed
  only the titles of the PRs merged since the previous tag, and none of the
  changelog's explanation or compatibility notes. It now puts the tag's
  `## [X.Y.Z]` section first and keeps GitHub's PR list below it. A tag whose
  version has no section (or an empty one) fails the workflow before `stable`
  is promoted.

### Security
- **Write actions are decided and performed as one unit
  (GHSA-4mgj-cwrw-795x).** `click`, `insert_text` and `press_key` used to gate
  the page, query the element, judge it and act in three separate driver-lock
  holds, reading the live config twice. So a concurrent `navigate` on the same
  tab could land the action on a page no write rule authorizes, and a config
  hot-reload between the two reads could authorize an action neither config
  allows. The session now runs every gate and the action in one hold, against
  one read of the rules and a fresh parse of the live page rather than the DOM
  cache.
- **Reads are gated on the page they actually read.** The DOM reads and
  `screenshot` checked the tab's URL in one driver-lock hold and read it in
  another. So a concurrent `navigate` to an allowed URL that redirects off-list
  could hand the read the off-list page. Separately, a read whose cached
  snapshot had expired reloaded the tab without re-checking where the reload
  landed. The session now checks the live URL in the same hold as the read, and
  gates the landing of every navigation and reload (including the cache's TTL
  reload) before that hold ends. An off-list landing is bounced to
  `about:blank` there, so no other request sees the tab off-list.
- Design and tradeoffs for both: `docs/design/gate-atomicity.md`.

## [1.3.1] — 2026-10-04

### Changed
- **Deploy script syncs the service's venv from `uv.lock` (maintainers).**
  Step 2 used `uv pip install -e`, which resolves `pyproject`'s ranges: it
  never moved an already-installed package to its locked version, so the live
  service drifted from what CI and the e2e venv test (it was five packages
  behind the lock). It now runs `uv sync --locked`, the same locked install
  `setup/onetime_setup.py` and the e2e venv use. The sync is exact, so the
  first deploy also removes a stale `browser-guard` 0.1.0 editable install
  left over from the project's old name. A stale `uv.lock` now fails the
  deploy before the service restarts.

## [1.3.0] — 2026-09-30

### Added
- **`invalidate_dom_cache` tool.** Drops a tab's cached DOM snapshot so the next
  read re-fetches the live HTML, without reloading the page — the fix for a
  change the *page itself* made after the snapshot was taken (its own JS
  revealing a panel, an infinite-scroll batch landing). Unlike `force_reload_tab`
  it issues no page load, so JS-built DOM state survives. It drives no browser
  action and returns no page content, so it isn't read-gated; reads stay gated on
  the tab's live URL at read time. A tab that is gone returns the usual tab-gone
  envelope (#137).
- **Profile-scoped allowlist rules (#139).** A `profiles:` block scopes the
  *whole existing rule grammar* — `denylist`, `read`, and every write action —
  to one browser profile directory, so loosening rules for one kind of work no
  longer loosens them everywhere. A profile's rules are additive over the global
  ones (a profile with no block gets exactly the global rules, so existing
  configs are unchanged), the denylist is unioned and still wins, and `infra`
  stays global and is rejected inside a profile block. Keys are canonicalized
  the way the session layer canonicalizes a caller's `profile_dir`, so
  `~/.cache/browden/p` and its resolved path name one profile; a relative key
  fails the load rather than sitting inert. Per-profile edits hot-reload like
  every other rule (#143).
- **`allow_all: true` inside a profile.** Opens every write action and
  every read *in that profile*, so an agent can be pointed at a fresh scratch
  profile and work without a config edit per host. The Tranco popularity check
  stays **on** under it — turned on for the profile even if the global config
  had it off — so broad browsing covers the established web while an unranked
  host still needs a deliberate act (`read: {tranco: {enabled: false}}` in the
  same block, or a named override). It never enables `file://` or plaintext
  `http://`: those still require a host named explicitly in
  `website_overrides`. The denylist still wins. `allow_all` at the top level is
  rejected — it describes one browsing identity, not every profile at once
  (#144).
- **README: scoping rules to a profile.** Documents the `profiles:` block and
  `allow_all`: additive rules, the unioned denylist, inherited `read` settings,
  canonical keys, `infra` staying global, and what `allow_all` keeps (the
  Tranco net and the scheme gate) (#145).

### Changed
- **Unknown top-level config sections are refused.** A section that is not
  `denylist`, `read`, `infra` or a write action (`click`, `write-text`,
  `press-key`) now fails the load with `unknown section '<name>'` and the list
  of allowed ones. Before, any such key was accepted as a write action no gate
  ever consults, so a typo like `clik:` loaded cleanly and silently authorized
  nothing. At startup this is a config error; on hot reload the last-good
  config stays in force, as for any invalid edit.
- **`ActionAllowlist` renamed to `BrowdenRuntimeConfiguration` (internal).** The
  class that holds one loaded config (the `infra` caps plus the rules) now lives
  in `validator/runtime_configuration.py`; `AllowlistRefresher` and
  `load_allowlist()` became `RuntimeConfigurationRefresher` and
  `load_runtime_configuration()`. Names that refer to the config *file* are
  unchanged (`allowlist.yaml`, `--allowlist`, `$BROWDEN_ALLOWLIST`), as are
  error messages. Maintainers: the first deploy that pulls this fails at step 3,
  because bash keeps running the already-open old copy of the deploy script,
  which calls `load_allowlist`. It aborts before the restart; re-run it (#150).
- **Access rules split out of the runtime configuration (internal).**
  `BrowdenAccessRuleSet` (`validator/access_rule_set.py`) now holds the
  denylist, the read gate and the write-action rules; `BrowdenRuntimeConfiguration`
  keeps the process-wide `infra` caps and reaches the rules through
  `.access_rules`. Write actions are read by name from `WRITE_ACTIONS` rather
  than by excluding reserved keys, so a new top-level section can never be
  mistaken for one. No config behaves differently; groundwork for per-profile
  rules (#139) (#140).
- **Gates are handed the access rules, not the whole configuration (internal).**
  `ensure_url_allowed`, `check_action_host` and the `validate_*_target` gates
  take a `BrowdenAccessRuleSet`, and `BrowdenRuntimeConfiguration` no longer
  forwards `read_policy` / `denylist` / `is_denied` / `section` / `rules_for`:
  `.access_rules` is the only route to a decision. No gate's order or outcome
  changes; groundwork for handing each request its own profile's rules (#139)
  (#141).
- **One profile-path canonicalizer, one per-section schema check (internal).**
  `common.profile.canonical_profile_dir` is the `expanduser().resolve()` the
  server applies to a caller's `profile_dir`, now shared so anything else that
  names a profile reduces it identically. The schema's per-key checks are
  lifted into `_check_section` (with `_check_infra` / `_check_write_action`),
  which is also where an unknown section is refused. No config behaves
  differently; groundwork for profile-scoped rules (#139) (#142).
- **`Allowlist` renamed to `HostRuleMatcher` (internal).** The class that matches
  a (host, page) against per-host page rules backs the denylist and the read
  overrides as well as the write actions, so "allowlist" misdescribed it. Its
  factories (`create_allowlist` / `create_denylist`), module and behavior are
  unchanged (#154).
- **Schema test for a mistyped section inside a profile (internal).** Pins that
  `profiles: {<dir>: {clik: ...}}` fails the load with
  `profiles.<dir>: unknown section 'clik'`, as a top-level typo does (#153).
- **Deploy script's post-deploy e2e runs in a private temp dir (maintainers).**
  `release_new_version.sh` points the e2e run's `TMPDIR` at a fresh
  `browden-e2e.*` dir, so pytest's `tmp_path` dirs and Chrome's scratch dirs
  land there instead of `/tmp`, where they had filled the root filesystem. The
  dir is removed after a green run and kept (its path in the failure message)
  after a red one; each run first sweeps leftover `browden-e2e.*` dirs. The live
  service's Chrome never sees this `TMPDIR` (#151).
- **Deploy script's e2e venv is no longer kept between runs (maintainers).**
  `release_new_version.sh` used to build the post-deploy e2e venv at
  `~/.cache/browden/e2e-venv` and keep it forever (~110 MB). It now lives in
  the run's private `browden-e2e.*` temp dir, so it is removed after a green run
  and kept with the logs after a red one until the next run sweeps it. Setting
  `BROWDEN_E2E_VENV` still gives a persistent venv, which the script never
  removes.
- **Release skill: the version-bump PR is built in a temporary worktree
  (maintainers).** `maintainers/github-release/SKILL.md` now says to prepare
  the `release: cut vX.Y.Z` PR in its own `git worktree` (never the release
  worktree, which must stay clean for the deploy), relock with
  `uv lock --offline`, keep that worktree until the PR merges, and then remove
  it along with the local `release/v*` branch. A later run's preflight clears
  any leftover one.

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **`mcp` is pinned below 2.** The dependency was `mcp[cli]>=1.0` with no
  upper bound, so a fresh install resolved to mcp 2.x, which renamed `FastMCP`
  and cannot import browden at all. It is now `mcp[cli]>=1.0,<2`; `uv.lock`
  still pins 1.28.1, so locked installs are unchanged.
- **Deploy script's e2e venv is built from `uv.lock` (maintainers).** It was
  built with `uv pip install -e`, which ignores the lock and resolves every
  dependency to its newest release, so the post-deploy e2e tested a set of
  packages nothing else runs. It now uses `uv sync --locked --extra dev`, the
  same install CI uses, and fails if the lock is stale.

## [1.2.1] — 2026-07-29

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- **Concurrent requests to one profile no longer read each other's tabs.** A
  session's tabs share one focused window and one (not thread-safe) WebDriver,
  but the MCP server dispatches every incoming request concurrently — so two
  in-flight tools would interleave their `select_tab` + read, and a tab came
  back with whichever document won the last focus change. Each
  `BrowserSessionManager` now holds an `asyncio.Lock` that every driver touch
  goes through, making "focus the tab, then act on it" atomic: concurrent
  requests queue and each re-selects its own tab when its turn comes. A new e2e
  test fires ten simultaneous reads at ten tabs in one session and asserts each
  gets its own page — it failed on 6/10 tabs before this change.

### Changed
- **Concurrency contract, restated.** Concurrent requests within a session are
  now *safe* (serialized) rather than unsupported; they are still not *parallel*
  — use separate `profile_dir`s for that. The MCP instructions, the
  `new_blank_tab` / `list_tabs` descriptions and the README's Profiles section
  say so.
- **A request that waits more than 10s for its session gives up.** Rather than
  queueing forever behind a wedged operation, it returns
  `{"error": "browser session busy — ...", "id": ...}` (`SessionBusyError`) and
  can be retried. `list_tabs` reports a busy profile in place of that profile's
  tabs instead of failing the whole listing or silently showing none.
- **Cleanup takes the same lock.** Both sweep callers — the reaper's tick and
  `new_blank_tab`'s at-the-cap reclaim — drive the browser (`list_handles` /
  `close_tab`), so both now run through `_sweep_idle_locked`. Best-effort: a
  sweep that can't get the lock in time is skipped and the next tick catches up.
  This replaces the old `_driver_busy` flag, which the lock subsumes.
- **Idle cleanup is no longer done on the request path.** Every tool call used
  to run the idle sweep first — a live `list_handles()` round-trip to the browser
  on *every* call, to maybe close a tab that had been untouched for an hour. The
  sweep now runs only on the reaper's timer, so a tool call costs exactly the
  driver work it asked for.
- **The reaper's cadence moved to the config: `infra.reap_interval_seconds`,
  defaulting to 7200 (2h).** Like every other allowlist setting it is
  live-reloaded: the reaper re-reads it each tick, so an edit lands on the
  next wake-up without restarting the server. A tab is now closed between 1h
  (`IDLE_TTL_SECONDS`) and 1h + one interval after its last *agent* use; lower
  the interval to reclaim tabs sooner.
- **Hitting the per-session tab cap now reclaims idle tabs and retries.** With
  tool calls no longer sweeping, a session whose tabs had gone idle would sit
  wedged at `max_tabs_per_session` until the reaper's next tick; instead
  `new_blank_tab` sweeps once when it finds the session full and tries again.
  It is the only sweep outside the reaper's tick, so the cost falls on the rare
  request that would otherwise fail rather than on every call — and
  `session limit of N tabs reached` now means there was genuinely nothing idle
  left to reclaim.
- One consequence of dropping the lazy sweep remains, bounded by the interval:
  tabs the human closed in Chrome stay tracked until the next reconcile. Acting
  on one already returned the tab-gone envelope, so this is a bookkeeping delay,
  not a behaviour change for the agent.

## [1.2.0] — 2026-07-28

### Added
- **`press-key` write action.** A new tool/section that focuses an element and
  sends a single **control key** (Enter/Space/Tab/Escape/arrows/Home/End/
  Page{Up,Down}) — keyboard activation for controls a coordinate `click` can't
  reach, e.g. `tabindex` list rows or ARIA widgets that aren't `<button>`/`<a>`.
  Default-deny, gated in parallel to `click`: the element must be a real, visible,
  non-decoy **focusable** control (`is_focusable_control` — natively focusable or
  carrying `tabindex`; a bare `<div onclick>` is refused), the key must be a
  control key (never a character — typing stays `write-text`'s job), and some
  page rule matching the URL must admit the control by `label` **and** list the
  key in a new per-rule `keys:` set. Not hit-tested, so it also isn't blocked by
  overlays. Sample: `configs/samples/allow_press_key_activation.yaml` (#126).

## [1.1.0] — 2026-07-22

### Added
- **Page-scoped allowlist rules.** A `click` / `write-text` host, or a
  `website_overrides` entry, may now map to an ordered list of page rules —
  each scoping its `label` / `field_ids` (or read access) to only the pages its
  `path` selector matches, with `match_on: path` (default) or `match_on: url`
  (path + query + fragment, for hash-routed SPAs). Authority is per page rather
  than per registrable domain, and every pre-existing config still loads (#123).

### Security
- The read/write tools now gate on the **focused document's URL** (`document.URL`,
  via the new `backend.document_url()`) instead of the top-level `current_url`.
  These are identical today — nothing shifts the driver off the top document — so
  this is behavior-preserving; the point is that every read/write validation is now
  keyed on the document actually being acted on, so once frame focus exists the gates
  validate the frame's own URL rather than the top page's. Navigations still validate
  the target URL, and `list_tabs` still gates each tab's top URL.

## [1.0.0] — 2026-07-18

First stable release: hardens the safety perimeter across the board and pins the
install to a reproducible, locked dependency set.

### Security
- Gate DOM reads, screenshots, and reloads on the tab's **live** URL, and close
  (not just hide) off-allowlist tabs in `list_tabs` (H2, #84).
- Match Tranco membership on the host's **registrable domain** via the Public
  Suffix List, so shared-hosting subdomains (`evil.github.io`) never inherit
  the provider's rank; one shared host canonicalizer for every gate — trailing
  dots and `www.` can no longer make two gates disagree (H1/H3, #85, #81).
- **https-only scheme gate**: `file://` / `ftp://` / plaintext `http://` are
  refused unless the host is explicitly opted in via `website_overrides`
  (M2, #76).
- Re-validate the **post-redirect landing URL** on navigate/reload; an
  off-allowlist landing bounces the tab to `about:blank` (M3, #74).
- Normalize URL paths (`%2e`, `.` / `..` segments) before allowlist matching,
  the way Chrome resolves them (M1, #75); allow-list path regexes must match
  the whole path (#79).
- Pin the Chrome DevTools websocket origin instead of
  `--remote-allow-origins=*` (M4, #73); make `--no-sandbox` opt-in only
  (`BROWDEN_NO_SANDBOX`, #80).
- XML-escape values rendered into the Windows task definition (#83).

### Added
- Hot-reload the allowlist config every ~10s while the server runs; a bad edit
  keeps the last-good policy (#88).
- Fetch the Tranco snapshot by resolving the current daily list id, under a
  bounded read cap (#94); default read-allowlist `top_n` raised to 1M (#77).
- Setup records perimeter provenance in `allowlist.yaml`: the Tranco list id
  and sha256 checksums of the fetched Tranco/PSL snapshots, written as a
  greppable comment block, so an install is auditable and reproducible (#112).

### Changed
- Uniform tab-targeting in the backend (callers always focus first) and a
  single per-tab op skeleton in the session manager (#93, #89, #91).
- Reproducible installs: commit `uv.lock` and adopt the `uv sync` flow — the
  one-time installer and CI install the exact locked set with `--frozen`, while
  local development stays free to re-resolve (#107).
- Memoize `PopularityAllowlist.contains` per instance so repeated allowlist
  lookups skip the redundant registrable-domain work (#110).

- **`deploy.sh --cut` runs the prep PR's CI and the local checks concurrently.**
  It used to open the prep PR, wait for CI to go green, merge, and only then
  deploy and run the e2e — two waits of roughly twenty minutes, serialized, for
  no reason: CI tests the code while the local run tests this host's live
  service, and neither needs the other's result. The PR is now opened first and
  the local deploy + e2e runs while CI does, with the merge happening once both
  are green. A release goes from about 45 minutes to about 25. No background
  jobs are involved — the concurrency is free, because CI runs on GitHub whether
  or not the script is blocked on it. Deploying before the merge is sound
  because the prep commit carries only `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md`, so the e2e exercises the same code that is about to be tagged;
  the service is redeployed after the merge to pick up the bumped version, and
  that second pass is skipped when it would only restart the service to reach
  the commit it is already on.
- **The prep PR is merged with `--admin`.** `main`'s ruleset requires an
  approving review and a code-owner review, and GitHub does not let a PR's
  author approve their own — so an unattended `--cut`, whose prep PR it authored,
  could never satisfy it. The repository's admin role is already a bypass actor
  for pull requests. Because `--admin` bypasses required status checks too, the
  script's own checks-green wait is now the last gate before `main`; it is fatal
  on a failed check, and a test pins that the merge stays after it.

### Fixed
- `select_tab` serializes `selected` as a real boolean and returns the tab-gone
  envelope when the target tab has disappeared (#108).
- Logging resolves `stderr` at emit time and no longer emits atexit teardown
  noise after unit runs (#109).

## [0.1.0] — 2026-07-07

Initial public release.

- MCP server over a real, **undetected** Chrome: browden launches Chrome
  itself (no chromedriver automation flags) and attaches Selenium over the
  DevTools port.
- Read-first tool surface: tab management (`list_tabs`, `new_blank_tab`,
  `select_tab`, `close_tab`, `navigate`, `force_reload_tab`), server-side DOM
  queries (`get_element_by_id`, `get_elements_by_class_name`,
  `query_selector`, `query_selector_all`), and `screenshot`.
- Three-layer YAML policy: an always-wins **denylist**, a **read allowlist**
  (Tranco top-sites plus per-host path-regex overrides), and **default-deny
  write actions** (`click`, `insert_text`), each gated per host by a required
  visible-`label` regex — with anti-decoy integrity checks against
  agent-targeted page bait.
- One profile = one Chrome: per-profile sessions run concurrently; per-tab DOM
  cache with idle-tab reaping; resource caps (`infra.max_browser_sessions`,
  `infra.max_tabs_per_session`).
- One-time setup for Linux/macOS/Windows: venv install, sample allowlist,
  Tranco snapshot fetch, and an optional background SSE service via the native
  service manager (systemd / launchd / Task Scheduler).
- Apache-2.0.

[Unreleased]: https://github.com/nishantsny/browden/compare/v1.14.0...HEAD
[1.14.0]: https://github.com/nishantsny/browden/compare/v1.13.0...v1.14.0
[1.13.0]: https://github.com/nishantsny/browden/compare/v1.12.0...v1.13.0
[1.12.0]: https://github.com/nishantsny/browden/compare/v1.11.0...v1.12.0
[1.11.0]: https://github.com/nishantsny/browden/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/nishantsny/browden/compare/v1.9.0...v1.10.0
[1.9.0]: https://github.com/nishantsny/browden/compare/v1.8.1...v1.9.0
[1.8.1]: https://github.com/nishantsny/browden/compare/v1.8.0...v1.8.1
[1.8.0]: https://github.com/nishantsny/browden/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/nishantsny/browden/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/nishantsny/browden/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/nishantsny/browden/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/nishantsny/browden/compare/v1.3.1...v1.4.0
[1.3.1]: https://github.com/nishantsny/browden/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/nishantsny/browden/compare/v1.2.1...v1.3.0
[1.2.1]: https://github.com/nishantsny/browden/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/nishantsny/browden/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/nishantsny/browden/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/nishantsny/browden/compare/v0.1.0...v1.0.0
[0.1.0]: https://github.com/nishantsny/browden/releases/tag/v0.1.0
