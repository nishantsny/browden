# #235 PR 3a: dev worktrees created and removed only by scripts (and Claude Code hooks)

**Issue:** #235 · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Make two scripts the only way to create and remove a dev environment, point
Claude Code at them through a repo-root `CLAUDE.md` and committed
`WorktreeCreate` / `WorktreeRemove` hooks, and have every removal run the uv
editable sweep. This stops the #235 leak at the source (design option G,
together with A).

## Scope

**Creates:**
- `scripts/builder/worktree-new.sh <name> [--branch <branch>] [--base <ref>]`:
  tree at `<main checkout>/.claude/worktrees/<name>` (main checkout from
  `git rev-parse --path-format=absolute --git-common-dir`); branch defaults to
  `worktree-<name>`, base to freshly fetched `origin/main`; refuses an existing
  directory and an existing branch with commits not on `origin/main`; runs
  `git fetch origin main`, `git worktree add -b <branch> <path> <base>`,
  `uv sync --extra dev`; prints the absolute path as the last stdout line,
  everything else on stderr; a failed `uv sync` warns and still exits 0.
- `scripts/builder/worktree-remove.sh <name|path> [--yes]`: refuses non-worktrees
  of this repo and the main checkout; refuses a dirty tree, a branch with
  commits on no remote, and (when `gh` is present and authenticated) a branch
  with an open PR (`DEVELOPMENT_GUIDE.md:130-136`); runs `git worktree remove`,
  `git branch -d` (falling back to `-D` only when
  `gh pr list --state merged --head <branch>` finds the merged PR),
  `git worktree prune`, `uv_editable_sweep.py --yes`, `git worktree list`;
  dry-run by default, `--yes` acts, hook mode always passes `--yes`.
- `scripts/builder/claude_worktree_hook.py`: stdlib adapter; parses the hook
  JSON from stdin (no `jq`), calls `worktree-new.sh <name>` or
  `worktree-remove.sh <worktree_path> --yes`, forwards stderr, keeps stdout to
  the path only. No lifecycle logic of its own. Confirm `$CLAUDE_PROJECT_DIR`
  against the hooks reference in this PR; if unavailable for these events,
  invoke the adapter by a path relative to the hook's `cwd`. Recommended
  (design's open question): fall back to a plain `git worktree add` when bash is
  missing.
- Repo-root `CLAUDE.md` (imports `@DEVELOPMENT_GUIDE.md`, states the
  scripts-only rule, forbids hand `git worktree add`/`remove`/`rm -rf` and dev
  trees outside `.claude/worktrees/`).
- Committed `.claude/settings.json` with the `WorktreeCreate`/`WorktreeRemove`
  hooks (exact JSON in the design).
- `.gitignore` gains `.claude/worktrees/` and `.claude/settings.local.json`.

**Rewrites guide text:** `DEVELOPMENT_GUIDE.md:98-136` "Worktree lifecycle"
rewritten to the two scripts, no hand recipe (this replaces PR 1's interim
line); `:19` and `:36` point at them.

## Tests it adds

What each asserts is in the
[test plan, scripts own the dev-env lifecycle](../test-plans/235-dev-env-lifecycle-and-scripts.md#scripts-own-the-dev-env-lifecycle-pr-3a).

- `test/unit/scripts/builder/test_worktree_lifecycle.py` over a temp git repo
  with a bare `origin`: create lands in `.claude/worktrees/<name>` on
  `worktree-<name>`, path is the last stdout line; remove refuses dirty /
  unpushed / open-PR via a fake `gh` on `PATH`; remove deletes dir and branch
  and runs the sweep, with `uv` faked on `PATH`.
- `test/unit/scripts/builder/test_claude_worktree_hook.py`: hook JSON on stdin →
  only the path on stdout; non-zero on refusal with the tree intact.
- `test/unit/scripts/builder/test_settings_hooks.py`: the committed settings name
  the adapter for both events.

## CHANGELOG `[Unreleased]`

> Dev worktrees are now created and removed only with
> `scripts/builder/worktree-new.sh` / `worktree-remove.sh`; Claude Code uses them
> through `CLAUDE.md` and `WorktreeCreate`/`WorktreeRemove` hooks, and removal
> sweeps dead uv editable entries (#235).

## Depends on / blocks

**Depends on:** [#235 PR 1](235-pr1-uv-editable-sweep.md),
[#235 PR 2](235-pr2-scripts-layout-inventory.md).

**Blocks:** nothing in this plan.

## Size

M.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- `uv run --extra dev pytest test/unit/scripts/builder/test_worktree_lifecycle.py test/unit/scripts/builder/test_claude_worktree_hook.py test/unit/scripts/builder/test_settings_hooks.py -q`
  passes (Linux/macOS; skipped on Windows like the other bash-script tests).
- Live, by hand: `worktree-new.sh acc-235` prints
  `<main>/.claude/worktrees/acc-235` last, the tree is on `worktree-acc-235`,
  and its `.venv/bin/python -c "import browden"` exits 0; then
  `worktree-remove.sh acc-235 --yes` removes directory and branch, the sweep
  reports `0 dead`, and every tree in `git worktree list` still imports
  browden.
- Live, refusal: an uncommitted file makes `worktree-remove.sh <name> --yes`
  exit non-zero with the tree untouched.
- Live, Claude Code follows `CLAUDE.md` (acc-235b: `worktree-new.sh` call and no
  `git worktree add`; "remove it" → `worktree-remove.sh`).
- Live, subagent `isolation: "worktree"`: tree under `.claude/worktrees/` with a
  `.venv`; on clean end, directory **and** branch gone, sweep `0 dead`.
- Live, `claude --worktree acc-235c`: same observations.
- Live, `EnterWorktree`: whether the hook fired is recorded into the design
  doc's open question.
- `git check-ignore .claude/worktrees/x` succeeds on a fresh clone.
- `DEVELOPMENT_GUIDE.md` has no `git worktree add` / `git worktree remove`
  outside a sentence describing what the scripts run
  (`test_guides_call_scripts_not_commands`).
- Unit (Linux, macOS, Windows) and headless e2e suites green; CHANGELOG entry
  present.
