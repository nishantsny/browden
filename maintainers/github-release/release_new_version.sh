#!/usr/bin/env bash
#
# deploy.sh — redeploy browden to the live systemd --user service from the deploy
# branch (origin/main by default), then run the e2e suite as a post-deploy smoke test.
#
# Pipeline (fails fast — any step aborts with a non-zero exit):
#   0. preflight  — release checkout / venv / config / systemctl all present
#   0b. (--cut only) settle the version on main: build the prep branch, open its
#      PR, and STOP -- its CI now runs on GitHub while stages 1-5b run here
#   1. fast-forward the release checkout to origin/$BROWDEN_DEPLOY_BRANCH (default main)
#   2. sync the release venv to the pulled uv.lock (uv sync --locked),
#      so a ff-pull that ADDED a runtime dependency doesn't crash-loop the
#      service on import — same editable install setup/onetime_setup.py does
#   3. validate the config loads under the JUST-PULLED code (before we restart,
#      so a config the new schema rejects fails fast instead of crash-looping)
#   4. restart the service + health-check (active AND listening on the port)
#   5. run the e2e suite from the deployed tree (post-deploy verification)
#   5b. check the latency budgets on THIS host (CI cannot: the faults are host state)
#   5c. (--cut only) land it: wait for the prep PR's CI, merge it (--admin, since
#      its author cannot approve their own PR), redeploy, then tag
#   6. tag + publish the GitHub release
#
# Stages 0b and 5c bracket the local checks on purpose. CI tests the code; stages
# 1-5b test this host's live service, which CI cannot see. Both are wanted, they
# take about as long, and neither needs the other's result -- so the PR is opened
# first and the two run concurrently, cutting a release from ~45 minutes to ~25.
# The concurrency is free: CI runs on GitHub whether or not this script waits.
#
# Idempotent: safe to re-run even when already at the deploy branch (it redeploys).
#
# The Tranco snapshot lives beside the config in ~/.browden (NOT in the checkout),
# so the release tree stays clean and the ff-pull just works — see the deploy
# notes. Untracked files in the release tree are ignored; only local *tracked*
# edits (which would block the ff-pull) abort the deploy.
#
# Overridable via env (defaults match the live host):
#   BROWDEN_RELEASE_DIR  release checkout to deploy FROM  ($HOME/projects/browser-guard-release)
#   BROWDEN_DEPLOY_BRANCH  branch to deploy (default main); the checkout must be ON
#                          this branch. Lets you smoke-test a feature branch on the
#                          live service before merge; --release stays main-only.
#   BROWDEN_ALLOWLIST    allowlist config the service loads (~/.browden/allowlist.yaml)
#   BROWDEN_SERVICE      systemd --user unit name           (browden.service)
#   BROWDEN_PORT         port to health-check              (derived from the unit's MCP_PORT)
#   BROWDEN_E2E_VENV     persistent venv to run e2e from     (default: a fresh one per run)
#   BROWDEN_SKIP_LATENCY=1  skip the stage-5b latency gate (host problem already known)
#
# Usage (run with --help for the full guide, which is the authority — this header
# is a summary and the help text is what gets maintained):
#   ~/scripts/deploy.sh                          # deploy + run the whole e2e suite
#   ~/scripts/deploy.sh test/e2e/test_tabs.py    # deploy + run only these e2e tests
#   ~/scripts/deploy.sh --status                 # read-only: where everything stands
#   ~/scripts/deploy.sh --cut                    # cut the next MINOR release, resumably
#   ~/scripts/deploy.sh --cut=v1.13.0            # cut this exact version
#   ~/scripts/deploy.sh --release=v1.0.1         # low-level: deploy + e2e, THEN tag
#
# --cut is the normal path and replaces the `release-browden` Claude skill this
# script used to be driven by (issue #215): it works out the version, opens and
# merges the CHANGELOG/version-bump PR, then deploys, e2es and tags. It is
# RESUMABLE — every run re-derives its phase from git and gh, so repeating the
# same command after any interruption continues from wherever it got to, and
# there is no state file to go stale. Exit 75 means "not finished, nothing
# wrong, re-run" (prep CI still going).
#
# --release=<tag> is the ONLY way the GitHub release steps run. gh presence + auth
# are checked in preflight (start of the run) when --release is set, so an auth
# problem fails in seconds rather than after the ~7-minute deploy + e2e. After a
# fully green deploy + e2e (guarded on $deploy_ok), it fail-closed verifies the
# release preconditions (the tested HEAD is on origin/main, the tag's version has a
# CHANGELOG.md section, pyproject matches, the tag doesn't already exist), then
# annotates + pushes the tag and watches the `release` workflow (which fast-forwards
# `stable` and cuts the GitHub Release) with a 10-minute timeout, reporting
# success/failure/timeout. Any precondition failing aborts BEFORE the tag is
# created — nothing is pushed.
set -euo pipefail

# Where this script really lives, with every symlink resolved. ~/scripts/deploy.sh
# is a symlink (via ~/.maintainers) to the copy inside the release checkout, so
# `dirname "$0"` would name the symlink's directory and miss the helper files that
# sit beside the real script.
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

RELEASE_DIR="${BROWDEN_RELEASE_DIR:-$HOME/projects/browser-guard-release}"
CONFIG="${BROWDEN_ALLOWLIST:-$HOME/.browden/allowlist.yaml}"
SERVICE="${BROWDEN_SERVICE:-browden.service}"
# Branch to deploy. Defaults to main; override to smoke-test a feature branch on
# the live service before it merges (the checkout must be on that branch). A
# GitHub release (--release) is refused for anything but main — see preflight.
DEPLOY_BRANCH="${BROWDEN_DEPLOY_BRANCH:-main}"
# The checkout the prep worktree is branched from. Deliberately NOT the release
# checkout: that one must stay clean and on main for the deploy's ff-pull, and a
# worktree add would not disturb it but a human debugging one there would.
SOURCE_DIR="${BROWDEN_SOURCE_DIR:-$HOME/projects/browser-guard}"
# How long one --cut run waits for the prep PR's checks before giving up and
# telling you to re-run. Bounded rather than unbounded so the script never looks
# hung; re-running resumes, so a short wait costs nothing.
CI_TIMEOUT="${BROWDEN_CI_TIMEOUT:-900}"
# Health-check the port the live unit actually binds — read MCP_PORT from its
# Environment rather than hardcode a literal, so this can never drift from the
# service. Overridable via BROWDEN_PORT; validated (non-empty) in preflight.
PORT="${BROWDEN_PORT:-$(systemctl --user show "$SERVICE" -p Environment --value 2>/dev/null \
    | tr ' ' '\n' | sed -n 's/^MCP_PORT=//p' | head -1)}"
VENV_PY="$RELEASE_DIR/.venv/bin/python"

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
    cat <<'USAGE'
deploy.sh — cut browden releases. Cutting is the DEFAULT: run it with no
arguments and it releases, after asking you once to confirm the version.

  The file in the repo is maintainers/github-release/release_new_version.sh.
  `deploy.sh` is the name of the installed symlink (~/scripts/deploy.sh) and is
  how the examples below are written; running the checked-in copy directly works
  exactly the same, and its own menu names it as you invoked it.

  ~/scripts/deploy.sh                      CUT the next MINOR release, end to end
  ~/scripts/deploy.sh --cut=v1.13.0        cut this exact version
  ~/scripts/deploy.sh -y                   cut, and skip the confirmation
  ~/scripts/deploy.sh --status             read-only: where everything stands
  ~/scripts/deploy.sh --dry-run            deploy + e2e only. No PR, no tag.
  ~/scripts/deploy.sh --dry-run test/e2e/test_tabs.py   ...only these e2e tests
  ~/scripts/deploy.sh --release=v1.13.0    low-level: deploy + tag NOW, no prep

