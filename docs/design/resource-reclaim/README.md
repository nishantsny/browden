# Resource reclaim

**Goal.** browden reclaims what it starts, and measures that it did. Chrome
sessions an agent no longer uses are retired instead of living until the
service stops. Disk under each profile is swept once its Chrome is gone. Dev
worktrees and their uv cache entries are created and removed by scripts, so
nothing leaks when a tree goes away. The perf benchmark checks its own teardown,
so a residual it reports is a real leak and not a session it failed to close.

**Status:** planned; development later.
**Tracking issue:** [#238](https://github.com/nishantsny/browden/issues/238). It replaces #233, #234, #235 and #236, which close in
its favour.

## Decisions (owner, 2026-12-12)

1. **Every profile may be idle-retired, default and configured alike, provided
   cookies are never lost.** A window a human opened blocks retirement. A
   cookie snapshot taken before shutdown and restored on the next launch covers
   session cookies, which Chrome does not persist. A profile can opt out with
   `idle_retire: false`. See
   [233: Cookies across a retirement](design/233-session-reclaim.md#cookies-across-a-retirement)
   and [233: Risks / open questions](design/233-session-reclaim.md#risks--open-questions)
   item 1.
2. **The idle reaper's retirement triggers the storage sweep; the launch-time
   sweep is the backstop.** For a profile with `storage_sweep`, the sweep after
   `shutdown()` in `_retire_in_hold` is the main trigger. The sweep before every
   launch catches retirements whose sweep was refused or failed, and restarts.
   See [236: When it runs](design/236-profile-storage-sweep.md#when-it-runs).
3. **Scripts own the dev-env lifecycle.** Worktrees are made and removed by
   `scripts/builder/worktree-new.sh` and `worktree-remove.sh`, and the remove
   script runs the uv editable sweep. Claude Code reaches them through
   `CLAUDE.md` and the committed `WorktreeCreate` / `WorktreeRemove` hooks. The
   release-script and systemd-timer backstops for the uv sweep are dropped.
   See [235: The dev-env lifecycle is owned by scripts](design/235-dev-env-lifecycle-and-scripts.md#the-dev-env-lifecycle-is-owned-by-scripts)
   and [235: Where it runs](design/235-dev-env-lifecycle-and-scripts.md#where-it-runs).

## Workstreams

| Issue | Design | Test plan | Summary |
| --- | --- | --- | --- |
| #233 | [233-session-reclaim](design/233-session-reclaim.md) | [test plan](test-plans/233-session-reclaim.md) | Retire a Chrome session when its last tab closes, when it idles out, or to free a session slot at the cap; cookies survive. |
| #234 | [234-perf-benchmark-teardown](design/234-perf-benchmark-teardown.md) | [test plan](test-plans/234-perf-benchmark-teardown.md) | Make the benchmark's close phase checked and its residual honest, add a concurrent-load mode, re-run after #233. |
| #235 | [235-dev-env-lifecycle-and-scripts](design/235-dev-env-lifecycle-and-scripts.md) | [test plan](test-plans/235-dev-env-lifecycle-and-scripts.md) | Sweep dead uv editable builds; scripts own the worktree lifecycle; script the builder, maintainer and operator guides. |
| #236 | [236-profile-storage-sweep](design/236-profile-storage-sweep.md) | [test plan](test-plans/236-profile-storage-sweep.md) | Opt-in per-profile sweep of caches and chosen site storage, run before launch and after retirement, never touching cookies. |

## Merge order

One order across all four plans. Every "depends on" in the PR docs is
satisfied by an earlier row. Rows with no arrow between them may swap; this
order front-loads the small, independent PRs.

| # | PR | Title | Size | Depends on |
| --- | --- | --- | --- | --- |
| 1 | [#234 PR 1](prs/234-pr1-honest-teardown.md) | perf: make mem_profile's self-check and teardown residual honest | M | nothing |
| 2 | [#233 PR 1](prs/233-pr1-backend-groundwork.md) | backend groundwork: typed last-tab error, launch-window check, cookie export/restore, SIGKILL reporting | M | nothing |
| 3 | [#236 PR 1](prs/236-pr1-lock-aware-singletons.md) | lock-aware `_clear_stale_singletons` | S | nothing |
| 4 | [#235 PR 1](prs/235-pr1-uv-editable-sweep.md) | `scripts/builder/uv_editable_sweep.py` | M | nothing |
| 5 | [#233 PR 2](prs/233-pr2-retire-primitive.md) | the retire primitive, `close_tab` ends a session, store eviction, cancellation safety | L | #233 PR 1, #234 PR 1 |
| 6 | [#236 PR 2](prs/236-pr2-sweep-engine.md) | the sweep engine (no wiring) | M | #236 PR 1 |
| 7 | [#235 PR 2](prs/235-pr2-scripts-layout-inventory.md) | `scripts/{builder,maintainer,operator}/` layout and inventory test | S | #235 PR 1 |
| 8 | [#233 PR 3](prs/233-pr3-idle-sweep-retires.md) | the idle sweep retires every profile, cookie-preserving, and never relaunches | M | #233 PR 2 |
| 9 | [#236 PR 3](prs/236-pr3-config-launch-trigger.md) | config key, launch-time trigger, docs, e2e | M to L | #236 PR 2 (rebase onto #233 PR 1) |
| 10 | [#234 PR 2](prs/234-pr2-concurrent-load.md) | perf: add a concurrent-load benchmark | M | #234 PR 1 |
| 11 | [#235 PR 3a](prs/235-pr3a-worktree-lifecycle-scripts.md) | dev worktrees created and removed only by scripts (and Claude Code hooks) | M | #235 PR 1, #235 PR 2 |
| 12 | [#235 PR 3b](prs/235-pr3b-builder-guide-scripts.md) | builder scripts for dev setup, checks and e2e runs | M | #235 PR 2 |
| 13 | [#235 PR 4](prs/235-pr4-move-release-script.md) | move the release script to `scripts/maintainer/release.sh` | M | #235 PR 2 |
| 14 | [#233 PR 4](prs/233-pr4-session-cap-reclaim.md) | session-cap reclaim, tab-cap retry, doc flip | M | #233 PR 3 |
| 15 | [#236 PR 4](prs/236-pr4-post-session-trigger.md) | post-session trigger (after #233) | S | #233 PR 2, #233 PR 3, #236 PR 3 |
| 16 | [#234 PR 3](prs/234-pr3-rerun-after-reclaim.md) | perf: re-run mem_profile after session reclaim | S | #234 PR 1, #233 PR 4 (all of #233) |
| 17 | [#235 PR 5](prs/235-pr5-operator-maintainer-scripts.md) | operator scripts, and maintainer relock / dependency-bump scripts | L | #235 PR 4 |
| 18 | [#235 PR 6](prs/235-pr6-perf-mem-wrapper.md) | `scripts/builder/perf-mem.sh` | S | #235 PR 2, #234 PR 1 |
| 19 | [#235 PR 7](prs/235-pr7-remove-forwarding-stub.md) | remove the `maintainers/github-release/` forwarding stub | XS | #235 PR 4 shipped in a release, host links repointed |

Notes:
- #236 PR 4 may merge right after #233 PR 2; its reaper path then switches on
  when #233 PR 3 merges. The reaper unit test and e2e land with whichever of
  the two merges second
  ([236 PR 4](prs/236-pr4-post-session-trigger.md#depends-on--blocks)).
- #236's live check runs on the deployed service after #236 PR 3 and is
  recorded as a comment on that PR; it is not a PR
  ([236: Delivery](design/236-profile-storage-sweep.md#delivery)).
- #235 PR 7 waits on a release, not on a merge, so it is last regardless of
  the rest.

### Cross-plan edges

Solid arrows are hard dependencies; the dotted arrow is a rebase, not a
dependency. In-plan chains are drawn for context.

```mermaid
graph LR
  subgraph s233 ["#233 session reclaim"]
    A1["233 PR1"] --> A2["233 PR2"] --> A3["233 PR3"] --> A4["233 PR4"]
  end
  subgraph s234 ["#234 perf benchmark"]
    B1["234 PR1"] --> B2["234 PR2"]
    B1 --> B3["234 PR3"]
  end
  subgraph s235 ["#235 dev-env scripts"]
    C1["235 PR1"] --> C2["235 PR2"]
    C1 --> C3a["235 PR3a"]
    C2 --> C3a
    C2 --> C3b["235 PR3b"]
    C2 --> C4["235 PR4"] --> C5["235 PR5"]
    C4 --> C7["235 PR7"]
    C2 --> C6["235 PR6"]
  end
  subgraph s236 ["#236 storage sweep"]
    D1["236 PR1"] --> D2["236 PR2"] --> D3["236 PR3"] --> D4["236 PR4"]
  end
  B1 ==> A2
  A2 ==> D4
  A3 ==> D4
  A4 ==> B3
  B1 ==> C6
  A1 -.->|rebase| D3
```

## Merge-conflict hotspots

- **`test/unit/mcp/test_gated_page_guard.py:24`, the `LIFECYCLE` set.**
  #233 PR 1 adds `unused_launch_window`, `export_cookies` and
  `restore_cookies_on_launch`; #236 PR 3 adds `sweep_storage`. Each PR owns
  only its own names; whichever merges second rebases. Both also edit
  `browden/web_navigator/interface.py` and `backend.py`.
- **Top-level `README.md`.** Separate hunks, rebase-level conflicts only:
  - `:211`, the `close_tab` row (#233 PR 2);
  - `:507` (#235 PR 5), the line just above #236 PR 3's new section at
    `:509-560`;
  - `:804-807` (#235 PR 3b's guide rewrites);
  - the `test/e2e/README.md` table rows (#233 and #235 PR 3b).
- **`perf_benchmark/README.md:13-15`, the *Run* block.** #234 PR 1 rewrites
  it and owns the command spelling, the `mem_profile.py` docstring and the
  psutil guard's message. #235 PR 6 adds only the `perf-mem.sh` line above it.
  #234 PR 2 (load mode) and #234 PR 3 (results) edit the same file.
- **`CHANGELOG.md` `[Unreleased]`.** Every PR adds an entry, so every merge
  after the first touches the same list; resolve by keeping both lines.

## Open questions

Collected from the four designs. Each links to the section that raises it.

**#233, session reclaim**
- `max_tabs_per_session: 1` on a profile that cannot retire stays wedged once
  its tab is idle. Accept that, or navigate the idle last tab to `about:blank`
  and hand it out?
  ([Risks, item 4](design/233-session-reclaim.md#risks--open-questions))
- Raised by #236 for #233: should retirement close the browser through CDP
  (`Browser.close`) before SIGTERM, so the cookie store is flushed on purpose
  rather than by luck?
  ([236 Risks, "Cookie flush on retirement"](design/236-profile-storage-sweep.md#risks--open-questions))

**#234, perf benchmark**
- Count root Chrome processes or chromedriver children? Open until observed
  on Linux.
  ([Risks](design/234-perf-benchmark-teardown.md#risks--open-questions))
- Is there a known reason for the old `--no-sync` (for example, running from
  the release worktree)? If so, the README leads with `--no-sync --with psutil`.
  ([Risks](design/234-perf-benchmark-teardown.md#risks--open-questions))

**#235, dev-env lifecycle and scripts**
(all in [Risks / open questions](design/235-dev-env-lifecycle-and-scripts.md#risks--open-questions))
- Is the bucket `.lock` uv's build lock, and does uv `flock` it? Verify during
  implementation.
- Does `uv cache clean browden` reach editable buckets? Matters only if
  option C is chosen.
- No scheduled backstop: if scripted removals turn out to be rare, re-add
  option H.
- Does `WorktreeCreate` fire for the in-session `EnterWorktree` tool? Tested in
  the acceptance spec.
- Commit the hooks with a bash-missing fallback (recommended), or put them in
  per-host `.claude/settings.local.json`?
- Host links into `maintainers/github-release/`: who repoints them, and is one
  release with the forwarding stub long enough?
- Operator scripts in Python alongside bash builder/maintainer scripts
  (recommended: yes, don't rewrite the release script).
- Enforce `check.sh --pr`'s CHANGELOG check in CI? A maintainer policy choice.
- `setup/` stays put (recommended), leaving two homes for operator code.
- Guide drift: the cross-reference test only knows the patterns it checks.
- `AGENTS.md`, and whether `CLAUDE.md` should import the whole guide (~150
  lines per session).
- Decided: the sweep is dry-run by default.

**#236, profile storage sweep**
(all in [Risks / open questions](design/236-profile-storage-sweep.md#risks--open-questions))
- Keep `Service Worker/CacheStorage` under `chrome_caches`, or give it its own
  `service_worker_caches` switch (recommended)?
- Add a short post-exit wait, or an open-files check, for out-of-process Chrome
  children? Recommended: measure in the e2e first.
- Does any deployment need Windows support? The sweep refuses on Windows today.
- Fix `_clear_stale_singletons`'s `exists()` bug here or in its own issue
  (planned here as #236 PR 1; never as a bare `lexists` swap).
- Is a multi-GB first sweep inside the launch's lock hold acceptable, or is
  option E needed? Decided by the logged duration.

## Layout

- **`design/`**: one design doc per issue: context, problem, options, the
  recommended design, implementation steps, risks and delivery.
- **`prs/`**: one doc per planned PR, named `<issue>-pr<N>-<slug>.md`: what it
  changes, its tests, what it depends on and blocks, and its size. The merge
  order above is the cross-plan view of these.
- **`test-plans/`**: one acceptance spec per issue: every unit, e2e, live and
  docs check, each tagged with the PR that lands it.
- **`scripts/builder/probes/`** (repo root): the scripts behind the measured
  facts the designs rest on (cookie survival across shutdown and relaunch,
  `driver.quit()` vs SIGTERM), with how to re-run them and the results on
  record. Re-run them rather than re-deriving the facts.
