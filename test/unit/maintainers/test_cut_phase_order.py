"""``deploy.sh --cut``: the order of the phases, which is now load-bearing.

Two properties here are not stylistic:

* **The prep PR is opened, then the local checks run, then the PR is merged.**
  CI on the prep PR and the local deploy+e2e test different things (the code vs
  this host's live service) and take about as long, so they are deliberately
  concurrent. Re-serializing them would silently double a release's wall time.
* **``gh pr merge --admin`` sits after the checks-green loop.** ``--admin`` is
  needed because the PR's author cannot approve their own PR, but it bypasses
  required status checks too — so that loop is the only thing left standing
  between a red prep PR and ``main``. If a refactor moves the merge above the
  loop, or makes a failed check non-fatal, a red release merges itself.
* **The prep worktree is torn down before the merge, on every ``--cut`` path.**
  While that worktree holds ``release/vX.Y.Z``, git refuses to delete the local
  branch, so the merge's own ``--delete-branch`` fails and ``gh`` exits non-zero
  for a merge that worked — which is exactly how the v1.13.0 cut reported
  "could not merge" about a PR it had just merged. Teardown after the merge, or
  only inside stage 5c (which the "already settled on main" path skips), brings
  that back. See test_merge_prep_pr.py for the behaviour.

These are asserted against the script text because the merge and tag phases
cannot be executed in a unit test: they would publish a release. A structural
check is weaker than running it, and is the strongest thing available here.
"""
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="deploy.sh is bash-only; it never runs on Windows")

SCRIPT = (Path(__file__).resolve().parents[3]
          / "maintainers" / "github-release" / "release_new_version.sh")
TEXT = SCRIPT.read_text(encoding="utf-8")


def at(needle):
    """Offset of `needle`, asserting it appears exactly once."""
    assert TEXT.count(needle) == 1, f"expected exactly one {needle!r}"
    return TEXT.index(needle)


def extracted(name):
    """One shell function's text, straight out of the script."""
    body = re.search(rf"^{name}\(\) \{{.*?^\}}", TEXT, re.MULTILINE | re.DOTALL)
    assert body, f"{name}() not found in deploy.sh — renamed?"
    return body.group(0)


# -- the deploy is one reusable step, run twice -----------------------------

def test_the_deploy_is_a_function_called_once_per_pass():
    assert TEXT.count("deploy_release_checkout() {") == 1
    calls = re.findall(r'deploy_release_checkout "([a-z-]+)"', TEXT)
    assert calls == ["pre-merge", "post-merge"], calls


def test_the_second_pass_is_guarded_against_a_pointless_restart():
    """A restart kills every live Chrome on the profile. On a resumed run the
    pre-merge pass already deployed the merged main, so a second one would
    restart to reach the commit it is already on."""
    guard = TEXT[at('    if [ "$merged_now" = 1 ] \\'):]
    guard = guard[:guard.index("deploy_release_checkout \"post-merge\"")]
    assert 'rev-parse "origin/$DEPLOY_BRANCH"' in guard


# -- CI and the local checks overlap ----------------------------------------

def test_the_prep_phase_opens_the_pr_and_stops():
    """If a refactor pulls the checks wait back into stage 0b, the two ~20
    minute waits serialize again and a release takes twice as long."""
    prep_phase = TEXT[at("# ---- 0b."):at("# ---- 1-4.")]
    assert "create_prep_pr" in prep_phase
    assert "PREP_PENDING=1" in prep_phase
    assert "gh pr checks" not in prep_phase, "the prep phase must not wait for CI"
    assert "gh pr merge" not in prep_phase, "the prep phase must not merge"


def test_the_local_checks_run_between_opening_and_merging():
    assert at("# ---- 1-4.") < at("# ---- 5. post-deploy e2e") < at("# ---- 5c.")
    assert at("# ---- 5c.") < at("# ---- 6. cut a GitHub release")
    assert at("# ---- 5b. latency") < at("# ---- 5c.")