THE DEFAULT CUTS. THAT IS THE CHANGE.
  Bare `deploy.sh` used to deploy and stop. It now cuts a release. It asks you
  to confirm the version first, exactly once, and `-y` skips that. If stdin is
  not a terminal and you did not pass `-y`, it REFUSES rather than releasing
  unattended — so a cron or a pipe cannot publish by accident.

  Want the old behaviour (redeploy + prove the e2e is green, release nothing)?
  That is `--dry-run`.

  --release=<tag> skips the prep entirely and expects the version to be settled
  on main already. It is the escape hatch, not the normal path.

WHAT --cut DOES, PHASE BY PHASE
  Each run re-derives the phase. Nothing is remembered between runs.

  1. Version. --cut with no value bumps the MINOR of the latest tag (v1.12.0 ->
     v1.13.0); patch releases need --cut=vX.Y.Z spelled out. Never invents a
     version when you gave one.
  2. Is the version already settled on origin/main (a `## [<version>]` section in
     CHANGELOG.md AND a matching pyproject version)? If yes, straight to 5.
  3. Otherwise: is there a release/v<version> PR?
       none      -> make the prep branch in a temp worktree off origin/main: set
                    the pyproject version, `uv lock --offline` (uv.lock pins the
                    project's own version and CI runs `uv sync --locked`), move
                    the [Unreleased] notes under a dated `## [<version>]`
                    heading, fix the compare links, commit, push, open the PR.
       open      -> wait for its checks. Green: squash-merge it. Red: stop and
                    say which check failed. Still running: stop with exit 75 and
                    say to re-run.
       merged    -> continue.
  4. Re-check the HARD RULE on origin/main now that the prep is in.
  5. Deploy + e2e + tag, as --release does: fast-forward the release checkout,
     sync the venv, validate the config, restart, run the full e2e, check the
     latency budgets, and ONLY on a fully green run verify the preconditions
     again, tag the tested commit and watch the `release` workflow fast-forward
     `stable` and publish the Release.

HARD RULE — the script enforces it, twice
  A tag is never created unless, on origin/main: CHANGELOG.md has a
  `## [<version>]` section for it, AND pyproject's version equals it. The tag's
  own commit must already describe the release. Stage 5c checks it after the prep
  merges; the tag stage checks it again against the commit it is about to tag.

  The prep PR is merged with --admin, because main's ruleset wants an approving
  review and GitHub does not let a PR's author approve their own -- so an
  unattended cut could never satisfy it. --admin bypasses required status checks
  as well, which makes the script's own checks-green wait in stage 5c the last
  gate before main. It is fatal on a failed check, and must stay that way.

FAIL-CLOSED, AND THE ONE POINT OF NO RETURN
  Every deploy and e2e failure aborts before a tag exists, so a red run never
  publishes. gh presence and auth are checked at the START of a release run, so
  an auth problem costs seconds instead of a ~7-minute e2e. The point of no
  return is `git push origin <tag>`: after that the tag is public even if the
  workflow then fails. Everything before it is safe to re-run.

  What is NOT fail-closed, by nature: the merge in stage 5c and the tag push are
  real, outward-facing actions. The version is yours to choose — pass --cut=<tag>
  if you do not want the minor bump.

RESUMING, CONCRETELY
  Interrupted anywhere -> run the same `--cut` line again. A re-run repeats the
  local deploy + e2e (they are not recorded anywhere -- the phase is re-derived
  from git and gh, never from a state file), so allow for that time again.
  Exit 75 means "not finished, nothing wrong, come back" (CI still running).
  Exit 1 means something needs a human.
  The temp prep worktree is removed as soon as its PR exists -- before the merge,
  because while it holds the release branch the merge cannot delete that branch
  locally and reports a failure for a merge that worked. A leftover one from an
  earlier run is cleaned up by the next `--cut`, on every path it can take.

ENVIRONMENT
  BROWDEN_RELEASE_DIR   release checkout to deploy FROM ($HOME/projects/browser-guard-release)
  BROWDEN_SOURCE_DIR    checkout the prep worktree is made from ($HOME/projects/browser-guard)
  BROWDEN_DEPLOY_BRANCH branch to deploy (default main); --release/--cut are main-only
  BROWDEN_ALLOWLIST     allowlist the service loads (~/.browden/allowlist.yaml)
  BROWDEN_SERVICE       systemd --user unit (browden.service)
  BROWDEN_PORT          port to health-check (read from the unit's MCP_PORT)
  BROWDEN_E2E_VENV      persistent venv to run e2e from (default: fresh per run)
  BROWDEN_SKIP_LATENCY=1  skip the stage-5b latency gate (known host problem)
  BROWDEN_CI_TIMEOUT    seconds to wait for prep-PR checks per run (default 900)

GOTCHAS
  * The `release` workflow only fires for a tag whose commit contains
    .github/workflows/release.yml (true on main since the release-channel change).
  * A 403 on the stable push / release create means repo Settings -> Actions ->
    General -> Workflow permissions is not "Read and write" (or `stable` is
    protected against the workflow). Fix it, then `gh run rerun <id>`.
  * The Tranco snapshot lives beside the config in ~/.browden, not in the
    checkout, so the release tree stays clean and the ff-pull just works.
  * Untracked files in the release tree are ignored; only local *tracked* edits
    abort the deploy.
  * `--dry-run` is the routine redeploy -- NOT a plain invocation, which now
    cuts a release. A release only ever tags on a fresh, green deploy + e2e.
USAGE
}

# How this run was actually invoked, for anything user-facing. The repo file is
# release_new_version.sh and `deploy.sh` is only the installed symlink's name, so
# a hardcoded "deploy.sh" prints a command that does not exist when someone runs
# the checked-in copy directly.
SELF="$(basename "$0")"

# Split out the mode flags; everything else is passed through to pytest as e2e
# args. CUTTING IS THE DEFAULT: no arguments means release. --dry-run is how you
# ask for the old deploy-and-stop behaviour.
RELEASE_TAG=""
CUT_VERSION=""
DO_CUT=1          # the default
CUT_EXPLICIT=0    # did they actually TYPE --cut? needed for the conflict checks:
                  # the modes below switch DO_CUT off, so comparing against it
                  # would let `--cut --release=x` through depending on arg order.
DO_STATUS=0
DRY_RUN=0
ASSUME_YES=0
E2E_ARGS=()
for arg in "$@"; do
    case "$arg" in
        --release=*) RELEASE_TAG="${arg#--release=}"; DO_CUT=0 ;;
        --cut)       DO_CUT=1; CUT_EXPLICIT=1 ;;
        --cut=*)     DO_CUT=1; CUT_EXPLICIT=1; CUT_VERSION="${arg#--cut=}" ;;
        --status)    DO_STATUS=1; DO_CUT=0 ;;
        --dry-run|-n) DRY_RUN=1; DO_CUT=0 ;;
        --yes|-y|--no-prompt) ASSUME_YES=1 ;;
        --help|-h)   usage; exit 0 ;;
        -*)          echo "ERROR: unknown option '$arg' (see --help)" >&2; exit 2 ;;
        *)           E2E_ARGS+=("$arg") ;;
    esac
