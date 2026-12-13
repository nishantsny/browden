# Scripting the guides, and sweeping dead uv editable builds

**Status:** planned · **Issue:** #235 · **Applies to:** developer hosts that
check browden out more than once (worktrees, sibling clones, scratch trees),
and every guide in the repo that tells a person to type a command sequence.
Nothing here changes the shipped package's behaviour or CI's checks.

**Master plan:** [../README.md](../README.md) ·
**Test plan and acceptance spec:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**PRs:** see [Delivery](#delivery)

**Scope.** #235 asks only for the uv editable sweep (everything up to
[Scripting the guides](#scripting-the-guides)). The repo owner widened the plan
beyond #235: every scriptable manual step in the repo's guides becomes a script
under `scripts/{builder,maintainer,operator}/` at the repo root, and the sweep is
the first of them (`scripts/builder/uv_editable_sweep.py`). The two halves can
ship as separate PRs; the sweep does not depend on the rest. (This plan was
first written as `docs/design/uv-cache-editable-sweep.md` on the
`plan/235-uv-cache-editable-leak` branch; links to it from #235 point there.)

## Context

browden is installed into every dev venv as an **editable** project.
`uv.lock:117-119` pins it as `source = { editable = "." }`, so every
`uv sync` the docs prescribe (`CONTRIBUTING.md:19`, `DEVELOPMENT_GUIDE.md:9`,
`DEVELOPMENT_GUIDE.md:109`) builds an editable wheel through the setuptools
backend (`pyproject.toml:1-3`) and installs it from uv's shared cache.

The development guide asks for one git worktree per change
(`DEVELOPMENT_GUIDE.md:98-136`) and for each one to be deleted once its PR is
merged (`DEVELOPMENT_GUIDE.md:116-128`). Claude Code agents make their own under
`.claude/worktrees/`, and older work used sibling clones
(`browser-guard-<topic>`) and scratch trees under `/tmp`. All of them share one
uv cache (`uv cache dir` → `~/.cache/uv` on this host; uv 0.11.8).

**Why this matters, and how much.** The sharing is not the problem; it is the
point. One cache holds the heavy dependency tree once and hardlinks it into
every worktree's `.venv`, which is why a new worktree syncs in seconds. The
problem is narrower: the one cache entry keyed by a *source path* outlives the
worktree at that path, and nothing (uv included) can ever collect it. Measured
here, that costs **little**: each dead worktree leaves 18 files, ~24 KB of data,
~76 KB on disk (4 KB blocks). The 35 dead entries total ~2.6 MB and ~630 inodes,
against a 4.7 GB, ~100,000-file cache (0.06 % of bytes, 0.6 % of files). Growth
is linear and one-way: ~7.6 MB at 100 removed worktrees, ~76 MB and ~18,000
files at 1,000.

Beyond disk there is almost nothing:

- `uv sync` finds its bucket by hashing the current path, so it never reads the
  dead ones and is not slowed by them.
- uv's build lock is per bucket, so dead entries contend with nobody.
- A dead entry's shim names a missing path, but no venv loads it (a venv's own
  hardlinked shim names its own, live tree), and a recreated path just rebuilds.
- `uv cache prune` walks them and keeps them (a few hundred extra files on a
  100,000-file walk), and `uv cache clean` is unaffected.

So this is hygiene, not a fault. It is still worth fixing because the fix is
small, fail-closed and cannot break a live venv, because "every entry in the
cache belongs to something that exists" makes the cache auditable again, and
because the alternative is a count that only grows. It should be scheduled as
low priority on its own merits. The owner's decision that scripts own the
dev-env lifecycle (and that Claude Code is pointed at them through `CLAUDE.md`
and worktree hooks) fixes it mostly at the source: removal runs the sweep. That,
and the guide-scripting work below, is where most of the value of this plan
sits.

How uv stores an editable build (observed in the cache, not assumed):

```
sdists-v9/editable/<hash of the project path>/        one bucket per source path
    revision.rev                                      current revision id
    .lock                                             uv's per-source build lock
    <revision>/browden-X.Y.Z-0.editable-py3-none-any.whl     (~7 KB)
    <revision>/metadata.msgpack                       name, version, requires
    <revision>/browden-X.Y.Z-0.editable-py3-none-any  → symlink to archive-v0/<id>
archive-v0/<id>/                                      the unpacked wheel (~52 KB)
    __editable___browden_X_Y_Z_finder.py              MAPPING = {'browden': '<abs path>/browden'}
    __editable__.browden-X.Y.Z.pth
    browden-X.Y.Z.dist-info/
```

The venv's copy of the shim is a **hardlink** to the archive file (same inode,
`nlink 2`, checked on the main checkout's `.venv`), and the venv's
`INSTALLER` says `uv`.

## Problem

### Mechanism

The bucket is keyed by the project's **path**, and the shim embeds that path.
That is correct and is what keeps worktrees apart: two worktrees on two paths
get two buckets and two shims, each pointing at its own `browden/`.

The defect is the other end of the lifecycle. When a worktree is removed
(`git worktree remove`, `rm -rf`, Claude Code's own worktree cleanup, a reboot
wiping `/tmp`), nothing removes its bucket. And nothing in uv ever will:

- **`uv cache prune` keeps it.** Prune collects `archive-v0` entries that no
  pointer in the cache reaches, and stale revisions inside a bucket. A dead
  worktree's bucket is the current revision of its own bucket, and its symlink
  reaches its archive entry, so both are "reachable". uv never re-stats the
  source path to find out it is gone. Every other cache class (registry wheels,
  git checkouts, URL downloads) has a key that stays meaningful after a
  worktree dies; editable and local-path builds are the one class whose
  validity depends on filesystem state uv does not track.
- **`uv cache clean` is all-or-nothing.** With no argument it empties the
  whole 4.7 GB cache; with a package name it drops every entry for that
  package, live worktrees' included. Neither selects on liveness.

### Observed (2026-12-12)

Walking every symlink under `sdists-v9/editable/` to its archive entry and
reading the path out of the finder shim:

```
editable buckets:            40   (all browden; 40 archive entries, 1:1)
source path exists (live):    5   browser-guard, browser-guard-release,
                                  worktrees agent-a720082af6ec50cc3, plt-180, cut-fix
source path gone   (dead):   35   total on disk ≈ 2.6 MB
```

The dead set spans every way a tree has been made: sibling clones
(`browser-guard-toctou`, `-schemafix`, `-logging`, `-issue-22`, `-iframe`,
`-docurl`, `browden-gdocs`, `browden-upload-cap`, `bw-146..148`, …), removed
Claude Code worktrees (`up-199`, `pls-180`, `pf-219`, `rel-215`, `mcp-2`,
`sigterm-teardown`, `navigate-latency`, …) and six trees under
`/tmp/claude-1000/.../scratchpad/`. Issue #235 counted 22 dead five days
earlier; the count only grows. (The issue's "120 entries" is 40 entries × the
three artefacts in each.)

Every archive entry in the cache is referenced by exactly one symlink (420
links, 420 entries, no duplicate targets), so a dead bucket's archive entry is
reachable from nowhere else.

### What it costs, and what it does not

- **Bytes: negligible.** ~76 KB per dead path, ~2.6 MB in all. The cache's real
  weight is duplicated heavy wheels (two `torch`, two `llvmlite`, …), which is a
  separate matter and out of scope here.
- **Count: unbounded.** One bucket per path ever synced, forever. It is the
  kind of residue `DEVELOPMENT_GUIDE.md:116-120` already argues against for
  worktrees themselves.
- **No correctness impact today.** A dead bucket is never read: nothing builds
  from a path that does not exist. If a path is *reused* (a worktree recreated
  under an old name), uv finds the old bucket, sees `pyproject.toml` changed
  and rebuilds into it, so reuse is harmless too.

### A correction to the issue

The issue says the teardown hook should go in `scripts/dev-worktree.sh`. browden
has no such script; it has never existed in this repo's history. The file of
that name belongs to a different project on the same host. browden's teardown
paths are:

1. the manual recipe in `DEVELOPMENT_GUIDE.md:122-128`;
2. `remove_prep_worktree` in
   `maintainers/github-release/release_new_version.sh:391-405`, which removes
   the release-prep worktree (that worktree only runs `uv lock --offline`,
   `release_new_version.sh:719`, which reads static metadata and builds no
   editable; none of the 40 buckets points at a `browden-release-prep-*`
   path);
3. Claude Code removing `.claude/worktrees/*` itself (subagent
   `isolation: "worktree"`, `claude --worktree`, its periodic cleanup), which
   today runs no repo code;
4. `rm -rf` / reboot for `/tmp` trees.

(1) is a recipe the repo can replace with a script, and (3), the largest share
of the dead set, **can** be routed through repo code: Claude Code has
`WorktreeCreate` / `WorktreeRemove` hooks, settable in a committed
`.claude/settings.json` (see [The dev-env lifecycle is owned by
scripts](#the-dev-env-lifecycle-is-owned-by-scripts)). Only (4) and hand-made
trees stay outside any hook. So the fix is mostly at the source (teardown runs
the sweep), and the sweep's liveness predicate mops up whatever was removed
some other way.

## Options considered

| Option | Verdict |
|---|---|
| **A. Liveness sweep**: for each editable bucket, read the source path from its shim; if it is gone, remove the bucket and its archive entry. | **Chosen.** Selects exactly the dead side; no age heuristic. |
| **B. `uv cache prune` on a schedule** | Does not work: the dead entries are reachable (see Mechanism). Observed in #235: prune removed 188.6 MiB and all dead entries survived. |
| **C. `uv cache clean browden` on teardown or a schedule** | Removes the live worktrees' entries too. Harmless to their venvs (the hardlinks survive) and a re-sync rebuilds ~7 KB, so it is *safe*, but it re-does work for every live tree to collect the dead ones, and it is unverified whether `clean <pkg>` reaches `sdists-v9/editable/` buckets at all (they are keyed by path hash, not by name). Fallback if A is rejected. |
| **D. Per-worktree `UV_CACHE_DIR`** | Rejected. Turns the dependency tree held once (hardlinked into every venv) into N copies and makes every `uv sync` in a new tree a full download. Isolation already comes from each tree having its own `.venv`, not from the cache. The one thing it buys (deletion with the tree) is what A gives without the cost. |
| **E. Install non-editable (`uv sync --no-editable`)** | Rejected. A local-directory build is still cached under a path-keyed bucket (`sdists-v9/local/`), so it leaks the same way, with a bigger wheel, and every source edit would need a re-sync. |
| **F. Do nothing** | Defensible on bytes alone. Rejected because the count is unbounded and the fix is small and verifiable. |
| **G. Scripts own the dev-env lifecycle**: `worktree-new.sh` / `worktree-remove.sh` are the only documented way to make or remove a dev tree; `CLAUDE.md` tells Claude Code so; Claude Code's `WorktreeCreate` / `WorktreeRemove` hooks call the same scripts for the trees the harness makes. | **Chosen, together with A** (owner's decision). G stops the leak at the source for every tree made or removed through it; A is what `worktree-remove.sh` runs, and its predicate also collects trees removed any other way. |
| **H. A as a backstop on a schedule** (release-script call, host timer) | **Dropped** once G is in. With the hooks, every harness-removed tree goes through `worktree-remove.sh`, which happens many times a week, and each run sweeps *every* dead entry, not only its own. A separate schedule would only shorten the lag for hand-removed trees between two script runs (~76 KB each), and costs a call site in the release script plus a host timer to document. |

### Within A: what to delete

The issue proposes deleting the `archive-v0` entry. That removes the **leaf**
and leaves the **root**: the bucket, its `.whl`, its metadata and a symlink that
now dangles. It is not established how uv treats a dangling revision link
(plausibly a rebuild, possibly an error), and nothing would ever collect the
bucket.

So the sweep deletes the **bucket first, then the archive entry it pointed
to**. Ordered that way, a crash between the two leaves an archive entry that
nothing references, which is exactly what `uv cache prune` already collects; it
never leaves a reference to something missing. Because every archive entry has
one referrer (above), "the entry this dead bucket pointed to" is safe to delete
directly; the sweep still checks that no other link in the cache targets it and
skips the archive delete if one does.

Deleting the archive ourselves (rather than deleting only the bucket and then
running `uv cache prune`) keeps the sweep's effect exactly what it reports:
prune does much more (188 MiB in #235's run), takes the cache-wide lock and
waits for every other uv process. Prune remains a valid follow-up, just not one
the sweep needs.

## Recommended design

A small, standard-library-only builder tool,
`scripts/builder/uv_editable_sweep.py`, with one pure core and a thin CLI. It is
a *builder* script because dev worktrees are a feature-development artefact;
see [Scripting the guides](#scripting-the-guides) for the folder split.

### Selection (pure, unit-testable)

```
for bucket in <cache>/sdists-v9/editable/*/:
    rev  = read revision.rev                       missing/unreadable  → KEEP
    link = the *.editable-py3-none-any symlink in bucket/<rev>/         none → KEEP
    arch = readlink(link), must be under <cache>/archive-v0/            else → KEEP
    name = project name from the wheel/dist-info   != "browden" (unless --any-project) → KEEP
    paths = source paths from the shim:
              __editable___*_finder.py  MAPPING values   (setuptools "strict"/finder mode)
              or absolute-path lines in __editable__.*.pth (setuptools "lenient" mode)
            none parsed                                                  → KEEP (fail closed)
    any path exists                                                      → KEEP (live)
    all paths absent                                                     → DEAD (bucket, arch)
```

- **Fail closed everywhere.** Anything unexpected (a bucket layout this uv
  version does not use, an unparseable shim, a relative path, a symlink leaving
  the cache) means the entry is kept and reported as `skipped: <reason>`. The
  sweep is coupled to uv's on-disk layout (`sdists-v9`, `archive-v0`), which uv
  changes by bumping the directory version; a new version name simply yields
  zero buckets, never a wrong delete.
- **The shim is parsed, not imported.** A regex over the `MAPPING` literal (or
  `ast.literal_eval` of that one assignment), never executing cache content.
- **browden-only by default.** The predicate is generic and the cache on this
  host holds only browden editables, but a repo tool deleting other projects'
  entries is scope creep; `--any-project` widens it explicitly.

### Deletion (the only side-effecting step)

For each DEAD pair, in order:

1. Take a **non-blocking exclusive `flock` on `<bucket>/.lock`**, the lock uv
   itself holds while building into that bucket. If it is held, skip
   (`skipped: in use`).
2. **Re-check** that every source path is still absent. This closes the one
   real race: a worktree recreated *at a dead path* between scan and delete
   (worktree names do recur), whose `uv sync` would be about to reuse the
   bucket.
3. Remove the bucket directory, then the archive entry (if nothing else links
   to it).

`--dry-run` prints the plan and is the default; `--yes` deletes. A deleting run
prints one line per removal and a summary
`removed N entries, freed B bytes, kept L live, skipped S`. Exit 0 on success
including "nothing to do"; non-zero only on an unexpected I/O error.

### Why this cannot break a live tree

- **The predicate only selects the dead side.** A live tree's path exists, so
  its bucket is never chosen. There is no age or "probably unused" judgement.
- **A mistaken delete cannot break a venv.** The venv holds its own hardlink to
  the shim and dist-info; removing the cache's link drops `nlink` from 2 to 1
  and the venv keeps working. The worst case of a wrong delete is that the next
  `uv sync` in that tree rebuilds a 7 KB editable wheel.
- **A build in progress is protected twice:** its path exists (so it is live),
  and uv holds the bucket's `.lock` while building.

### Where it runs

**Only from `scripts/builder/worktree-remove.sh`, and on demand.** Every run of
`worktree-remove.sh` (by a person, by Claude Code following `CLAUDE.md`, or by
the `WorktreeRemove` hook) ends with `uv_editable_sweep.py --yes`, which
collects **every** dead browden entry, not only the tree just removed. So a tree
removed some other way (a `/tmp` scratch tree, an `rm -rf`, a tree made before
the hooks existed) is collected at the next scripted removal. The sweep can also
be run by hand, which is how the 35 entries already dead on this host get
collected once.

Dropped from the earlier version of this plan (option H): the call from the
release script and the optional host timer. They only shortened the lag for
hand-removed trees between two scripted removals, and scripted removals are now
the common case.

Until PR 3a lands the scripts, PR 1 gives the guide the one interim line
`uv run --no-sync python scripts/builder/uv_editable_sweep.py --yes` after
`git worktree prune`; PR 3a replaces the whole recipe.

### The dev-env lifecycle is owned by scripts

*Owner's decision:* a dev environment (worktree, `.venv`, `uv sync` with the
editable install) is created and removed **only** through two scripts, and
Claude Code is made to use them too.

**`scripts/builder/worktree-new.sh <name> [--branch <branch>] [--base <ref>]`**

- Takes a **name**, not a path. The tree goes to
  `<main checkout>/.claude/worktrees/<name>`, the main checkout found with
  `git rev-parse --path-format=absolute --git-common-dir` so running it from
  inside another worktree still lands in the same place. That is exactly where
  Claude Code puts its own trees by default ("created under
  `.claude/worktrees/<name>/` at your repository root, on a new branch named
  `worktree-<name>`", https://code.claude.com/docs/en/worktrees), so the
  script's layout and the harness's agree.
- Branch defaults to `worktree-<name>` (Claude Code's convention); `--branch`
  names it, e.g. `fix/page-load`. Base defaults to a freshly fetched
  `origin/main` (Claude Code's default `worktree.baseRef: "fresh"` also
  branches from the remote default branch).
- Refuses an existing directory, and an existing branch with commits not on
  `origin/main` (Claude Code's own default silently overwrites a reused
  `worktree-<name>` branch; the script fails closed instead).
- Runs `git fetch origin main`, `git worktree add -b <branch> <path> <base>`,
  then `uv sync --extra dev` in the new tree. Prints the tree's absolute path as
  the **last line of stdout**, everything else on stderr (the hook contract
  below needs this; it costs a human nothing).
- A failed `uv sync` (offline, say) leaves the tree in place, warns, and still
  exits 0: a tree without a venv is recoverable with `dev-setup.sh`; a failed
  creation inside a Claude Code subagent spawn is not.

**`scripts/builder/worktree-remove.sh <name|path> [--yes]`**

- Accepts the name or the absolute path (the hook passes a path). Refuses
  anything that is not a worktree of this repository, and refuses the main
  checkout.
- Refuses a dirty tree, a branch with commits on no remote, and (when `gh` is
  present and authenticated) a branch with an open PR. These are the
  guide's existing "do not delete" rules (`DEVELOPMENT_GUIDE.md:130-136`), now
  enforced.
- Runs `git worktree remove <path>`, `git branch -d <branch>` (if `-d` refuses
  because the PR was squash-merged, falls back to `-D` only when
  `gh pr list --state merged --head <branch>` finds that merged PR),
  `git worktree prune`, then **`uv_editable_sweep.py --yes`**, which removes this
  tree's uv editable entry and any other dead one, then `git worktree list`.
- Dry-run by default for a human (prints the plan); `--yes` acts. Hook mode
  always passes `--yes`.

**`DEVELOPMENT_GUIDE.md` "Worktree lifecycle"** is rewritten to these two
commands with no hand recipe left as an alternative. It keeps one sentence per
script saying what it runs, and the reasons (dirty trees, open PRs) as prose.
`.claude/worktrees/` is added to the committed `.gitignore` (today it is ignored
only through this host's `.git/info/exclude`, which no other contributor has).

**`CLAUDE.md` at the repo root (new).** Claude Code auto-loads `CLAUDE.md`, not
`DEVELOPMENT_GUIDE.md`. A short file:

```
# browden — instructions for Claude Code
@DEVELOPMENT_GUIDE.md

- Create a dev worktree only with `scripts/builder/worktree-new.sh <name>`;
  remove it only with `scripts/builder/worktree-remove.sh <name> --yes`.
- Never run `git worktree add`, `git worktree remove` or `rm -rf` on a tree by
  hand, and never make a dev tree outside `.claude/worktrees/` (no `/tmp`
  scratch trees).
```

`@DEVELOPMENT_GUIDE.md` is Claude Code's import syntax ("CLAUDE.md files can
import additional files using `@path/to/import` syntax",
https://code.claude.com/docs/en/memory), so the guide stays the one source and
`CLAUDE.md` adds only the rule. **No `AGENTS.md`:** Claude Code reads
`AGENTS.md` only when there is no `CLAUDE.md` (same page), so adding one would
change nothing for Claude Code and would fork the instructions; other agents
can be served later by making `AGENTS.md` canonical and `CLAUDE.md` an
`@AGENTS.md` import (open question).

**What `CLAUDE.md` cannot reach, and the hooks that close most of it.** A
subagent spawned with `isolation: "worktree"`, a `claude --worktree` session and
Claude Code's periodic cleanup create and delete trees in the harness, without
reading any doc. Claude Code has hooks for exactly this
(https://code.claude.com/docs/en/hooks):

- `WorktreeCreate` fires "when a worktree is being created via `--worktree`,
  `isolation: "worktree"`, or for a background session" and **replaces** the
  default git logic. Input carries `name` (a slug such as `bold-oak-a3f2`) plus
  `cwd`; the command must print the created tree's path as the last non-empty
  line of stdout; a non-zero exit or no path fails the creation.
- `WorktreeRemove` fires "when a worktree that a `WorktreeCreate` hook created is
  being removed", with `worktree_path`. It does not fall back to git: on exit 0
  the hook must have deleted the directory; on non-zero the tree stays. Claude
  Code "never deletes a branch belonging to a hook-created worktree", so the
  hook must.
- Neither takes a matcher. Both can live in the committed project
  `.claude/settings.json`.

So a committed `.claude/settings.json` gets:

```json
{
  "hooks": {
    "WorktreeCreate": [{ "hooks": [{ "type": "command",
      "command": "python3 \"$CLAUDE_PROJECT_DIR/scripts/builder/claude_worktree_hook.py\" create" }] }],
    "WorktreeRemove": [{ "hooks": [{ "type": "command",
      "command": "python3 \"$CLAUDE_PROJECT_DIR/scripts/builder/claude_worktree_hook.py\" remove" }] }]
  }
}
```

`scripts/builder/claude_worktree_hook.py` is a stdlib adapter: it parses the
hook JSON from stdin (no `jq` dependency), calls `worktree-new.sh <name>` or
`worktree-remove.sh <worktree_path> --yes`, forwards their stderr, and makes sure
stdout carries only the path. It contains no lifecycle logic of its own, so the
human path and the harness path are the same code. (`$CLAUDE_PROJECT_DIR` as
the hook's repo-root variable is to be confirmed against the hooks reference
during PR 3a; if it is unavailable for these events, the adapter is invoked by a
path relative to the hook's `cwd`, which the input also carries.)

The hook's refusals are safe by construction: a `worktree-remove.sh` refusal
(dirty tree, unpushed commits, open PR) exits non-zero, and the documented
behaviour is that the tree then stays on disk.

**Still uncovered, and what catches it:**

| Case | Covered by |
|---|---|
| Trees made with the scripts, by a person or by Claude Code following `CLAUDE.md` | the scripts |
| Subagent `isolation: "worktree"`, `claude --worktree`, background sessions, periodic cleanup of those | the hooks → the scripts |
| `EnterWorktree` (Claude's in-session tool) | **undocumented** whether `WorktreeCreate` fires for it; the [acceptance spec](../test-plans/235-dev-env-lifecycle-and-scripts.md) tests it. If not, `CLAUDE.md` asks Claude to use the script instead, and the sweep catches the rest |
| `/tmp` scratch trees, sibling clones, any `rm -rf` | not hooked; `CLAUDE.md` forbids them for Claude; the next `worktree-remove.sh` run sweeps their entries |
| Claude Code versions without these hooks | the next `worktree-remove.sh` run |
| The 35 entries already dead on this host | one manual `uv_editable_sweep.py --yes` run after PR 1 |
| The release script's prep worktree (`release_new_version.sh:668`, `:709`) | not a dev env: it runs only `uv lock --offline` and builds no editable, so it leaves no entry; it keeps managing its own tree |

Nothing left in that table needs a schedule.

## Scripting the guides

*Requested by the repo owner beyond #235.* Rule: **a step a guide tells a person
to type, that a person would type more than once and that needs no judgement,
becomes a script; the guide then calls the script** and keeps one line saying
what it runs, so the commands stay discoverable without opening the file.
One-time judgement calls (which portal backend to prefer, which version to cut,
whether a rule is wrong for this case) stay prose.

### The three folders

| Folder | Audience | Holds |
|---|---|---|
| `scripts/builder/` | a contributor developing a feature | dev setup, worktree create/remove, lint + unit, e2e, timing and memory measurements, the uv editable sweep |
| `scripts/maintainer/` | whoever ships updates | release cut/deploy, version bump, relock, dependency bumps |
| `scripts/operator/` | whoever runs a browden service | service start/stop/restart/status/logs, health check, snapshot refresh, host diagnosis, config hardening |

Conventions, written once in `scripts/README.md` and linked from each folder's
`README.md`:

- **Every script answers `--help`** (exit 0, usage on stdout) and exits non-zero
  on failure. Anything that deletes or restarts something takes `--dry-run`, and
  where a wrong run is costly (the sweep, `worktree-remove`) dry-run is the
  default and `--yes` acts.
- **Language by audience.** `builder/` and `maintainer/` run on a POSIX dev host
  (the release script is already bash and its tests skip Windows,
  `test/unit/maintainers/test_cut_arg_parsing.py:25-27`): bash with
  `set -euo pipefail`, or stdlib Python where it parses something.
  `operator/` scripts serve end users on Linux, macOS and Windows, so they are
  **stdlib Python** and reuse `setup/installers.py`, which already knows the
  three service managers (systemd, launchd, Task Scheduler).
- **No host-specific paths baked in.** Overrides by env var, as
  `release_new_version.sh` already does (`BROWDEN_RELEASE_DIR`,
  `BROWDEN_SERVICE`, …).
- **Each folder's `README.md`** lists every script in it: one line of what it
  does, and the guide section it replaces. A unit test enforces the listing
  (see the [test plan's layout and hygiene checks](../test-plans/235-dev-env-lifecycle-and-scripts.md#layout-and-hygiene-prs-2-7)).

### What does not move

- **`setup/` stays.** It is the end-user installer, not a routine: the clone
  instructions (`README.md:103-105`, `:723-725`), runtime error messages
  (`browden/mcp/server.py:1056`, `browden/mcp/validator/popularity.py:66`,
  `browden/mcp/validator/tranco.py:9`, `browden/configs/loader/loader.py:43`),
  the installer's own printed instructions (`setup/onetime_setup.py:118`,
  `:139`, `:255`, `:349`) and `test/e2e/test_setup_script.py` all name
  `setup/*.py`. Operator scripts *wrap* `setup/fetch_tranco.py` and
  `setup/fetch_psl.py` rather than moving them.
- **`perf_benchmark/mem_profile.py` stays** beside its committed `results/`.
  `scripts/builder/perf-mem.sh` is a thin wrapper so the command is spelled one
  way (see #234's psutil point,
  [234-perf-benchmark-teardown](234-perf-benchmark-teardown.md)).
- **Host-only helpers** (an agent-session reconnect script, the host's
  `~/scripts/deploy.sh` symlink) are not repo content and are not added.

### What moves, and how references follow

| Today | Becomes | References to update |
|---|---|---|
| `maintainers/github-release/release_new_version.sh` | `scripts/maintainer/release.sh` | its own help text (`:112`, `:223`, `:446`); `$SCRIPT_DIR/close_unreleased.py` (`:725`); the five `test/unit/maintainers/*` path constants (`test_cut_arg_parsing.py:30`, `test_cut_phase_order.py:37`, `test_merge_prep_pr.py:53`, `test_prep_branch_probe.py:36`, `test_prep_pr_state.py:40`); `test/e2e/README.md:4`; host-side: the installed `~/scripts/deploy.sh` symlink chain and any agent skill pointing at `maintainers/github-release/` |
| `maintainers/github-release/close_unreleased.py` | `scripts/maintainer/close_unreleased.py` | `test/unit/maintainers/test_close_unreleased.py:23` |
| `test/unit/maintainers/` | `test/unit/scripts/maintainer/` | none outside the files |

The move is a `git mv` with no other content change, in its own PR. The old
path keeps a **forwarding stub** (`exec "$(dirname "$0")/../../scripts/maintainer/release.sh" "$@"`
plus a one-line deprecation notice on stderr) for one release, because the
deployed host invokes the script through symlinks into the release checkout,
which only updates when that checkout fast-forwards. The stub is deleted in the
release after the host links are repointed.

### Guide by guide

Line numbers are on `origin/main` at `36a932c`.

**`DEVELOPMENT_GUIDE.md`**

| Step (lines) | Script | What it does | Guide text replaced |
|---|---|---|---|
| Set up + test + lint (`:8-12`) | `builder/dev-setup.sh` | `uv sync --extra dev`; checks Python ≥ 3.11 and that Chrome is found | the three-line block → `scripts/builder/dev-setup.sh` |
| Lint + unit (`:10-11`, `:31-33`) | `builder/check.sh` | `uv run --extra dev ruff check .` then `pytest test/unit/ -q`; `--pr` adds the CHANGELOG check below | loop step 6's commands |
| CHANGELOG entry (`:27-29`) | `builder/check.sh --pr` | fails if `git diff origin/main...HEAD` does not touch `CHANGELOG.md` under `## [Unreleased]` | loop step 4 gains "`check.sh --pr` verifies this" |
| Which review rules apply (`:45-51`) | `builder/review-rules.sh` | lists the `review_rules/*/` whose `for.md` globs match the branch diff | "a rule whose globs match nothing is skipped" becomes the script's output; *reading* the rules stays prose |
| Headless e2e (`:87-89`) | `builder/e2e.sh` | `uv run --extra dev pytest test/e2e/ -q [args]`; sets `BROWDEN_HEADLESS=1` when there is no `DISPLAY`; refuses if `TMPDIR` is set (Chrome exits 21) | both bullets |
| Create worktree (`:104-110`) | `builder/worktree-new.sh <name>` | `git fetch origin main`, `git worktree add -b worktree-<name> <main>/.claude/worktrees/<name> origin/main`, `uv sync --extra dev` in it; path on the last stdout line | the block, and the sibling `../browden-<name>` layout; **no hand recipe remains** |
| Remove worktree (`:122-136`) | `builder/worktree-remove.sh <name> --yes` | refuses dirty / unpushed / open-PR trees; `git worktree remove`, `git branch -d`, `git worktree prune`, the uv editable sweep (this tree's entry and every other dead one), `git worktree list` | the block; the "refuses if dirty / don't delete an open PR" prose stays as the reason the script refuses; **no hand recipe remains** |
| (Claude Code) | `builder/claude_worktree_hook.py` + committed `.claude/settings.json`; new `CLAUDE.md` | the `WorktreeCreate`/`WorktreeRemove` hook adapter; `CLAUDE.md` imports the guide and states the scripts-only rule | new |
| (#235) | `builder/uv_editable_sweep.py` | this doc's sweep | n/a |

**`CONTRIBUTING.md`**

| Step (lines) | Script | What it does | Guide text replaced |
|---|---|---|---|
| Dev commands (`:19-22`) | `builder/dev-setup.sh`, `check.sh`, `e2e.sh` | as above | the block |
| Relock after a pyproject change (`:25-27`, `:65-67`, `:90-94`) | `maintainer/relock.sh` | `uv lock`, then `uv lock --check`; prints the `uv.lock` diffstat | "run `uv lock` and commit" ×3 |
| Bump a package (`:65-67`) | `maintainer/bump-deps.sh [pkg…]` | `uv lock --upgrade` or `--upgrade-package`, `check.sh`, diffstat | the bullet's commands |
| Run unit before pushing (`:45-46`) | `builder/check.sh` | | step 6 |
| Release steps 2-4 (`:86-96`) | `maintainer/release.sh --cut` (exists) | already does the bump, relock, CHANGELOG close, tag | the numbered list becomes "run `release.sh --cut`; this is what it does:" |
| Manual `stable` fallback (`:105-106`) | none | emergency judgement; stays prose | n/a |

**`README.md`**

| Step (lines) | Script | What it does | Guide text replaced |
|---|---|---|---|
| Install (`:103-105`, `:723-725`) | `setup/onetime_setup.py` (exists) | n/a | unchanged |
| Portal diagnosis (`:147-152`) | `operator/portal_check.py` (Linux) | the `systemctl --user status` and timed `dbus-send` probes; verdict healthy/broken; `--print-config` prints the `portals.conf` sample | the block; choosing the backend (`:154-171`) stays prose |
| Snapshot refresh (`:507`, `:759-762`) | `operator/refresh_snapshots.py` | `setup/fetch_tranco.py` + `setup/fetch_psl.py` (pass-through `--config-dir`, `--top-n`), then `service.py restart` if a service is installed, else says to restart the agent | the two-command block |
| Service restart (`:761`) and status | `operator/service.py {status,start,stop,restart,logs}` | one front over systemd / launchd / Task Scheduler, `--service-name` | the `systemctl --user restart` line |
| Health (release script stage 4) | `operator/health.py` | service active **and** listening on its port **and** the SSE endpoint answers; exit 0/1 | new; `release.sh` calls it instead of its inline check |
| Hardening (`:597-601`) | `operator/harden_config.py` (POSIX) | `--check` reports what is not root-owned/read-only; `--apply` runs the `chown`/`chmod` under `sudo` | the block; setup's printed hardening step (`setup/onetime_setup.py:349` region) points at it |
| MCP JSON blocks (`:116-122`, `:744-749`, `:782-786`) | none | setup already prints them | unchanged |
| Dev commands (`:804-807`) | `builder/dev-setup.sh`, `check.sh`, `e2e.sh` | as in `CONTRIBUTING.md` | the block |

**`docs/measuring-e2e-runtime.md`**

| Step (lines) | Script | What it does | Guide text replaced |
|---|---|---|---|
| The measurement (`:15-16`) and its conditions | `builder/e2e-runtime.sh` | refuses if another Chrome/browden is running or `-n` is passed; runs `pytest test/e2e/ -q --durations=25`; prints the pytest total with host, commit, Python, uv and Chrome versions | the block; the *why* of each rule stays |
| Post-change check (`:90-92`) | `builder/check.sh` | | the block |

**`perf_benchmark/README.md`**: `:13-15` → `builder/perf-mem.sh [knobs]`
(`uv run --extra dev python perf_benchmark/mem_profile.py "$@"`). Lands after
#234 PR 1 ([234-pr1-honest-teardown](../prs/234-pr1-honest-teardown.md)), which
rewrites those same lines and owns that command; this plan adds the script call
above #234's line and keeps it as what the script runs.

**`test/e2e/README.md`**: `:12` → `builder/e2e.sh`; `:4`'s `~/scripts/deploy.sh`
→ `scripts/maintainer/release.sh`.

**No scriptable steps:** `SECURITY.md` (private reporting is a judgement act),
`docs/dom-reads.md` (agent tool-call examples, not shell), the ADR
`docs/e2e-test-reconciliation-and-review-rules.md`, `review_rules/README.md`
(adding a rule is judgement), `.github/PULL_REQUEST_TEMPLATE.md` (its checklist
is covered by `check.sh --pr`), `CODE_OF_CONDUCT.md`, `CHANGELOG.md`.

### Per-folder summary

- **builder/** (10): `dev-setup.sh`, `check.sh`, `e2e.sh`, `e2e-runtime.sh`,
  `review-rules.sh`, `worktree-new.sh`, `worktree-remove.sh`,
  `claude_worktree_hook.py`, `uv_editable_sweep.py`, `perf-mem.sh`.
- **Repo root / `.claude/`** (not scripts, but part of the same change):
  `CLAUDE.md`, `.claude/settings.json` (the two hooks), `.gitignore` gains
  `.claude/worktrees/` and `.claude/settings.local.json`.
- **maintainer/** (4): `release.sh` (moved), `close_unreleased.py` (moved),
  `relock.sh`, `bump-deps.sh`.
- **operator/** (5): `service.py`, `health.py`, `refresh_snapshots.py`,
  `portal_check.py`, `harden_config.py`.

## Implementation steps

Part 1, the sweep (#235 proper):

1. `scripts/builder/uv_editable_sweep.py`: `find_editable_entries(cache_root)
   -> list[Entry]` (pure scan), `classify(entry, exists=os.path.exists) ->
   Live | Dead | Skipped(reason)`, `remove(dead, *, dry_run) -> int` (bytes
   freed), and `main()`. Cache root from `--cache-dir`, else `uv cache dir`
   (a subprocess, so it honours `UV_CACHE_DIR` and uv's own platform logic),
   never a hard-coded `~/.cache/uv`. Standard library only, Python ≥ 3.11, POSIX
   `fcntl` for the lock (on Windows: skip the lock step and say so; browden's
   dev workflow is Linux/macOS, but the unit suite runs on Windows too, so the
   import must be guarded).
2. Unit tests in `test/unit/scripts/builder/test_uv_editable_sweep.py` over a fake
   cache built in `tmp_path` (the filesystem under `tmp_path` is the external
   boundary; no private helper is stubbed, per
   `review_rules/fake-only-external-boundaries`).
3. `DEVELOPMENT_GUIDE.md` worktree-lifecycle section: the interim sweep line
   and one paragraph on why (`prune` cannot collect these). PR 3a replaces the
   section with the two scripts.
4. `CHANGELOG.md` `[Unreleased]` entry (every PR, `DEVELOPMENT_GUIDE.md:27-29`).
5. Correct issue #235 in a comment: there is no `scripts/dev-worktree.sh` in
   browden; the fix is the scripts-own-the-lifecycle design (PR 3a) with the
   sweep run from `worktree-remove.sh`.
6. After merge, run `uv_editable_sweep.py --yes` once on the dev host to collect
   the 35 entries already dead.

(The release-script call planned in an earlier revision is dropped; see option
H.)

Part 2, scripting the guides (the widened scope): PRs 2-7 under
[Delivery](#delivery); each PR doc gives that PR's files, guide rewrites, tests,
CHANGELOG line, dependencies and size. Part 1's steps above are PR 1.

## Risks / open questions

- **Coupling to uv's private cache layout.** `sdists-v9/editable`,
  `archive-v0`, `revision.rev` and the per-bucket `.lock` are uv internals,
  observed on uv 0.11.8, and uv is deliberately unpinned
  (`CONTRIBUTING.md:76-77`). Mitigation: fail closed on any unrecognised shape,
  and the integration test pins the premise. A uv layout bump makes the sweep a
  no-op until updated, never a wrong delete.
- **Is the bucket `.lock` really uv's build lock, and does uv use `flock` on
  it?** Inferred from the layout, not from uv's source. If not, step 2's
  re-check still narrows the race to the window between `stat` and `rmtree` for
  a path that was dead at scan time and recreated *and* synced inside it, and
  the consequence is a failed or redone `uv sync`, not a broken venv. To verify
  during implementation.
- **Does `uv cache clean browden` reach editable buckets?** Unverified; matters
  only if option C is chosen instead.
- **No scheduled backstop any more.** Hand-removed trees' entries wait for the
  next `worktree-remove.sh` run (~76 KB each). If scripted removals turn out to
  be rare in practice, re-add option H; nothing else in the design changes.
- **Does `WorktreeCreate` fire for `EnterWorktree`?** The hooks reference lists
  `--worktree`, `isolation: "worktree"` and background sessions, not the
  in-session `EnterWorktree` tool. Tested in the
  [acceptance spec](../test-plans/235-dev-env-lifecycle-and-scripts.md); if it
  does not fire, such trees are made by git, are not removed through our hook,
  and are collected only by the sweep's next run.
- **Hooks change every Claude Code user's worktrees in this repo.** A committed
  `WorktreeCreate` hook replaces the default for anyone using Claude Code here:
  every subagent worktree now runs `uv sync` (seconds, from cache) and needs
  `python3`, `git` and bash on `PATH`. On Windows the bash scripts need Git
  Bash; if a contributor's Claude Code on Windows cannot run them, worktree
  creation **fails** (the hook contract treats non-zero as failure). Options:
  the adapter falls back to a plain `git worktree add` when bash is missing, or
  the hooks go in `.claude/settings.local.json` per host instead of committed
  settings. Recommended: commit them, with the fallback.
- **`.worktreeinclude` is ignored when a `WorktreeCreate` hook is active** (per
  the worktrees doc). The repo has none today; if one is added, the script must
  copy those files itself.
- **`AGENTS.md`.** Not added: Claude Code reads it only when no `CLAUDE.md`
  exists. If the project wants to serve other coding agents, make `AGENTS.md`
  canonical and `CLAUDE.md` a one-line `@AGENTS.md` import plus the rule.
- **`CLAUDE.md` importing the whole guide** puts ~150 lines into every Claude
  Code session in this repo. Acceptable for this repo's size; the alternative
  is a link instead of an import, which Claude may not follow.
- **Default mode.** Should a bare invocation be `--dry-run`, with `--yes` to
  delete? Safer for a first-time human; `worktree-remove.sh` and the hook pass
  `--yes`. **Decided: dry-run by default** (pinned in the
  [acceptance spec](../test-plans/235-dev-env-lifecycle-and-scripts.md#the-sweep-pr-1));
  reopen only if it proves a nuisance.
- **Other checkouts of other projects** share the same cache and leak the same
  way. Out of scope for browden; `--any-project` exists so the host can use the
  same tool for them if it wants to.

Raised by the guide-scripting widening:

- **Host links into `maintainers/github-release/`.** The deployed host runs the
  release script through a symlink chain into the release checkout, and an
  agent skill points at that folder. The forwarding stub covers one release;
  repointing the links is a host action outside the repo. Who does it, and is
  one release long enough?
- **Operator scripts in Python, builder/maintainer in bash**: two languages
  under one `scripts/`. The alternative (all Python) means rewriting a working,
  heavily tested release script; recommended: no.
- **`operator/service.py restart` closes Chrome for every session on that
  service.** It must never be the default subcommand, and `refresh_snapshots.py`
  must say it is about to restart and accept `--no-restart`.
- **`harden_config.py --apply` needs `sudo`** and will prompt for a password;
  it cannot be run unattended and should not be wired into setup automatically.
- **`check.sh --pr`'s CHANGELOG check is local only.** Adding it to CI would
  make the "every PR" rule enforced rather than remembered; that is a policy
  change for the maintainer to choose, not part of this plan.
- **`setup/` staying put** keeps two homes for operator-ish code (`setup/` and
  `scripts/operator/`). Moving it would break the clone-and-run instructions and
  runtime error text for every installed user; recommended: keep.
- **Guide drift.** The cross-reference test catches a guide re-spelling a
  scripted command only for the patterns it knows; a new guide step added later
  still needs a reviewer to ask "should this be a script?".

## Delivery

Eight ordered PRs, each independently mergeable and green on its own, each with
its own `CHANGELOG.md` `[Unreleased]` line (`DEVELOPMENT_GUIDE.md:27-29`):

| PR | Doc | Depends on | Size |
|---|---|---|---|
| 1 | [235-pr1-uv-editable-sweep](../prs/235-pr1-uv-editable-sweep.md) | none | M |
| 2 | [235-pr2-scripts-layout-inventory](../prs/235-pr2-scripts-layout-inventory.md) | 1 | S |
| 3a | [235-pr3a-worktree-lifecycle-scripts](../prs/235-pr3a-worktree-lifecycle-scripts.md) | 1, 2 | M |
| 3b | [235-pr3b-builder-guide-scripts](../prs/235-pr3b-builder-guide-scripts.md) | 2 | M |
| 4 | [235-pr4-move-release-script](../prs/235-pr4-move-release-script.md) | 2 | M |
| 5 | [235-pr5-operator-maintainer-scripts](../prs/235-pr5-operator-maintainer-scripts.md) | 4 | L |
| 6 | [235-pr6-perf-mem-wrapper](../prs/235-pr6-perf-mem-wrapper.md) | 2 and #234 PR 1 | S |
| 7 | [235-pr7-remove-forwarding-stub](../prs/235-pr7-remove-forwarding-stub.md) | 4 released once, host links repointed | XS |

The full test plan and acceptance spec, every item tagged with its PR, is
[../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md).

**Relation to the other plans.** #233 (session reclaim,
[233-session-reclaim](233-session-reclaim.md)), #234 (perf benchmark teardown,
[234-perf-benchmark-teardown](234-perf-benchmark-teardown.md)) and #236
(profile storage sweep, [236-profile-storage-sweep](236-profile-storage-sweep.md))
change server code and `perf_benchmark/`; none touches `maintainers/`, `setup/`
or the worktree recipe. Their agreed order is #234 PR 1 → #233 PR 2, #233 PR 2
→ #236 PR 4, and #233 PR 4 → #234 PR 3. This plan interleaves freely except
where noted: PR 6 (`perf-mem.sh`) waits for
[#234 PR 1](../prs/234-pr1-honest-teardown.md), which owns the command spelling
in `perf_benchmark/README.md:13-15`, the `mem_profile.py` docstring and the
psutil guard's message (PR 6 only adds the script call above #234's line). The
guide rewrites in PRs 3b and 5 touch `README.md`/`test/e2e/README.md`, which
#233 (`close_tab` row `:211`, e2e table rows) and #236 PR 3
(`README.md:509-560`, directly after PR 5's `:507`) also edit: different hunks,
expect only rebase-level conflicts.
