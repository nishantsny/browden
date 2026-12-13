# #235 PR 4: move the release script to `scripts/maintainer/release.sh`

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Move the maintainer release tooling under `scripts/maintainer/` as a pure
`git mv`, with a forwarding stub at the old path for one release, because the
deployed host invokes the script through symlinks into the release checkout,
which only updates when that checkout fast-forwards.

## Scope

**Creates / moves:**
- `git mv maintainers/github-release/{release_new_version.sh,close_unreleased.py}`
  → `scripts/maintainer/{release.sh,close_unreleased.py}`.
- `git mv test/unit/maintainers` → `test/unit/scripts/maintainer`.
- Forwarding stub at the old path:
  `exec "$(dirname "$0")/../../scripts/maintainer/release.sh" "$@"` plus a
  one-line deprecation notice on stderr.

The move is a `git mv` with no other content change. References that follow
(design, *What moves, and how references follow*):
- `release.sh`'s own help text (`:112`, `:223`, `:446`);
  `$SCRIPT_DIR/close_unreleased.py` (`:725`).
- The five `test/unit/maintainers/*` path constants
  (`test_cut_arg_parsing.py:30`, `test_cut_phase_order.py:37`,
  `test_merge_prep_pr.py:53`, `test_prep_branch_probe.py:36`,
  `test_prep_pr_state.py:40`) and `test_close_unreleased.py:23`.
- `test/e2e/README.md:4`.
- Host-side (outside the repo): the installed `~/scripts/deploy.sh` symlink
  chain and any agent skill pointing at `maintainers/github-release/`.

**Rewrites guide text:** `CONTRIBUTING.md:79-106` (release list → "run
`release.sh --cut`; this is what it does:"); `test/e2e/README.md:4`
(`~/scripts/deploy.sh` → `scripts/maintainer/release.sh`).

## Tests it adds

See the
[test plan, release script move](../test-plans/235-dev-env-lifecycle-and-scripts.md#release-script-move-pr-4).

- The six moved tests with updated path constants.
- A stub test: the old path's `--help` exits 0 and names the new path.

## CHANGELOG `[Unreleased]`

> Moved the release script to `scripts/maintainer/release.sh`; the old path
> forwards for one release.

## Depends on / blocks

**Depends on:** [#235 PR 2](235-pr2-scripts-layout-inventory.md).

**Blocks:**
- [#235 PR 5](235-pr5-operator-maintainer-scripts.md) (`release.sh` stage 4
  calls `operator/health.py`).
- [#235 PR 7](235-pr7-remove-forwarding-stub.md) (after this PR is released once
  and host links are repointed).

## Size

M (mostly moves).

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- The six moved tests and the stub test pass.
- `scripts/maintainer/release.sh --status` exits 0 and reports state
  (read-only); `scripts/maintainer/release.sh --dry-run test/e2e/test_tabs.py`
  redeploys and passes on the host.
- `maintainers/github-release/release_new_version.sh --help` exits 0 and names
  `scripts/maintainer/release.sh` (holds during PRs 4-6 only).
- `CONTRIBUTING.md:79-106` and `test/e2e/README.md:4` rewritten.
- shellcheck and ruff clean; unit (Linux, macOS, Windows) and headless e2e
  green; CHANGELOG entry present.