done
[ "${#E2E_ARGS[@]}" -gt 0 ] || E2E_ARGS=(test/e2e)

if [ -n "$RELEASE_TAG" ] && [ "$CUT_EXPLICIT" = 1 ]; then
    echo "ERROR: --cut and --release are two ways to do the same thing; pick one." >&2
    echo "       --cut is the one you want unless you know why you don't." >&2
    exit 2
fi

if [ "$DRY_RUN" = 1 ] && [ "$CUT_EXPLICIT" = 1 ]; then
    echo "ERROR: --dry-run and --cut are opposites; pick one." >&2
    echo "       --dry-run deploys and releases nothing. --cut releases." >&2
    exit 2
fi

if [ "$DRY_RUN" = 1 ] && [ -n "$RELEASE_TAG" ]; then
    echo "ERROR: --dry-run and --release are opposites; pick one." >&2
    exit 2
fi

# Naming e2e tests means you are smoke-testing, not releasing. Refuse rather
# than guess: `deploy.sh test/e2e/test_tabs.py` used to be a deploy, and now the
# default is a release — silently publishing because someone passed a test path
# would be the worst possible reading of it.
if [ "${#E2E_ARGS[@]}" -gt 0 ] && [ "${E2E_ARGS[0]}" != "test/e2e" ] && [ "$DRY_RUN" != 1 ]; then
    echo "ERROR: naming e2e tests only makes sense with --dry-run." >&2
    echo "       Did you mean: $0 --dry-run ${E2E_ARGS[*]}" >&2
    exit 2
fi

# ---- helpers for --status and --cut ---------------------------------------

# The newest vX.Y.Z tag on the remote. Asked of origin, not of a local tag list,
# which can be stale or carry a tag that was never pushed.
latest_tag() {
    git -C "$SOURCE_DIR" ls-remote --tags --refs origin 'v*' \
        | sed 's#.*refs/tags/##' \
        | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' \
        | sort -t. -k1,1V -k2,2n -k3,3n \
        | tail -1
}

# vX.Y.Z -> vX.(Y+1).0. Minor only: a patch release is a deliberate choice and
# must be spelled out with --cut=vX.Y.Z, because nothing here can tell a bug fix
# from a feature.
next_minor() {
    local cur="${1#v}" major minor
    major="${cur%%.*}"
    minor="${cur#*.}"; minor="${minor%%.*}"
    printf 'v%s.%s.0' "$major" "$((minor + 1))"
}

