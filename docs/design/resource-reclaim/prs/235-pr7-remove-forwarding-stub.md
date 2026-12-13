# #235 PR 7: remove the `maintainers/github-release/` forwarding stub

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Delete the forwarding stub PR 4 left at the old release-script path, and the
`maintainers/` folder, once the host no longer needs them.

## Scope

**Deletes:** the forwarding stub and `maintainers/`.

**Rewrites guide text:** none.

Precondition (host action outside the repo, see the design's open question on
host links): the deployed host's symlink chain into the release checkout and
any agent skill pointing at `maintainers/github-release/` have been repointed
to `scripts/maintainer/`.

## Tests it adds

See the
[test plan, inventory](../test-plans/235-dev-env-lifecycle-and-scripts.md#inventory-and-guide-cross-reference-pr-2).

- The inventory test asserts `maintainers/` is gone.

## CHANGELOG `[Unreleased]`

> Removed the `maintainers/github-release/` forwarding stub.

## Depends on / blocks

**Depends on:** [#235 PR 4](235-pr4-move-release-script.md) released once, host
links repointed.

**Blocks:** nothing. This is the last PR; the plan's acceptance spec holds on
`main` after it.

## Size

XS.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- The inventory test's `maintainers/`-gone assertion passes.
- `git grep -n 'maintainers/github-release'` returns only `CHANGELOG.md`
  history lines.
- `ls scripts/builder scripts/maintainer scripts/operator` shows exactly the
  design's per-folder lists plus each folder's `README.md`.
- `scripts/maintainer/release.sh --status` still exits 0.
- Unit (Linux, macOS, Windows) and headless e2e green; CHANGELOG entry present.
- Every box in the [acceptance spec](../test-plans/235-dev-env-lifecycle-and-scripts.md)
  holds on `main`.
