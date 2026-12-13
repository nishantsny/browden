# Per-profile storage sweep

**Status:** planned · **Issue:** #236 · **Depends on (for the second trigger):**
#233 (session retirement, `_retire_in_hold`, store eviction and the guard
against relaunching a retired session are provided by #233, see
[233-session-reclaim.md](../design/233-session-reclaim.md)). Merge order: the
launch-time sweep (steps 1-8, PRs 1-3) in any order relative to #233; step 9
(PR 4) only after #233 PR 2
([233-pr2-retire-primitive.md](../prs/233-pr2-retire-primitive.md)), which adds
`_retire_in_hold`.

Part of the resource-reclaim master plan: [../README.md](../README.md).
Related plans: [233-session-reclaim](../design/233-session-reclaim.md),
[234-perf-benchmark-teardown](../design/234-perf-benchmark-teardown.md),
[235-dev-env-lifecycle-and-scripts](../design/235-dev-env-lifecycle-and-scripts.md).

## Context

A browden profile *is* a Chrome `--user-data-dir`
(`browden/web_navigator/selenium_chrome/backend.py:384`). The server resolves
the caller's `profile_dir` (or the default) to one canonical path
(`browden/mcp/server.py:164-196`, through `browden/common/profile.py:17-26`),
builds a `SeleniumChromeBackend` bound to it (`server.py:210-222`), and the
store keeps one `BrowserSessionManager` per canonical path
(`browden/mcp/session_management/browser_session_store.py:95-110`). browden
never passes `--profile-directory` (`backend.py:370-430`), so Chrome always
keeps that identity's data in `<profile dir>/Default/`.

Everything Chrome stores accumulates under that directory: cookies and logins,
which are the reason a profile exists, but also disk caches and per-site
storage that nothing ever trims. The issue measured 5.7 GB in the browden cache,
4.5 GB of it written in 14 days. The trigger was the `shorts` profile: every
TikTok upload leaves a full copy of the `.mp4` (75 to 110 MB) in
`Default/IndexedDB/https_www.tiktok.com_0.indexeddb.blob/`. Eight byte-identical
copies were found.

Three facts about the surrounding code decide the shape of any fix.

- **Only the backend knows when a launch happens.** Chrome starts lazily inside
  `SeleniumChromeBackend._drv()` (`backend.py:760-784`): any driving call whose
  liveness probe fails (`_session_alive`, `backend.py:728-748`) tears the old
  browser down and calls `_launch_chrome` (`backend.py:767`). The session layer
  never sees this. It also sees only some of the relaunches it causes
  (`set_software_webgl`, `backend.py:645-668`; `restart_if_updated`,
  `backend.py:670-689`), because a crash or a human closing the window is
  healed in `_drv()` too.
- **`web_navigator` does not depend on the config layer.** The backend takes
  live settings as getters handed in by the server, for example
  `page_load_timeout` (`backend.py:570-586`, wired at `server.py:220-222`). The
  same seam has to carry a sweep setting.
- **A session never ends today.** `close_tab` refuses the last tab
  (`backend.py:1017-1018`), and the reaper swallows that refusal and forgets the
  handle (`browser_session_manager.py:654-662`). A profile's Chrome therefore
  stops only on a relaunch or at process exit (`browser_session_store.py:112-128`
  → `BrowserSessionManager.close`, `browser_session_manager.py:118-136`). That
  is issue #233.

## Problem

The client can't clean up, and browden doesn't.

1. **Deleting under a running Chrome is unsafe.** Chrome holds the IndexedDB
   LevelDB and the blob files open, and keeps an in-memory picture of its caches.
   A file pulled out from under it can corrupt a site's database or produce
   read errors mid-session. The shorts repo's own post-upload sweep (short-form-
   video PR #140) refuses for that reason and always logs "skipped: Chrome holds
   the profile", because browden keeps that Chrome running after the post.
2. **Only browden knows when its Chrome is stopped.** The process handle
   (`self._chrome_proc`, `backend.py:588`) and the driver (`self._driver`,
   `backend.py:587`) are private to the backend. From outside, the only signal is
   the profile's `SingletonLock`.