def test_the_tag_is_only_reachable_after_the_prep_landed():
    """RELEASE_TAG gates stage 6, so it must not be set before 5c on a --cut."""
    landing = TEXT[at("# ---- 5c."):at("# ---- 6. cut a GitHub release")]
    assert 'RELEASE_TAG="$CUT_VERSION"' in landing


# -- --admin, and the loop it makes load-bearing ----------------------------

def test_the_merge_uses_admin_because_an_author_cannot_self_approve():
    merge = re.search(r"gh pr merge [^\n]*", TEXT).group(0)
    assert "--admin" in merge
    assert "--squash" in merge
    assert "--delete-branch" in merge


# The merge itself lives in merge_prep_pr() (it has to read the PR's state back
# from GitHub, which needs `gh` stubbed to test), so the phase order is measured
# at the CALL, not at the definition — a function may be defined anywhere above.
MERGE_CALL = 'merge_prep_pr "$prep_num" "$PREP_BRANCH"'


def test_the_merge_comes_after_the_checks_are_green():
    """The invariant --admin makes critical: bypassing required status checks
    means this loop is the last gate before main."""
    loop = at("checks_out=\"$(gh pr checks")
    assert loop < at(MERGE_CALL), "the merge must not precede the checks-green loop"


def test_a_failed_check_is_still_fatal():
    """Not merely logged. With --admin in play, a non-fatal check would let a
    red prep PR merge itself."""
    window = TEXT[at("checks_out=\"$(gh pr checks"):at(MERGE_CALL)]
    assert 'die "checks failed on prep PR' in window
    assert "exit 75" in window, "the pending-timeout path must still bail out"


def test_the_merge_outcome_is_read_from_github_not_from_an_exit_code():
    """The v1.13.0 cut died on a merge that had succeeded: gh exits non-zero if
    its local branch delete fails. Behaviour is tested in test_merge_prep_pr.py;
    this pins that the script goes through that helper at all."""
    assert TEXT.count("gh pr merge") == 1, "only merge_prep_pr may call it"
    assert "gh pr merge" in extracted("merge_prep_pr")
    assert "prep_pr_state" in extracted("merge_prep_pr")


# -- the prep worktree is torn down BEFORE the merge ------------------------

def test_the_teardown_precedes_the_merge():
    """--delete-branch can never delete the local release branch while the prep
    worktree holds it: git refuses, gh exits non-zero, and the script used to
    read that as a failed merge. Teardown after the merge is the bug."""
    teardown = [m.start() for m in re.finditer(
        r'remove_prep_worktree "\$PREP_WT" "\$PREP_BRANCH"', TEXT)]
    assert teardown, "the prep worktree teardown is gone"
    assert min(teardown) < at(MERGE_CALL)
    landing = TEXT[at("# ---- 5c."):at("# ---- 6. cut a GitHub release")]
    assert "remove_prep_worktree" in landing, "stage 5c must tear down for itself"
    assert (landing.index("remove_prep_worktree")
            < landing.index(MERGE_CALL)), "teardown after the merge is the bug"


def test_a_leftover_worktree_is_cleaned_up_on_every_cut_path():
    """When the version is already settled on main, PREP_PENDING stays 0 and
    stage 5c is skipped entirely — so a cleanup living only there never runs,
    and a worktree left by a failed earlier run survives every later release.
    The prep phase therefore tears down outside both of its branches."""
    prep_phase = TEXT[at("# ---- 0b."):at("# ---- 1-4.")]
    assert "remove_prep_worktree" in prep_phase
    # Outside the if/else on version_is_on_main: at the phase's own indent level.
    assert '\n    remove_prep_worktree "$PREP_WT" "$PREP_BRANCH"\n' in prep_phase


def test_no_unexpanded_placeholder_survived_an_edit():
    """``@@CLEANUP@@`` sat where the teardown belonged, committed and shipped: a
    placeholder from an earlier rewrite that bash parses fine (`bash -n` passes)
    and fails only at runtime, past the merge, on a path no test reached."""
    assert "@@" not in TEXT, "an @@placeholder@@ is left in the script"
