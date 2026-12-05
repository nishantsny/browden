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


def test_the_merge_comes_after_the_checks_are_green():
    """The invariant --admin makes critical: bypassing required status checks
    means this loop is the last gate before main."""
    loop = at("checks_out=\"$(gh pr checks")
    merge = at("gh pr merge")
    assert loop < merge, "the merge must not precede the checks-green loop"


def test_a_failed_check_is_still_fatal():
    """Not merely logged. With --admin in play, a non-fatal check would let a
    red prep PR merge itself."""
    window = TEXT[at("checks_out=\"$(gh pr checks"):at("gh pr merge")]
    assert 'die "checks failed on prep PR' in window
    assert "exit 75" in window, "the pending-timeout path must still bail out"