3. **Chrome's own lock is not a reliable "stopped" signal as browden reads it
   today.** `_clear_stale_singletons` (`backend.py:539-553`) tests
   `path.exists()` (`backend.py:549`), which follows symlinks. On Linux and macOS
   `SingletonLock` is a symlink to `<hostname>-<pid>`, a target that never exists
   as a file, so `exists()` is False for a live lock and a stale one alike. The
   unit tests write regular files (`test/unit/web_navigator/selenium_chrome/test_backend.py:147-161`,
   `:286-298`), so they don't notice. Any liveness check this feature adds must
   use `os.readlink`/`lstat`, never `exists()`.
4. **Without #233 there are few moments when the Chrome is stopped.** Launch
   (first use after a service start, a heal, a WebGL or Chrome-version relaunch)
   is the only reliable one. A long-lived service with a long-lived session never
   gets another.

Failure modes the design must rule out:

- **Touching logins.** `Cookies`, `Login Data`, `Local Storage`, `Session
  Storage`, `Preferences` and IndexedDB `*.leveldb` must survive every sweep,
  whatever the config says.
- **Escaping the profile.** A symlink inside a sweepable directory, or a symlink
  standing in for one of its parents, must not lead the removal elsewhere.
- **Sweeping a live Chrome.** That includes a Chrome browden didn't start, and a
  Chrome browden is starting at the same moment for a new session on the same
  profile (possible once #233 drops ended sessions from the store).
- **Blocking a launch.** A sweep that raises must not fail the request that
  caused the launch.

## Options considered

**A. Sweep inside the backend, immediately before every launch (recommended).**
`_launch_chrome` is the one place every launch goes through
(`backend.py:499-517`), heal relaunches included, and it already does
profile housekeeping there (`_clear_stale_singletons`, `backend.py:507`). It
runs off the event loop, inside the session's driver-lock hold, because `_drv()`
is only reached from `_run_driver` (`browser_session_manager.py:179-182`). Cost:
the sweep's duration is added to that launch, and other requests on the same
profile wait behind it (they would be waiting for the launch anyway).

**B. Sweep in the session layer before the first driver call.** The manager
doesn't see heal relaunches (see Context), so it would miss most launches after
the first. It would also need its own "is Chrome stopped" knowledge, which lives
in the backend. Rejected.

**C. `ExecStartPre=` in `browden.service`.** Runs only at service restart, sits
outside both repos, and the issue rejects it. Rejected.

**D. Clear through Chrome while it runs** (`Storage.clearDataForOrigin`,
`Network.clearBrowserCache`). Clearing a site's IndexedDB that way removes the
`.leveldb` too, which is site state, and does it mid-session. The issue rejects
it for now. A CDP cache clear would cover `chrome_caches` only and not the blobs
that cause the problem. Rejected for this issue.

**E. Rename aside, launch, delete in the background.** Move each target to a
sibling trash name (`<dir>.browden-sweep-<ts>`, same filesystem, atomic) while
Chrome is stopped, launch, and delete the trash on a worker thread. This takes
the delete off the launch path; the cost is a second code path and trash that
outlives a crash. Not needed yet: the expected sweep is a few hundred MB of large
files, which deletes quickly. Kept as the follow-up if the logged duration shows
launches getting slow.

**F. Only after a session ends (#233), never at launch.** Without #233 this
never runs. Even with #233, a crash or service restart between a session's end
and its sweep would leave the space for good. Launch-time sweeping is the
backstop. Rejected as the only trigger. It is the second trigger in the
recommended design.

## Recommended design

### What is swept: a fixed list in code

A new module `browden/web_navigator/selenium_chrome/profile_storage.py` holds
Chrome's on-disk layout. It is the only code that removes anything. The removable
set is a constant, relative to the profile dir. Config can only choose from it:

| Config switch | Relative path(s) | What it is |
| --- | --- | --- |
| `chrome_caches: true` | `Default/Cache/Cache_Data` | HTTP disk cache |
| | `Default/Code Cache` | V8 compiled-script cache (`js/`, `wasm/`) |
| | `Default/GPUCache` | GPU shader/program cache |
| | `Default/Service Worker/CacheStorage` | Cache API storage of service workers |
| `indexeddb_blobs: [<host>, ...]` | `Default/IndexedDB/https_<host>_0.indexeddb.blob` | Blob files for that origin's IndexedDB (`_0` = default port) |

Only `Default/` is used, because browden never selects another profile
directory (`backend.py:370-430`). `Service Worker/Database` and `Service
Worker/ScriptCache` are never touched: they hold the registrations, and
`CacheStorage` alone is the bulky part. Root-level GPU caches
(`GrShaderCache`, `ShaderCache`, `GraphiteDawnCache`) are left out for now
because the issue doesn't name them. Adding one later is a one-line change to
the constant.

Never removed. This is enforced by construction (none of these is on the list)
and checked again before each removal (belt and braces). The protected set
(`PROTECTED_NAMES`), relative to `Default/`:

- `Cookies` and `Cookies-journal`: the cookie store in older Chrome.
- `Network/`, as a whole directory. Current Chrome keeps `Network/Cookies`,
  `Network/Cookies-journal`, `Network Persistent State` and `TransportSecurity`
  there, so the cookie store has moved.
- `Login Data` and `Login Data-journal`.
- `Local Storage/` and `Session Storage/`.
- `Sessions/`, plus the legacy `Current Session`, `Last Session`,
  `Current Tabs` and `Last Tabs`. Session restore reads these, and so does the
  restoring of session cookies that comes with it. #233 may turn on
  `restore_on_startup` to keep session-cookie logins across a retirement.
- `Preferences` and `Secure Preferences`.
- anything ending in `.indexeddb.leveldb`.
- anything outside the profile dir.

Three guards enforce it:

1. **The constant.** No sweep target may equal a protected path, sit inside
   one, or contain one. A unit test asserts this over the constant itself, so
   adding a target such as `Default/Network/...` later fails CI.
2. **The path.** No component of a target's relative path may be a protected
   name, so a target can't be reached through `Network/` or `Sessions/`.
3. **The contents.** The byte-count walk that runs before every `rmtree` also
   checks every entry name inside the target. If it finds a protected name (for
   example a `Cookies` file inside `Cache/Cache_Data`, which means something
   unexpected is there), the whole target is refused and logged, and nothing
   in it is removed.

Each target is removed as a whole directory with `shutil.rmtree`. A missing
directory is a no-op worth 0 bytes. Chrome recreates every one of these on
demand.

### How a path is proven to be inside the profile

For each candidate `profile_root / rel`:

1. `profile_root` is the canonical path the backend was built with (the server
   resolves it, `server.py:196`), so it contains no symlink components.
2. Walk the components of `rel` from `profile_root` down with `os.lstat`. If
   any component, the target included, is a symlink or not a directory, refuse
   that target and log it. This catches `Default` or `IndexedDB` replaced by a
   symlink.
3. Remove with `shutil.rmtree`, and require `shutil.rmtree.avoids_symlink_attacks`
   (True on Linux and macOS, where the fd-based implementation never follows a
   symlink inside the tree; it unlinks the link itself). Where it is False
   (Windows), the sweep refuses for the whole platform and logs why. Windows also
   has no `SingletonLock` (see below), so it can't be supported there anyway.
4. Bytes are counted before removal by walking with `os.walk(followlinks=False)`
   and summing `lstat().st_blocks * 512`, which is disk actually freed. A symlink's
   target is never counted or touched.

### When the profile's Chrome counts as stopped

A sweep runs only if **all** of these hold, checked in this order inside the
sweep function:

1. **browden's own state:** the backend has no live Chrome. At the launch
   trigger this is true by construction. `_drv()` reaches `_launch_chrome` only
   after `_session_alive` has failed and `_teardown` has run, which waits for the
   process to exit (`_terminate`, `backend.py:485-496`) and clears
   `_chrome_proc` (`backend.py:714-715`). The public entry point still asserts
   `self._driver is None and self._chrome_proc is None` and refuses otherwise.
2. **Chrome's own lock:** `os.readlink(profile_root / "SingletonLock")`.
   - `FileNotFoundError`: no Chrome holds the profile.
   - Not a symlink (`OSError`/`EINVAL`), or a target that doesn't parse as
     `<hostname>-<pid>`: **treat as live** and refuse.
   - Hostname ≠ `socket.gethostname()`: **treat as live** and refuse. The
     profile could be on a shared filesystem with a Chrome on another host.
   - Same host: `os.kill(pid, 0)`. `ProcessLookupError` means stale (a crash
     left it), so sweeping is fine. Chrome itself takes over such a lock.
     Success or `PermissionError` means **live**, so refuse. A recycled PID
     belonging to an unrelated process also refuses, which errs in the safe
     direction.
3. **No other browden launch or sweep of the same profile in flight:** a
   process-wide per-profile `threading.Lock` (a module-level dict in
   `profile_storage.py`, keyed by the canonical path). Both the sweep and the
   launch hold it. The launch holds it from before the sweep until
   `_wait_for_devtools` returns (`backend.py:513`), by which point Chrome has
   created its `SingletonLock`. Keeping an ended session's sweep and a new
   session's launch on the same profile apart is #233's job, not this lock's:
   #233 runs the sweep inside `_retire_in_hold` and evicts the manager only
   after that hold, and a retired manager refuses to drive
   (`SessionEndedError`), so no second backend for the profile exists while the
   sweep runs. This lock is the backstop for what the driver lock can't see: a
   hold whose `to_thread` keeps running after its awaiting coroutine was
   cancelled (`_run_driver` releases the asyncio lock on cancel), and
   `close()` at exit, which skips the driver lock.

The check runs **before** `_clear_stale_singletons`. That function removes
`Singleton*` files (today only effectively `SingletonSocket`, see Problem 3), and
anything that clears lock evidence must come after the liveness verdict. A test
pins the order.

There is still a check-then-act window against a Chrome browden didn't start
(a human launching Chrome on this profile mid-sweep). Re-reading the lock before
each target narrows it. Closing it entirely would need Chrome's own lock, which
can't be taken from outside. Note that today's launch path has the same exposure.

### When it runs

1. **Before every launch.** `_launch_chrome(profile_dir, software_webgl,
   storage_sweep)` runs, under the per-profile lock: sweep (if configured) →
   `_clear_stale_singletons` → `Popen` → `_wait_for_devtools`. That covers the
   first tab after a service start, heal relaunches, `set_software_webgl` and
   `restart_if_updated`.
2. **After a session ends (#233).** #233's retirement primitive,
   `BrowserSessionManager._retire_in_hold`
   ([233-session-reclaim.md](../design/233-session-reclaim.md)),
   already runs `shutdown()` off the loop inside the ending session's
   driver-lock hold, before the store evicts it. This plan adds one line there:
   a call to the public backend method `sweep_storage()` *after* `shutdown()`
   returns. Only that call and the method are planned here.
   The method runs the same three checks, so calling it on a running backend is
   a refused no-op. #233 should not have to know the details.

   The user decided #233's open question 1: **every profile may be
   idle-retired by the reaper**, configured and default alike, on the one
   condition that cookies are never lost. So `_retire_in_hold` runs on two
   paths: a `close_tab` of the last tab (#233 PR 2), and the reaper retiring an
   idle session (#233 PR 3). The sweep follows both. For a profile with
   `storage_sweep`, **idle retirement is the main trigger**, because it
   happens on its own about every `IDLE_TTL_SECONDS` of inactivity. The
   launch-time sweep is the **backstop** for retirements whose sweep was
   refused or failed, and for restarts. Without #233 the feature still works at
   launch, as the issue accepts.

   Cookie safety on this path:
   - The sweep runs only after `shutdown()` has returned and the profile's
     `SingletonLock` is gone or stale. By then Chrome has had its chance to
     flush the cookie store.
   - The sweep never touches the cookie store, `Network/` or the
     session-restore files (see the protected set above).
   - So a persistent cookie written before the retirement is on disk and
     untouched when the next launch reads it.
   - Whether `shutdown()`'s SIGTERM-then-kill flushes the most recent cookie
     writes is a property of #233's retirement, not of the sweep. See Risks.

Not at process exit. `BrowserSessionStore._shutdown`
(`browser_session_store.py:112-128`) runs at `atexit` under a SIGTERM deadline.
The next start's launch-time sweep reclaims the same space with no time
pressure.

### Config surface

```yaml
profiles:
  /path/to/shorts-profile:              # any absolute profile dir
    description: TikTok/YouTube posting.
    storage_sweep:
      chrome_caches: true                 # optional bool, default false
      indexeddb_blobs: [www.tiktok.com]   # optional list of plain hostnames
```

- **Allowed only under `profiles.<dir>`.** `_check_profiles`
  (`browden/configs/loader/schema.py:459-474`) gets a `storage_sweep` branch
  next to `description`/`allow_all`. At the top level, `_check_section` refuses
  it by name with "only allowed inside a profiles entry", the way it refuses
  `allow_all` (`schema.py:501-508`), rather than with the generic
  unknown-section message.
- **Strict schema:** a mapping; unknown keys are refused, with the message naming
  the field. `chrome_caches` must be a bool. `indexeddb_blobs` must be a
  non-empty list of hostnames. A `storage_sweep` that asks for nothing
  (`{}`, or `chrome_caches: false` with no blobs) is refused as a likely
  misunderstanding, the same reasoning as `hidden_input` without `field_ids`
  (`schema.py:163-173`).
- **Hostnames are validated, not canonicalized.** Each must match lowercase
  ASCII DNS labels (`[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`, dot-separated, ≤ 253
  chars; punycode `xn--` is fine). No scheme, port, path, wildcard, upper case,
  or trailing dot. Do **not** reuse `canonical_host`
  (`browden/mcp/validator/tranco.py:37`): it strips a leading `www.`, which
  would turn `www.tiktok.com` into a directory Chrome never wrote. The
  validator lives in `browden/common/` (both the schema and `profile_storage`
  import `common`, never each other), so the backend re-checks the same rule
  before building a path. A rejected hostname can't contain `/` or `..`, so the
  joined path can't leave `Default/IndexedDB/`.
- **Carried to the backend as a getter.** `BrowdenRuntimeConfiguration`
  (`browden/mcp/validator/runtime_configuration.py:121-131`) builds a
  `_storage_sweeps` dict keyed by `canonical_profile_dir`, like
  `_descriptions`, and exposes `storage_sweep_for(profile_dir) ->
  StorageSweep | None`. `StorageSweep` is a frozen dataclass in
  `browden/common/storage_sweep.py` (`chrome_caches: bool`, `indexeddb_blob_hosts:
  tuple[str, ...]`). `_backend_for` (`server.py:210-222`) passes
  `storage_sweep=lambda: _refresher.runtime_configuration.storage_sweep_for(path)`,
  read once per launch, so a hot reload applies at the next launch. The
  access-rule set ignores the key: `BrowdenAccessRuleSet` reads only named
  sections (`browden/mcp/validator/access_rule_set.py:234-245`).
- **No key, no sweep.** A profile without `storage_sweep`, including the
  default profile and every runtime-only profile, is never touched.
- `list_profiles` does not report it. It is operator housekeeping and doesn't
  affect what an agent may do.

### Behaviour and logging

- **Non-fatal.** The launch-path call is wrapped in `try/except Exception`. Any
  failure is logged at warning and the launch proceeds. Within a sweep, each
  target is independent. `rmtree`'s error hook (`onerror`, because
  `requires-python = ">=3.11"`; `onexc` exists only from 3.12) logs each
  failing path and the sweep moves on.
- **Idempotent.** A second sweep finds nothing and reports 0 bytes.
- **One info line per sweep that ran**, in the issue's format:
  `storage sweep <profile>: freed 412.3 MB in 0.8s (indexeddb_blobs www.tiktok.com 398.1 MB, chrome_caches 14.2 MB)`.
  The duration is added so option E can be judged on data. A refused sweep logs
  one line with the reason (`skipped: SingletonLock held by <host>-<pid>`), and
  so does an unsupported platform. The exact regexes are in the test plan's
  [Log line](../test-plans/236-profile-storage-sweep.md#log-line) section.

## Implementation steps

1. `browden/common/storage_sweep.py`: the `StorageSweep` dataclass and
   `is_plain_hostname(host) -> bool`.
2. `browden/configs/loader/schema.py`: `_check_storage_sweep(body, where)`; the
   `storage_sweep` branch in `_check_profiles`; the named top-level refusal in
   `_check_section`; the docstring's shape block (`schema.py:47-51`).
3. `browden/mcp/validator/runtime_configuration.py`: `_storage_sweeps` and
   `storage_sweep_for`, canonicalized like `access_rules_for`
   (`runtime_configuration.py:147-173`, including its fallback on an unusable
   path, which here means None).
4. `browden/web_navigator/selenium_chrome/profile_storage.py`: the layout
   constants, `profile_in_use(root) -> str | None` (a reason, or None),
   `profile_lock(root)` (the per-profile `threading.Lock`), and
   `sweep(root, spec) -> SweepReport`, which does the containment walk, byte
   count, `rmtree` and logging.
5. `backend.py`: a `storage_sweep` getter in `SeleniumChromeBackend.__init__`,
   defaulting to `lambda: None`; `_launch_chrome` gains the parameter, takes
   `profile_lock`, and sweeps before `_clear_stale_singletons`; a public
   `sweep_storage()` for #233. Also add `sweep_storage()` to
   `WebNavigatorBackend` (`browden/web_navigator/interface.py:91`) with a no-op
   default, so fakes and other backends need nothing, and classify it as
   LIFECYCLE in `test/unit/mcp/test_gated_page_guard.py` (an unclassified
   interface method fails that test; #233 PR 1 edits the same set for
   `unused_launch_window`, `export_cookies` and `restore_cookies_on_launch`).
6. `server.py:_backend_for`: wire the getter.
7. Separate small fix in the same PR or a follow-up: make
   `_clear_stale_singletons` use `os.path.lexists` **gated on
   `profile_in_use` being None**. Today it can't remove a stale `SingletonLock`,
   and a plain switch to `lexists` would delete a live foreign Chrome's lock. If
   kept out of this PR, file it as its own issue. (The delivery plan ships it
   first, as PR 1.)
8. Docs: README "Scoping rules to a profile" (`README.md:509-560`) gets a
   `storage_sweep` subsection with the hard limits and "runs only while Chrome is
   stopped: at launch, and after a session ends once #233 lands". Add a
   commented example to `configs/samples/profile_scoped_rules.yaml` (loaded by
   `test/unit/configs/test_sample_configs_load.py`), and a CHANGELOG
   `[Unreleased]` entry.
9. #233 hook (lands after #233): call `self._backend.sweep_storage()` after
   `shutdown()` in #233's `_retire_in_hold`. The end-session path itself is
   provided by #233, see [233-session-reclaim.md](../design/233-session-reclaim.md).

## Delivery

Four PRs, merged in this order. PRs 1 to 3 need nothing from the other open
plans. PR 4 waits for #233. Each PR adds its own CHANGELOG `[Unreleased]` entry,
as `DEVELOPMENT_GUIDE.md` requires.

| PR | Doc | Size | Depends on |
| --- | --- | --- | --- |
| 1 | [lock-aware `_clear_stale_singletons`](../prs/236-pr1-lock-aware-singletons.md) | S | nothing |
| 2 | [the sweep engine (no wiring)](../prs/236-pr2-sweep-engine.md) | M | PR 1 |
| 3 | [config key, launch-time trigger, docs, e2e](../prs/236-pr3-config-launch-trigger.md) | M to L | PR 2 |
| 4 | [post-session trigger (after #233)](../prs/236-pr4-post-session-trigger.md) | S | #233 PR 2, #233 PR 3, PR 3 |

After PR 3 deploys, the operator runs the issue's live check on the deployed
service and records it as a comment on PR 3; #236 stays open until it is. It is
not a PR, and it is the only step that touches a real profile (only `shorts`,
which has the key).

Test plan and acceptance spec (every test, live check, non-regression and docs
check, each tagged with its PR):
[../test-plans/236-profile-storage-sweep.md](../test-plans/236-profile-storage-sweep.md).

## Risks / open questions

- **Logins and cookies.** They are protected structurally, by four guards:
  - the removable set is a code constant with no login-bearing entry;
  - the protected set covers both cookie-store locations (`Cookies` and
    `Network/Cookies`, each with its `-journal`) and the session-restore files
    (`Sessions/`, `Current/Last Session`, `Current/Last Tabs`);
  - the constant, the path and the contents are checked against it before each
    removal;
  - the containment walk refuses symlinked parents.

  The byte-for-byte test and the idle-retirement cookie e2e are the regression
  guards. The residual risk lies in how Chrome behaves, not in what the sweep
  removes; see the next item and "Cookie flush on retirement".
- **Cookie flush on retirement.** Chrome writes its cookie store in batches.
  `_terminate` (`backend.py:485-496`) sends SIGTERM and escalates to SIGKILL
  after 10 s. A killed Chrome can lose cookie writes from its last few
  seconds. This is not caused by the sweep: the sweep runs only after the
  process is gone and never touches the store. But now that the reaper retires
  every profile, the user's condition that cookies are never lost depends on
  #233's shutdown letting Chrome exit cleanly. **Open question (for #233):**
  should retirement close the browser through CDP (`Browser.close`) before
  SIGTERM, so the store is flushed on purpose rather than by luck? The e2e
  (`test_persistent_cookie_survives_idle_retirement_sweep_and_relaunch`)
  checks a cookie written well before retirement. A cookie written in the
  last instant is #233's to test.
- **IndexedDB rows pointing at deleted blobs.** The `.leveldb` keeps entries
  whose blob files are gone. Reading such a value should fail for that value
  only, but Chrome may treat it as corruption and wipe that origin's IndexedDB
  database. That would lose site state for that one origin (for example TikTok
  drafts kept locally), never cookies. The live check (signed in, posts
  successfully) is the evidence the issue asks for. Operators opt in per
  origin, knowing this.
- **`Service Worker/CacheStorage` is site data, not a pure cache.** Chrome counts
  it under "cookies and site data", and an offline-capable site may keep state
  there. The issue groups it with the caches. **Open question:** keep it under
  `chrome_caches`, or give it its own switch (`service_worker_caches`) so
  `chrome_caches: true` is risk-free? Recommendation: its own switch; this is
  cheap now and a breaking change later.
- **Out-of-process Chrome children.** `_terminate` waits for the browser
  process only (`backend.py:485-496`). If a utility process (for example a
  storage service) outlived it for a moment and still wrote to the profile, the
  `SingletonLock` check would not see it, because the lock names the browser
  PID. **Open question:** is a short post-exit wait, or a check that no process
  has files open under the profile, worth adding? Recommendation: measure in the
  e2e first; with kill escalation after 10 s, orphaned children exit when their
  IPC pipe closes.
- **Foreign Chrome race.** There is still a window between the lock check and
  `rmtree` against a Chrome browden didn't start. Re-checking before each target
  narrows it but can't close it. A second browden server on the same profile is
  out of scope, as it is for the existing launch path.
- **Launch latency and lock hold.** A multi-GB first sweep runs inside the
  driver-lock hold of the request that triggered the launch. Other requests on
  that profile may get `browser session busy`
  (`browser_session_manager.py:149-177`). The logged duration tells us whether
  option E is needed.
- **Chrome layout drift.** If Chrome moves first-party IndexedDB (for example
  into `WebStorage/<bucket>/IndexedDB/` with storage buckets), the sweep silently
  finds nothing. The log line reporting 0 bytes is the signal. Nothing is
  removed in the wrong place, because paths are exact.
- **Platforms.** POSIX only. Windows has no `SingletonLock` symlink (Chrome uses
  an exclusively held `lockfile`), and `rmtree` there doesn't avoid symlink
  attacks. The sweep refuses on Windows with a log line. **Open question:** does
  any deployment need Windows support?
- **#233 timing.** Until #233 lands, sweeps happen only at launches, so a
  profile that stays up for weeks keeps growing between restarts. This is
  acceptable per the issue. The `sweep_storage()` hook is designed so #233 needs
  only one call. **Resolved (the user's decision on #233 open question 1):**
  every profile may be idle-retired, configured and default alike, provided
  cookies are never lost. So once #233 PR 3 lands, the reaper's retirement is
  the main sweep trigger for a configured profile, and the launch sweep is the
  backstop.
- **`_clear_stale_singletons` uses `exists()` (Problem 3).** This is a
  pre-existing bug that the new liveness check exposes. Fix it here (step 7) or
  in its own issue; it must not be fixed by a bare `lexists` swap.