# Is <version> settled on origin/main: a CHANGELOG section AND a matching
# pyproject version? Reads blobs straight out of the fetched ref, so it never
# depends on what any working tree currently holds.
version_is_on_main() {
    local ver="$1" ver_re pyver
    ver_re="$(printf '%s' "$ver" | sed 's/\./\\./g')"
    git -C "$SOURCE_DIR" show "origin/main:CHANGELOG.md" 2>/dev/null \
        | grep -qE "^## \[${ver_re}\]" || return 1
    pyver="$(git -C "$SOURCE_DIR" show "origin/main:pyproject.toml" 2>/dev/null \
             | sed -nE 's/^version = "([^"]+)"/\1/p' | head -1)"
    [ "$pyver" = "$ver" ]
}

# Is <sha> indistinguishable from a prep commit a previous run of THIS script
# made for <version>? Used only to decide whether overwriting a branch is safe,
# never to decide whether to trust and adopt it — see the comment at the push.
# Deliberately total: one commit off its merge-base, that exact subject, and
# exactly the three files the prep is allowed to touch. Anything else, including
# a human's extra commit, fails and the caller stops.
prep_branch_is_ours() {
    local sha="$1" version="$2" base files
    base="$(git -C "$SOURCE_DIR" merge-base "$sha" origin/main 2>/dev/null)" || return 1
    [ "$(git -C "$SOURCE_DIR" rev-list --count "$base..$sha")" = 1 ] || return 1
    [ "$(git -C "$SOURCE_DIR" log -1 --format=%s "$sha")" = "release: cut $version" ] || return 1
    files="$(git -C "$SOURCE_DIR" diff --name-only "$base" "$sha" | sort | tr '\n' ' ')"
    [ "$files" = "CHANGELOG.md pyproject.toml uv.lock " ]
}

# The prep PR for <branch> as "<number> <state>", or nothing at all when there
# is none. Its own function so it can be tested with `gh` stubbed — the bug it
# exists to prevent shipped once already.
#
# `// empty` is the load-bearing part. On an empty list `.[0]` is null, and
# interpolating null yields the literal string "null null" — which is neither
# empty nor "null", so a caller testing for those treats a non-existent PR as one
# numbered "null". That is exactly what happened on the first real --cut run: the
# script went on to wait for #null's checks, `gh pr checks null` answered "no
# pull requests found" (not its rc 8 for pending), and the run died reporting
# that the prep PR's checks had failed, having created nothing.
prep_pr_state() {
    local branch="$1" raw num
    raw="$(gh pr list --head "$branch" --state all -L 1 \
             --json number,state --jq '.[0] // empty | "\(.number) \(.state)"' 2>/dev/null || true)"
    num="${raw% *}"
    # Never carry a non-numeric number forward, whatever shape a future gh or jq
    # returns. "No PR" is recoverable; "a PR whose checks failed" stops a release.
    case "$num" in
        ''|*[!0-9]*) return 0 ;;
    esac
    printf '%s' "$raw"
}

# Open the prep PR for <branch> and echo its number, or nothing.
#
# `gh pr create` has NO --json/--jq flag: it prints the new PR's URL on stdout,
# so the number comes out of the URL. Passing --json made it fail with "unknown
# flag", and because stderr was sent to /dev/null the run reported only "could
# not find its PR" — having pushed the branch and created nothing. Both halves of
# that were bugs: the wrong flag, and hiding the message that said so. gh's
# output is now logged whenever it fails.
create_prep_pr() {
    local branch="$1" version="$2" out=""
    local body
    body="Cuts **$version**: version bump, lockfile, and the \`[Unreleased]\` section dated and closed off.

Opened by \`$SELF\`. Merging this is the go-ahead: the same command then deploys, runs the full e2e and only on green tags $version and publishes the Release."
    # Run from the prep worktree so gh resolves the repo without being told.
    if ! out="$(cd "$PREP_WT" && gh pr create --base main --head "$branch" \
                    --title "release: cut $version" --body "$body" 2>&1)"; then
        log "gh pr create failed: $out"
    fi
    printf '%s\n' "$out" | sed -nE 's#.*/pull/([0-9]+).*#\1#p' | tail -1
}

# Remove the temp prep worktree and its local branch. Idempotent, and a no-op
# when there is nothing to clean up, so it is called on EVERY --cut path --
# including the one where the version is already settled on main and the prep
# phase is skipped, which is how a leftover worktree from a failed earlier run
# used to survive every subsequent release.
#
# It must run BEFORE the merge, never after. While this worktree holds
# release/vX.Y.Z checked out, the local branch cannot be deleted; the release
# checkout is a worktree of the same repository, so the merge's own
# --delete-branch trips over it and exits non-zero. Nothing after the prep PR
# exists reads this worktree: the branch is on origin and every later step reads
# origin/main.
remove_prep_worktree() {
    local wt="${1:-}" branch="${2:-}"
    [ -n "$wt" ] || return 0
    if [ -d "$wt" ]; then
        log "Removing the prep worktree at $wt"
        git -C "$SOURCE_DIR" worktree remove --force "$wt" 2>/dev/null \
            || rm -rf "$wt"
    fi
    git -C "$SOURCE_DIR" worktree prune
    # -D, not -d: a squash merge means git does not see the branch as merged.
    if [ -n "$branch" ]; then
        git -C "$SOURCE_DIR" branch -D "$branch" 2>/dev/null || true
    fi
    return 0
}

# Land the prep PR, and decide what happened by asking GitHub rather than by
# trusting an exit code.
#
# The merge command exits non-zero if ANY part of it fails, including the purely
# local branch delete it does last. On the v1.13.0 cut the squash merge
# SUCCEEDED, that local delete then failed (a leftover prep worktree held
# release/v1.13.0), and the script reported "could not merge" about a PR that
# was already on main -- turning a landed release into what looked like a dead
# run. A non-zero exit here means "something went wrong", not "the merge did not
# happen", and the difference is observable: ask.
#
# So on a non-zero exit, read the PR's real state with prep_pr_state (the tested
# reader, rather than a second gh pr list) and only die when it genuinely did
# not merge. gh's own output is logged either way -- a cleanup complaint is
# worth seeing even when it is benign.
merge_prep_pr() {
    local prep_num="$1" branch="$2" out="" rc=0 state=""
    out="$(gh pr merge "$prep_num" --squash --delete-branch --admin 2>&1)" || rc=$?
    if [ -n "$out" ]; then
        printf '%s\n' "$out"
    fi
    if [ "$rc" = 0 ]; then
        return 0
    fi
    state="$(prep_pr_state "$branch")"
    state="${state#* }"
    if [ "$state" = "MERGED" ]; then
        log "merge of #$prep_num exited $rc, but GitHub reports it MERGED — the merge
     landed and only the cleanup complained; continuing. gh said: $out"
        return 0
    fi
    die "could not merge #$prep_num — GitHub reports it as ${state:-unknown}, so the merge
did NOT happen (exit $rc). Merge it yourself, then re-run to resume. gh said: $out"
}

# The menu, printed at the start and the end of every run so the next step is
# always on screen and never has to be remembered.
commands_help() {
    # Unquoted heredoc: $SELF is the name this was invoked as, so the examples are
    # copy-pasteable whether that was ./release_new_version.sh or deploy.sh.
    cat <<MENU
  $SELF                     cut the next minor release (this is the default)
  $SELF --cut=vX.Y.Z        cut an exact version, e.g. a patch
  $SELF -y                  cut without the confirmation prompt
  $SELF --status            read-only: where everything stands
  $SELF --dry-run           deploy + e2e only; releases nothing
MENU
}

opening_banner() {
    local mode="$1"
    printf '\n==> %s\n\n' "$mode"
    echo "Other ways to run this:"
    commands_help
    printf '\n'
}

# What happened, and what to do next. Called on every path that ends a run, so
# the last thing on screen is always an instruction.
final_report() {
    local outcome="$1" nextstep="$2"
    printf '\n========================================================\n'
    printf '  %s\n' "$outcome"
    printf '========================================================\n'
    printf '  NEXT: %s\n\n' "$nextstep"
    echo "  Commands:"
    commands_help
    printf '\n'
}

# Ask once, before anything is created or pushed. Refuses rather than proceeding
# when there is no terminal to ask: an unattended run must not publish a release
# just because nobody was there to say no.
confirm_cut() {
    local version="$1"
    if [ "$ASSUME_YES" = 1 ]; then
        log "Cutting $version (-y given, not asking)"
        return 0
    fi
    if [ ! -t 0 ]; then
        echo "ERROR: about to cut $version, but stdin is not a terminal so I cannot ask." >&2
        echo "       Pass -y to confirm up front, or run it interactively." >&2
        exit 2
    fi
    printf '\n'
    printf '  About to cut and publish %s\n' "$version"
    printf '    - open and merge the version-bump PR on origin/main\n'
    printf '    - deploy it to %s and run the full e2e\n' "$SERVICE"
    printf '    - tag %s and publish the GitHub release (not undoable)\n' "$version"
    printf '\n'
    printf '  Cut %s? [y/N] ' "$version"
    local reply
    read -r reply
    case "$reply" in
        y|Y|yes|YES) : ;;
        *) echo "Nothing done."; exit 0 ;;
    esac
}

if [ "$DO_CUT" = 1 ]; then
    opening_banner "RELEASE: cutting ${CUT_VERSION:-the next minor version}"
elif [ "$DRY_RUN" = 1 ]; then
    opening_banner "DRY RUN: deploy + e2e only. Nothing will be released."
elif [ -n "$RELEASE_TAG" ]; then
    opening_banner "RELEASE (low level): deploy and tag $RELEASE_TAG, no prep PR"
fi

if [ "$DO_STATUS" = 1 ]; then
    git -C "$SOURCE_DIR" fetch --quiet origin main --tags
    tag="$(latest_tag)"
    log "Release status"
    printf 'origin/main      %s  %s\n' \
        "$(git -C "$SOURCE_DIR" rev-parse --short origin/main)" \
        "$(git -C "$SOURCE_DIR" log -1 --format=%s origin/main | cut -c1-60)"
    printf 'latest tag       %s\n' "${tag:-(none)}"
    printf 'pyproject (main) %s\n' \
        "$(git -C "$SOURCE_DIR" show origin/main:pyproject.toml \
           | sed -nE 's/^version = "([^"]+)"/\1/p' | head -1)"
    printf 'next --cut would be  %s\n' "$(next_minor "${tag:-v0.0.0}")"
    printf 'release checkout %s  on %s%s\n' \
        "$(git -C "$RELEASE_DIR" rev-parse --short HEAD)" \
        "$(git -C "$RELEASE_DIR" rev-parse --abbrev-ref HEAD)" \
        "$([ -n "$(git -C "$RELEASE_DIR" status --porcelain --untracked-files=no)" ] \
           && echo '  (LOCAL TRACKED CHANGES — a deploy would refuse)' || echo '')"
    printf 'service          %s\n' "$(systemctl --user is-active "$SERVICE" 2>&1)"
    log "Unreleased notes on origin/main"
    git -C "$SOURCE_DIR" show origin/main:CHANGELOG.md \
        | awk '/^## \[Unreleased\]/{f=1;next} /^## \[/{f=0} f' | sed '/^$/d' | head -40
    prep_branch="release/$(next_minor "${tag:-v0.0.0}")"
    if gh pr list --head "$prep_branch" --state all -L 1 --json number,state \
         --jq '.[] | "prep PR #\(.number) is \(.state)"' 2>/dev/null | grep . ; then
        :
    else
        echo "no prep PR for $prep_branch"
    fi
    exit 0
fi

# Set to 1 only after a fully green deploy + e2e (just above the release stage).
# The release stage is guarded on it, so even if a future edit weakened the
# fail-fast (set -e / `|| die`) above, the tag stage can never run after a failure.
deploy_ok=0

# Stages 1-4 as one idempotent step: fast-forward, sync the venv to uv.lock,
# validate the config, restart, health-check. A function because a --cut runs it
# TWICE: once before the prep PR merges, so the local e2e runs while CI runs on
# that PR, and again after it merges to put the bumped version on the service.
# $1 is a label for the log, so the two passes are told apart.
deploy_release_checkout() {
    # ---- 1. fast-forward to origin/$DEPLOY_BRANCH ----------------------------
    local from to
    from="$(git -C "$RELEASE_DIR" rev-parse --short HEAD)"
    log "Fetching + fast-forwarding $RELEASE_DIR to origin/$DEPLOY_BRANCH ($1)"
    git -C "$RELEASE_DIR" fetch --quiet origin "$DEPLOY_BRANCH"
    git -C "$RELEASE_DIR" merge --ff-only "origin/$DEPLOY_BRANCH"
    after="$(git -C "$RELEASE_DIR" rev-parse --short HEAD)"
    to="$after"
    if [ "$from" = "$after" ]; then
        log "Already at origin/$DEPLOY_BRANCH ($after) — no new commits; redeploying anyway"
    else
        log "Advanced $from -> $after"
        git -C "$RELEASE_DIR" --no-pager log --oneline "$from..$after"
    fi

    # ---- 2. sync the release venv to the pulled pyproject deps ----------------
    # The service runs from the source tree, but its venv must carry the declared
    # runtime dependencies. A ff-pull that adds a new one (e.g. publicsuffix2) would
    # otherwise crash-loop the service on import. Like ensure_venv() in
    # setup/onetime_setup.py, this installs the exact set pinned in uv.lock (runtime
    # deps only — no [dev] extras, keeping the production venv lean), so the service
    # runs what CI and the e2e venv test. `uv pip install -e` used to resolve
    # pyproject's ranges instead: it never moved an already-satisfied package to its
    # locked version, and nothing but the `<2` pin kept it off mcp 2.x. --locked
    # fails the deploy here, before the restart, if uv.lock is stale; the sync is
    # exact, so packages the lock doesn't list are removed. Runs BEFORE
    # config-validate/restart so both execute against the synced venv.
    log "Syncing release venv to uv.lock runtime deps (uv sync --locked)"
    UV_PROJECT_ENVIRONMENT="${VENV_PY%/bin/python}" uv sync --quiet --locked --project "$RELEASE_DIR"

    # ---- 3. validate the config against the just-pulled code ------------------
    log "Validating $CONFIG under the release venv"
    "$VENV_PY" - "$CONFIG" <<'PY'
import sys
from browden.configs.loader import load_runtime_configuration
load_runtime_configuration(sys.argv[1])
print("config loads OK")
PY

    # ---- 4. restart + health check -------------------------------------------
    log "Restarting $SERVICE"
    systemctl --user restart "$SERVICE"

    log "Waiting for $SERVICE to listen on 127.0.0.1:$PORT"
    for _ in $(seq 1 20); do
        if ss -ltn "sport = :$PORT" 2>/dev/null | grep -q LISTEN; then break; fi
        sleep 0.5
    done
    systemctl --user is-active --quiet "$SERVICE" \
        || { journalctl --user -u "$SERVICE" -n 30 --no-pager; die "$SERVICE is not active after restart"; }
    ss -ltn "sport = :$PORT" 2>/dev/null | grep -q LISTEN \
        || { journalctl --user -u "$SERVICE" -n 30 --no-pager; die "$SERVICE is not listening on $PORT"; }
    log "$SERVICE is active and listening on $PORT (now running $to)"

}

# ---- 0. preflight ---------------------------------------------------------
log "Preflight"
[ -d "$RELEASE_DIR" ] || die "release checkout dir not found: $RELEASE_DIR"
# .git is a *file* in a git worktree, so ask git rather than test for a dir.
git -C "$RELEASE_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    || die "not a git checkout: $RELEASE_DIR"
[ -x "$VENV_PY" ]          || die "release venv python missing: $VENV_PY"
[ -f "$CONFIG" ]           || die "allowlist config missing: $CONFIG"
command -v systemctl >/dev/null || die "systemctl not found"
command -v ss >/dev/null        || die "ss (iproute2) not found"
command -v uv >/dev/null        || die "uv not found (needed to build the e2e venv)"
[ -n "$PORT" ] \
    || die "could not determine $SERVICE port (no MCP_PORT in its unit Environment) — set BROWDEN_PORT"

# When cutting a release, verify gh is present + authenticated NOW — at the start,
# not after a ~7-minute deploy + e2e — so an auth problem fails in seconds instead
# of wasting the whole run only to die at the tag step.
if [ -n "$RELEASE_TAG" ] || [ "$DO_CUT" = 1 ]; then
    command -v gh >/dev/null || die "gh CLI not found (needed to cut/watch the release)"
    [ -d "$SOURCE_DIR" ] || die "source checkout not found: $SOURCE_DIR (set BROWDEN_SOURCE_DIR)"
    command -v timeout >/dev/null || die "timeout (coreutils) not found (needed to bound the release watch)"
    gh auth status >/dev/null 2>&1 || die "gh is not authenticated — run 'gh auth login'"
fi

branch="$(git -C "$RELEASE_DIR" rev-parse --abbrev-ref HEAD)"
[ "$branch" = "$DEPLOY_BRANCH" ] \
    || die "release checkout is on '$branch', not '$DEPLOY_BRANCH' (BROWDEN_DEPLOY_BRANCH) — refusing to deploy"

# Refuse to deploy on top of local *tracked* edits (they'd block the ff-pull).
[ -z "$(git -C "$RELEASE_DIR" status --porcelain --untracked-files=no)" ] \
    || die "release tree has local tracked changes — refusing to deploy. Inspect: git -C '$RELEASE_DIR' status"

before="$(git -C "$RELEASE_DIR" rev-parse --short HEAD)"

# ---- 0b. --cut: get the version settled on main, resumably ----------------
# Re-derives the phase from git and gh on every run, so an interrupted release is
# resumed by repeating the same command. There is no state file on purpose: one
# would be a second source of truth, and the first thing to go stale.
PREP_PENDING=0
PREP_NUM=""
PREP_STATE=""
if [ "$DO_CUT" = 1 ]; then
    git -C "$SOURCE_DIR" fetch --quiet origin main --tags

    if [ -z "$CUT_VERSION" ]; then
        prev="$(latest_tag)"
        [ -n "$prev" ] || die "no vX.Y.Z tag on origin to bump from — pass --cut=vX.Y.Z"
        CUT_VERSION="$(next_minor "$prev")"
        log "Latest tag is $prev; cutting the next minor: $CUT_VERSION"
    fi
    case "$CUT_VERSION" in
        v[0-9]*.[0-9]*.[0-9]*) : ;;
        *) die "--cut expects a vX.Y.Z tag, got '$CUT_VERSION'" ;;
    esac
    VER="${CUT_VERSION#v}"
    PREP_BRANCH="release/$CUT_VERSION"
    PREP_WT="$SOURCE_DIR/.git/browden-release-prep-$VER"

    # Refuse a version that is already released, before doing any work for it.
    if git -C "$SOURCE_DIR" ls-remote --exit-code --tags origin "$CUT_VERSION" >/dev/null 2>&1; then
        die "$CUT_VERSION is already tagged on origin — nothing to cut (bump the version, or remove the stale tag)"
    fi

    confirm_cut "$CUT_VERSION"

    if version_is_on_main "$CUT_VERSION"; then
        log "$CUT_VERSION is already settled on origin/main (CHANGELOG + pyproject) — going straight to the deploy"
        RELEASE_TAG="$CUT_VERSION"
    else
        prep_pr="$(prep_pr_state "$PREP_BRANCH")"
        prep_num="${prep_pr% *}"
        prep_state="${prep_pr#* }"

        if [ -z "$prep_pr" ]; then
            log "No prep PR for $PREP_BRANCH — creating the version bump"
            # A previous run can have pushed this branch and then died before the
            # PR existed (a `gh` failure, a lost connection, a ^C). Probe for it,
            # but do NOT adopt it: the branch cannot tell us the one thing that
            # matters, which is whether its release notes are still complete.
            # close_unreleased.py ran against origin/main's CHANGELOG as it was
            # THEN; if main has gained [Unreleased] entries since, an adopted
            # branch silently ships notes that are missing them, and every
            # content check still passes. So always rebuild from today's main and
            # use the probe only to decide whether overwriting is safe.
            remote_sha="$(git -C "$SOURCE_DIR" ls-remote --exit-code --heads origin "$PREP_BRANCH" \
                            2>/dev/null | cut -f1 || true)"
            if [ -n "$remote_sha" ]; then
                log "Branch $PREP_BRANCH already exists on origin at ${remote_sha:0:9} (no PR) — rebuilding to compare"
                git -C "$SOURCE_DIR" fetch --quiet origin "refs/heads/$PREP_BRANCH" \
                    || die "could not fetch the existing $PREP_BRANCH to compare against"
            fi

            # A worktree of its own: the release checkout must stay clean on main
            # for the deploy, and the source checkout may be mid-edit by a human.
            rm -rf "$PREP_WT"
            git -C "$SOURCE_DIR" worktree prune
            git -C "$SOURCE_DIR" branch -D "$PREP_BRANCH" 2>/dev/null || true
            git -C "$SOURCE_DIR" worktree add -q -b "$PREP_BRANCH" "$PREP_WT" origin/main \
                || die "could not create the prep worktree at $PREP_WT"

            # pyproject version, then relock: uv.lock pins the project's own
            # version and CI runs `uv sync --locked`, so a bump without a relock
            # fails CI on the prep PR itself. --offline: no network needed, and
            # nothing should resolve to a newer dependency as a side effect.
            sed -i -E "0,/^version = \"[^\"]+\"/s//version = \"$VER\"/" "$PREP_WT/pyproject.toml"
            grep -q "^version = \"$VER\"$" "$PREP_WT/pyproject.toml" \
                || die "failed to set the pyproject version to $VER"
            (cd "$PREP_WT" && uv lock --offline --quiet) || die "uv lock --offline failed"

            # Close off [Unreleased]: move its notes under a dated heading, leave
            # an empty [Unreleased], and re-point the compare links. Its own file
            # (and unit-tested) because it edits the release notes, which is the
            # one part of a release nobody can check after the fact.
            python3 "$SCRIPT_DIR/close_unreleased.py" "$PREP_WT/CHANGELOG.md" "$VER" \
                || die "CHANGELOG rewrite failed — fix CHANGELOG.md on main and re-run"

            git -C "$PREP_WT" add pyproject.toml uv.lock CHANGELOG.md
            git -C "$PREP_WT" commit -q -m "release: cut $CUT_VERSION" \
                || die "nothing to commit for $CUT_VERSION — is it already prepared?"
            # Three outcomes, and the force-push is only ever reached because we
            # are inside the "no PR" branch: the PR probe above asked --state all,
            # so nobody can be reviewing this branch or pushing fixes to it. The
            # shape check is what keeps that honest — it turns "silently destroy
            # someone's commit" into "stop and say which branch to look at".
            if [ -z "$remote_sha" ]; then
                git -C "$PREP_WT" push -q -u origin "$PREP_BRANCH" \
                    || die "could not push $PREP_BRANCH"
            elif [ "$(git -C "$SOURCE_DIR" rev-parse "$remote_sha^{tree}")" \
                   = "$(git -C "$PREP_WT" rev-parse 'HEAD^{tree}')" ]; then
                # Byte-for-byte what we just built, so the push would be a no-op
                # on content. Leave the remote commit alone and just open its PR.
                # The local branch stays diverged by one commit (same tree, later
                # timestamp); it is deleted after the merge either way.
                log "origin/$PREP_BRANCH is already identical to the rebuilt prep — reusing it"
            elif prep_branch_is_ours "$remote_sha" "$CUT_VERSION"; then
                log "origin/$PREP_BRANCH is a stale prep from an earlier run — replacing it"
                git -C "$PREP_WT" push -q --force-with-lease="refs/heads/$PREP_BRANCH:$remote_sha" \
                        -u origin "$PREP_BRANCH" \
                    || die "could not replace $PREP_BRANCH (did it change under us? re-run)"
            else
                die "origin/$PREP_BRANCH exists, has no PR, and is not a prep commit this script made —
refusing to touch it. Inspect it (git log origin/$PREP_BRANCH), then either open its PR by hand
or delete it (git push origin --delete $PREP_BRANCH) and re-run."
            fi
            prep_num="$(create_prep_pr "$PREP_BRANCH" "$CUT_VERSION")"
            if [ -z "$prep_num" ]; then
                # The create did not tell us a number. Ask, rather than assume it
                # failed: the PR may well exist (this is how the branch-pushed-
                # without-a-PR state arises, and prep_pr_state is the tested way
                # to read it).
                fallback="$(prep_pr_state "$PREP_BRANCH")"
                prep_num="${fallback% *}"
            fi
            [ -n "$prep_num" ] || die "pushed $PREP_BRANCH but could not open or find its PR.
Open it by hand against main, then re-run to resume — or delete the branch
(git push origin --delete $PREP_BRANCH) and re-run to start the prep again."
            log "Prep PR #$prep_num opened for $CUT_VERSION"
            prep_state="OPEN"
        else
            log "Prep PR #$prep_num for $CUT_VERSION is $prep_state"
        fi

        if [ "$prep_state" = "CLOSED" ]; then
            die "prep PR #$prep_num was closed without merging — reopen it, or delete branch $PREP_BRANCH and re-run"
        fi

        # Stop here on purpose; the merge happens in stage 5c.
        #
        # CI is now running on the prep PR, on GitHub's side. The local deploy +
        # e2e below takes about as long and tests a DIFFERENT thing: this host's
        # real service, which CI structurally cannot see. Waiting for CI first
        # serializes two ~20 minute waits that have no reason to be ordered, so
        # they run concurrently and stage 5c lands the PR once BOTH are green.
        # The concurrency is free -- CI runs on GitHub whether or not this script
        # is blocked on it -- so there are no background jobs here, only an order.
        #
        # Deploying before the merge is sound because the prep commit changes
        # only pyproject.toml, uv.lock and CHANGELOG.md: no functional code. The
        # e2e therefore exercises the same code that is about to be tagged.
        PREP_PENDING=1
        PREP_NUM="$prep_num"
        PREP_STATE="$prep_state"
        if [ "$prep_state" = "MERGED" ]; then
            log "Prep PR #$prep_num is already merged — settling it after the local checks"
        else
            log "Prep PR #$prep_num is open and its CI is running now — starting the local deploy + e2e alongside it"
        fi
    fi

    # Outside both branches on purpose: whichever way this stage went, the prep
    # worktree has done its job once the PR exists on origin, and a leftover one
    # from an earlier failed run must not survive into the merge below. The
    # "already settled on main" branch skips the whole prep phase, so a cleanup
    # inside stage 5c (which that branch also skips) would never run for it --
    # exactly how .git/browden-release-prep-1.13.0 outlived its release.
    remove_prep_worktree "$PREP_WT" "$PREP_BRANCH"
fi

# ---- 1-4. deploy the release checkout ------------------------------------
# On a --cut this runs while the prep PR's CI runs. See stage 5c.
deploy_release_checkout "pre-merge"
# ---- 5. post-deploy e2e smoke test ---------------------------------------
# The live service venv is runtime-only (no test deps), so run e2e from a
# dedicated venv into which the release tree is installed EDITABLE — pytest
# therefore exercises the just-deployed source, and the production venv is never
# mutated. The harness spawns its OWN isolated Chrome/profile
# (XDG_CACHE_HOME under a tmpdir), so it never touches the live service's profile.
# BROWDEN_HEADLESS=1 is exported in the real env because the subprocess-spawning
# harness tests don't inherit conftest's monkeypatched value.

# The run writes a lot of throwaway state to the temp dir: pytest's per-test
# tmp_path dirs (each holding a Chrome profile) and Chrome's own
# com.google.Chrome.* / .org.chromium.* scratch dirs, which a killed Chrome
# leaks. /tmp shares the root filesystem here, so repeated runs can fill the
# disk. Every child (pytest, the harness's server, Chrome) honors TMPDIR, so the
# run gets a private one: removed on a green run, kept on a red one for its logs
# (mcp_server.log per test) until the next run sweeps it. The live service's
# Chrome never sees this TMPDIR.
E2E_TMP_ROOT="${TMPDIR:-/tmp}"
rm -rf "$E2E_TMP_ROOT"/browden-e2e.*
E2E_TMP="$(mktemp -d "$E2E_TMP_ROOT/browden-e2e.XXXXXX")"

# The e2e venv lives in that private dir too, so it shares its lifetime: gone
# after a green run, kept alongside the logs after a red one. uv builds it from
# its package cache, so a fresh venv per run costs seconds, not a download.
# BROWDEN_E2E_VENV opts into a persistent venv at a path of your choosing; the
# script reuses it and never removes it.
#
# It is built from uv.lock (`uv sync --locked`, as CI does), not by resolving
# pyproject afresh: a fresh resolve takes the newest release of every
# dependency, so the e2e would test a set nothing else runs — which is how an
# mcp 2.x release broke the v1.3.0 e2e at collection. --locked also fails the
# run if uv.lock is out of date with pyproject.
E2E_VENV="${BROWDEN_E2E_VENV:-$E2E_TMP/venv}"
log "Preparing e2e venv ($E2E_VENV): release tree + dev extras, from uv.lock"
UV_PROJECT_ENVIRONMENT="$E2E_VENV" uv sync --quiet --locked --extra dev --project "$RELEASE_DIR"

log "Running e2e (headless) from $RELEASE_DIR: ${E2E_ARGS[*]}"
cd "$RELEASE_DIR"
TMPDIR="$E2E_TMP" BROWDEN_HEADLESS=1 "$E2E_VENV/bin/python" -m pytest "${E2E_ARGS[@]}" -q \
    || die "e2e FAILED — the new code is LIVE but did not pass e2e. Investigate or roll back to $before. Run artifacts kept in $E2E_TMP."

# ---- 5b. latency budgets, on THIS machine --------------------------------
# The budget test is part of test/e2e, so stage 5 already ran it — but with -q,
# so its numbers are printed only on failure. Run it once more with -s to put
# the per-call timings in the deploy log of every deploy, green or not: that is
# the record that shows a slow regression arriving before it crosses a budget.
#
# It also catches what CI structurally cannot. The known latency faults are
# properties of the HOST, not of the code: Chrome's secret-portal activation
# timeout (#182) needs a session bus with a portal that will not start, and a
# GitHub runner has no session bus at all, so the test is green there whether the
# fault is present or not. Running it here, on the machine actually being
# deployed to, is the only place that check means anything.
#
# BROWDEN_SKIP_LATENCY=1 skips the gate: a deploy must never be unblockable
# because of a host problem the operator already knows about.
LATENCY_TEST="test/e2e/test_navigate_latency_budget.py"
if [ "${BROWDEN_SKIP_LATENCY:-0}" = 1 ]; then
    log "Latency budgets SKIPPED (BROWDEN_SKIP_LATENCY=1)"
elif [ -f "$RELEASE_DIR/$LATENCY_TEST" ]; then
    log "Checking latency budgets on this host"
    TMPDIR="$E2E_TMP" BROWDEN_HEADLESS=1 "$E2E_VENV/bin/python" -m pytest "$LATENCY_TEST" -q -s \
        || die "latency budgets FAILED — the new code is LIVE but a call is far slower than budget on THIS host. The failure names the likely cause; see issue #182 for the portal case. Roll back to $before, or re-run with BROWDEN_SKIP_LATENCY=1 once you have accepted it. Artifacts kept in $E2E_TMP."
else
    log "Latency budgets skipped ($LATENCY_TEST not in this tree)"
fi

rm -rf "$E2E_TMP"

log "DEPLOY OK — $SERVICE live at $after, e2e green."
deploy_ok=1   # deploy + e2e passed; the release stage may now proceed

# ---- 5c. --cut: land the prep PR, now the local checks are green ---------
# Both halves must be green to pass this stage: CI on the prep PR (it has been
# running since stage 0b) and the local deploy + e2e + latency above. Nothing has
# been tagged yet, so every exit from here is recoverable by re-running.
if [ "$PREP_PENDING" = 1 ]; then
    prep_num="$PREP_NUM"
    prep_state="$PREP_STATE"
    merged_now=0

    if [ "$prep_state" != "MERGED" ]; then
        log "Local checks are green — now waiting up to ${CI_TIMEOUT}s for #$prep_num's checks"
        deadline=$(( $(date +%s) + CI_TIMEOUT ))
        while :; do
            # `gh pr checks` exits 0 all-pass, 8 still-pending, 1 some-failed.
            # Verified against a live PR: a pending check really does give 8.
            checks_rc=0
            checks_out="$(gh pr checks "$prep_num" 2>&1)" || checks_rc=$?
            case "$checks_rc" in
                0) log "Checks green on #$prep_num"; break ;;
                8) : ;;
                *) printf '%s\n' "$checks_out"
                   die "checks failed on prep PR #$prep_num — fix them and re-run (nothing has been tagged)" ;;
            esac
            [ "$(date +%s)" -lt "$deadline" ] || {
                printf '%s\n' "$checks_out"
                log "Checks still running on #$prep_num after ${CI_TIMEOUT}s — nothing is wrong."
                final_report \
                    "NOT FINISHED — the prep PR's checks are still running (exit 75)" \
                    "re-run to resume: $SELF --cut=$CUT_VERSION -y
     The prep PR stays open and its CI will have finished by then. Note the
     re-run repeats the local deploy + e2e, so allow for that time again."
                exit 75   # EX_TEMPFAIL: not finished, nothing broken
            }
            sleep 20
        done

        # --admin, deliberately. The ruleset on main requires one approving
        # review AND a code-owner review, and the prep PR's author is whoever
        # ran this script -- GitHub does not let an author approve their own PR,
        # so an unattended cut could never satisfy it. The repository's admin
        # role is already a bypass actor for pull requests, so this is the
        # sanctioned bypass rather than a hole punched through one.
        #
        # It does mean the checks loop above is now the ONLY thing keeping a red
        # prep PR from merging, because --admin bypasses required status checks
        # too. Do not move the merge above that loop, and do not make a failed
        # check non-fatal there.
        #
        # The teardown comes FIRST: the merge's --delete-branch cannot delete
        # the local release/vX.Y.Z while the prep worktree holds it, and it
        # exits non-zero when it cannot. Stage 0b already removed it; this
        # second, idempotent call is what keeps the ordering invariant local to
        # the merge, where a future edit can see it.
        remove_prep_worktree "$PREP_WT" "$PREP_BRANCH"
        log "Merging prep PR #$prep_num (squash, admin override)"
        merged_now=1
        merge_prep_pr "$prep_num" "$PREP_BRANCH"
        git -C "$SOURCE_DIR" fetch --quiet origin main
    fi

    version_is_on_main "$CUT_VERSION" \
        || die "$CUT_VERSION still is not settled on origin/main after the prep merged — refusing to tag (check CHANGELOG.md and pyproject.toml on main)"
    log "$CUT_VERSION is settled on origin/main"

    # Put the bumped version on the service. The e2e above ran against the same
    # functional code (the prep commit carries only version metadata), so this
    # second pass is gated on the health check, not on another 22-minute suite.
    #
    # Only when there is something to deploy. On a resumed run the prep was
    # already merged before this run started, so the pre-merge pass above
    # deployed it and a second pass would restart the service -- killing every
    # live Chrome on the profile -- to arrive at the commit it is already on.
    git -C "$RELEASE_DIR" fetch --quiet origin "$DEPLOY_BRANCH"
    if [ "$merged_now" = 1 ] \
       || [ "$(git -C "$RELEASE_DIR" rev-parse HEAD)" \
            != "$(git -C "$RELEASE_DIR" rev-parse "origin/$DEPLOY_BRANCH")" ]; then
        deploy_release_checkout "post-merge"
    else
        log "Release checkout is already at origin/$DEPLOY_BRANCH ($after) with $CUT_VERSION settled — skipping a second restart"
    fi

    RELEASE_TAG="$CUT_VERSION"
fi

# ---- 6. cut a GitHub release (ONLY with --release=<tag>) -------------------
# Reached only after a fully green deploy + e2e above (guarded on $deploy_ok, and
# on set -e / `|| die` before it). Every check here is fail-closed: on any failure
# we die BEFORE creating the tag, so a bad release never gets pushed. cwd is
# $RELEASE_DIR (the e2e step cd'd here), so git/gh act on the browden repo.
# gh presence + auth were already verified in preflight (fail-fast, no wasted run).
if [ -n "$RELEASE_TAG" ] && [ "$deploy_ok" = 1 ]; then
    log "Release: verifying preconditions for $RELEASE_TAG"
    ver="${RELEASE_TAG#v}"
    ver_re="$(printf '%s' "$ver" | sed 's/\./\\./g')"

    # We tag the commit that was just deployed and e2e-tested (HEAD), and it must be
    # on main — the same ancestry check the release workflow makes. Not "HEAD is
    # main's tip": anything merged during the e2e would fail that check, and tagging
    # main's new tip instead would release code the e2e never ran.
    git -C "$RELEASE_DIR" fetch --quiet origin main
    head_sha="$(git -C "$RELEASE_DIR" rev-parse HEAD)"
    git -C "$RELEASE_DIR" merge-base --is-ancestor "$head_sha" origin/main \
        || die "release tree HEAD ($head_sha) is not on origin/main — refusing to tag"

    # The tag's version MUST be described in the changelog and match pyproject, on
    # this very commit (so the release and its notes agree, and the workflow's own
    # version gate will pass).
    grep -qE "^## \[${ver_re}\]" "$RELEASE_DIR/CHANGELOG.md" \
        || die "CHANGELOG.md has no '## [$ver]' section — add it and merge to main before releasing"
    pyver="$(sed -nE 's/^version = "([^"]+)"/\1/p' "$RELEASE_DIR/pyproject.toml" | head -1)"
    [ "$pyver" = "$ver" ] || die "pyproject version ($pyver) != release version ($ver)"

    # Refuse to clobber an existing tag.
    if git -C "$RELEASE_DIR" rev-parse -q --verify "refs/tags/$RELEASE_TAG" >/dev/null 2>&1 \
       || git -C "$RELEASE_DIR" ls-remote --exit-code --tags origin "$RELEASE_TAG" >/dev/null 2>&1; then
        die "tag $RELEASE_TAG already exists (local or remote) — bump the version or remove the stale tag"
    fi

    log "Tagging $RELEASE_TAG at $head_sha and pushing (triggers the release workflow)"
    git -C "$RELEASE_DIR" tag -a "$RELEASE_TAG" -m "$RELEASE_TAG"
    git -C "$RELEASE_DIR" push origin "$RELEASE_TAG"

    log "Waiting for the release workflow run to appear"
    run_id=""
    for _ in $(seq 1 18); do
        run_id="$(gh run list --workflow=release.yml -L 15 \
                    --json databaseId,headBranch \
                    --jq ".[] | select(.headBranch==\"$RELEASE_TAG\") | .databaseId" 2>/dev/null | head -1)"
        [ -n "$run_id" ] && break
        sleep 5
    done
    [ -n "$run_id" ] || die "release workflow run for $RELEASE_TAG did not appear — check GitHub Actions (the tag IS pushed)"

    # Watch the release job, bounded to 10 minutes. Three outcomes, reported
    # explicitly: succeeded (rc 0), failed (rc from --exit-status), or timed out
    # (timeout's rc 124). The tag is already pushed in every non-success case.
    log "Watching release workflow run $run_id (10-minute timeout)"
    watch_rc=0
    timeout 600 gh run watch "$run_id" --exit-status || watch_rc=$?
    if [ "$watch_rc" -eq 124 ]; then
        die "release workflow did not finish within 10 min for $RELEASE_TAG (timed out) — the tag IS pushed; inspect: gh run view $run_id"
    elif [ "$watch_rc" -ne 0 ]; then
        die "release workflow FAILED for $RELEASE_TAG (watch exit $watch_rc) — inspect: gh run view $run_id --log-failed (the tag is pushed)"
    fi

    # Post-watch: independently confirm the run's RECORDED conclusion is 'success'
    # — not merely that `gh run watch` exited 0 — before declaring the release done.
    # Anything else (failure, cancelled, timed_out, or empty/unknown) is a failure.
    conclusion="$(gh run view "$run_id" --json conclusion --jq '.conclusion' 2>/dev/null || echo "")"
    [ "$conclusion" = "success" ] \
        || die "release workflow run $run_id did not conclude success (got: ${conclusion:-unknown}) for $RELEASE_TAG — the tag is pushed; inspect: gh run view $run_id --log-failed"
    log "Release workflow $run_id concluded: success"

    stable_sha="$(git -C "$RELEASE_DIR" ls-remote origin refs/heads/stable | cut -f1)"
    rel_url="$(gh release view "$RELEASE_TAG" --json url --jq .url 2>/dev/null || echo '(release page)')"
    log "RELEASE OK — $RELEASE_TAG published; stable now $stable_sha; $rel_url"
fi

# ---- what happened, and what to do next -----------------------------------
# The last thing on screen is always an instruction. Reached only on success:
# every failure path goes through `die`, which says its own piece.
if [ -n "$RELEASE_TAG" ] && [ "$deploy_ok" = 1 ]; then
    final_report "RELEASED $RELEASE_TAG" \
        "nothing — it is tagged, published and live. ${rel_url:-}"
elif [ "$DRY_RUN" = 1 ]; then
    final_report "DRY RUN OK — deployed $after and the e2e is green. Nothing released." \
        "run 'deploy.sh' with no arguments to cut the release for real"
else
    final_report "DEPLOY OK — $SERVICE live at $after, e2e green. Nothing released." \
        "run 'deploy.sh' with no arguments to cut a release"
fi
