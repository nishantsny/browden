"""``deploy.sh --cut``: landing the prep PR, and cleaning up before it.

The v1.13.0 cut merged and then reported that it had not:

    ==> Merging prep PR #229 (squash, admin override)
    ✓ Squashed and merged pull request #229 (release: cut v1.13.0)
    failed to delete local branch release/v1.13.0: failed to run git: error:
      cannot delete branch 'release/v1.13.0' used by worktree at
      '/home/buddy/projects/browser-guard/.git/browden-release-prep-1.13.0'

    ERROR: could not merge #229 — merge it yourself, then re-run to resume

The merge **succeeded**. ``gh pr merge --squash --delete-branch --admin`` does
three things and exits non-zero if any of them fails; the one that failed was
the purely local branch delete it does last, because the temp prep worktree
still had ``release/v1.13.0`` checked out (the release checkout is a worktree of
the same repository, so it sees that branch). The script read that exit code as
"the merge did not happen", died, and left v1.13.0 merged but untagged.

Two defects, two sets of tests here:

* **the exit code was trusted where the truth is observable** — a non-zero exit
  means "something went wrong", not "nothing happened", so ``merge_prep_pr``
  now asks GitHub what the PR's state actually is before deciding. Driven below
  with ``gh`` stubbed, including the exact live transcript above.
* **ordering** — ``--delete-branch`` can *never* delete that local branch while
  the worktree holds it, so the teardown now runs before the merge rather than
  after. ``remove_prep_worktree`` is driven below against real git worktrees,
  and the "cannot delete branch" failure it exists to prevent is reproduced
  first, so these tests fail if the mechanism ever stops being the mechanism.

This is the fourth bug in this script to be an untested ``gh`` invocation (after
``jq '.[0]'`` yielding ``"null null"``, ``--json`` on ``gh pr create``, which has
no such flag, and the merge needing ``--admin``), and every one of the four was
found by a human in a real release. Only ``gh`` and the filesystem are stubbed
here; the shell functions are extracted from the script text, so renaming one
fails these tests rather than silently skipping them.
"""
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="deploy.sh is bash-only; it never runs on Windows")

SCRIPT = (Path(__file__).resolve().parents[3]
          / "maintainers" / "github-release" / "release_new_version.sh")
TEXT = SCRIPT.read_text(encoding="utf-8")

BRANCH = "release/v1.13.0"
PREP_NUM = "229"

# gh's real output from the run this fixes, byte for byte.
LIVE_FAILURE = (
    "✓ Squashed and merged pull request #229 (release: cut v1.13.0)\n"
    "failed to delete local branch release/v1.13.0: failed to run git: error: "
    "cannot delete branch 'release/v1.13.0' used by worktree at "
    "'/home/buddy/projects/browser-guard/.git/browden-release-prep-1.13.0'\n")


def extracted(name):
    """One real shell function's text, straight out of the script."""
    body = re.search(rf"^{name}\(\) \{{.*?^\}}", TEXT, re.MULTILINE | re.DOTALL)
    assert body, f"{name}() not found in deploy.sh — renamed?"
    return body.group(0)


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True, **kw).stdout.strip()


# -- defect 1: the merge's exit code is not the merge's outcome --------------

def stub_gh(tmp_path, *, merge_out="", merge_rc=0, pr_list="[]"):
    """A fake ``gh`` whose answer depends on the subcommand, and that records argv.

    ``merge_prep_pr`` makes two different calls -- the merge, then (only on a
    non-zero exit) ``prep_pr_state``'s ``gh pr list`` -- so a stub with one canned
    answer cannot drive it. ``--jq`` is emulated by piping the canned payload
    through the real ``jq``, as in test_prep_pr_state.py: ``gh`` applies the
    filter itself, and ``.[0] // empty`` is where an earlier bug lived, so a stub
    that echoed raw JSON would test the wrong thing.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (tmp_path / "merge_out").write_text(merge_out, encoding="utf-8")
    (tmp_path / "pr_list.json").write_text(pr_list, encoding="utf-8")
    gh = bindir / "gh"
    gh.write_text(f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {tmp_path / 'argv'}
case "$*" in
    *"pr merge"*)
        if [ {merge_rc} -ne 0 ]; then
            cat {tmp_path / 'merge_out'} >&2
        else
            cat {tmp_path / 'merge_out'}
        fi
        exit {merge_rc}
        ;;
    *"pr list"*)
        filter=""
        prev=""
        for a in "$@"; do
            [ "$prev" = "--jq" ] && filter="$a"
            prev="$a"
        done
        if [ -n "$filter" ]; then
            jq -r "$filter" < {tmp_path / 'pr_list.json'}
        else
            cat {tmp_path / 'pr_list.json'}
        fi
        ;;
    *)
        echo "stub gh: unexpected: $*" >&2
        exit 64
        ;;
esac
""", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    return bindir


def run_merge(tmp_path, *, merge_out="", merge_rc=0, pr_list="[]"):
    """Drive ``merge_prep_pr`` against the stub; return the completed process.

    ``set -euo pipefail`` is the script's own setting, so a helper that trips
    ``-e`` on a false test (``[ "$rc" = 0 ] && return 0`` and friends) fails here
    rather than aborting a real release between the merge and the tag. CONTINUED
    is printed after the call: it appears only if the function let the run go on.
    """
    bindir = stub_gh(tmp_path, merge_out=merge_out, merge_rc=merge_rc, pr_list=pr_list)
    script = ("set -euo pipefail\n"
              'log() { echo "LOG: $*" >&2; }\n'
              'die() { echo "DIE: $*" >&2; exit 1; }\n'
              f"{extracted('prep_pr_state')}\n"
              f"{extracted('merge_prep_pr')}\n"
              f'merge_prep_pr "{PREP_NUM}" "{BRANCH}"\n'
              'echo CONTINUED\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)


def argv(tmp_path):
    return (tmp_path / "argv").read_text(encoding="utf-8")


def test_a_clean_merge_continues_the_release(tmp_path):
    done = run_merge(tmp_path, merge_out="✓ Squashed and merged pull request #229\n")
    assert done.returncode == 0, done.stderr
    assert "CONTINUED" in done.stdout
    assert "Squashed and merged" in done.stdout, "gh's own output must stay visible"


def test_a_clean_merge_does_not_interrogate_github(tmp_path):
    """The state read is for the ambiguous case only; exit 0 is not ambiguous."""
    run_merge(tmp_path, merge_out="merged\n")
    assert "pr list" not in argv(tmp_path)


def test_the_merge_keeps_squash_delete_branch_and_admin(tmp_path):
    run_merge(tmp_path, merge_out="merged\n")
    merge_call = [ln for ln in argv(tmp_path).splitlines() if "pr merge" in ln][0]
    assert PREP_NUM in merge_call
    for flag in ("--squash", "--delete-branch", "--admin"):
        assert flag in merge_call


# -- the live bug: non-zero exit, but the PR is MERGED ----------------------

def test_a_merged_pr_continues_even_though_gh_exited_non_zero(tmp_path):
    """The v1.13.0 failure, end to end: the merge landed, the cleanup complained."""
    done = run_merge(tmp_path, merge_out=LIVE_FAILURE, merge_rc=1,
                     pr_list=f'[{{"number":{PREP_NUM},"state":"MERGED"}}]')
    assert done.returncode == 0, done.stderr
    assert "CONTINUED" in done.stdout, "a merged PR must not stop the release"
    assert "DIE:" not in done.stderr


def test_the_merged_pr_path_asks_github_and_says_what_it_found(tmp_path):
    done = run_merge(tmp_path, merge_out=LIVE_FAILURE, merge_rc=1,
                     pr_list=f'[{{"number":{PREP_NUM},"state":"MERGED"}}]')
    assert "pr list" in argv(tmp_path), "the outcome has to be read from GitHub"
    assert f"--head {BRANCH}" in argv(tmp_path)
    assert "MERGED" in done.stderr


def test_ghs_own_complaint_reaches_the_log_when_it_exits_non_zero(tmp_path):
    """The local-branch problem is benign but worth seeing: it is the thing that
    needed fixing, and swallowing gh's message is how an earlier bug in this
    script became unreadable."""
    done = run_merge(tmp_path, merge_out=LIVE_FAILURE, merge_rc=1,
                     pr_list=f'[{{"number":{PREP_NUM},"state":"MERGED"}}]')
    logged = done.stdout + done.stderr
    assert "cannot delete branch" in logged
    assert "browden-release-prep-1.13.0" in logged


@pytest.mark.parametrize("rc", [1, 2, 4])
def test_any_non_zero_exit_is_forgiven_once_the_pr_reads_merged(tmp_path, rc):
    done = run_merge(tmp_path, merge_out="something went wrong\n", merge_rc=rc,
                     pr_list=f'[{{"number":{PREP_NUM},"state":"MERGED"}}]')
    assert done.returncode == 0, done.stderr
    assert "CONTINUED" in done.stdout


# -- the other half: a merge that really did not happen ---------------------

def test_an_open_pr_after_a_failed_merge_still_dies(tmp_path):
    """Forgiving a non-zero exit must not forgive a failed merge. Nothing is
    tagged yet, so dying here is recoverable; tagging an unmerged version is
    not."""
    done = run_merge(tmp_path, merge_out="Pull request #229 is not mergeable\n",
                     merge_rc=1, pr_list=f'[{{"number":{PREP_NUM},"state":"OPEN"}}]')
    assert done.returncode == 1
    assert "CONTINUED" not in done.stdout
    assert "DIE:" in done.stderr
    assert "did NOT happen" in done.stderr, "it must not read like the cleanup case"
    assert "OPEN" in done.stderr, "the state it found belongs in the message"
    assert "not mergeable" in done.stderr, "gh's own output has to reach the log"


def test_a_closed_pr_after_a_failed_merge_dies(tmp_path):
    done = run_merge(tmp_path, merge_out="boom\n", merge_rc=1,
                     pr_list=f'[{{"number":{PREP_NUM},"state":"CLOSED"}}]')
    assert done.returncode == 1
    assert "CLOSED" in done.stderr


def test_a_pr_github_cannot_tell_us_about_dies_too(tmp_path):
    """``prep_pr_state`` answers nothing when gh fails or lists no PR. Unknown is
    not "merged", so the release stops."""
    done = run_merge(tmp_path, merge_out="boom\n", merge_rc=1, pr_list="[]")
    assert done.returncode == 1
    assert "unknown" in done.stderr


def test_it_reuses_the_tested_state_reader(tmp_path):
    """Structural: a second hand-rolled ``gh pr list`` here would be a fifth
    untested gh call, and ``.[0] // empty`` would have to be got right twice."""
    body = extracted("merge_prep_pr")
    assert "prep_pr_state" in body
    assert "gh pr list" not in body


# -- defect 2/3: the teardown, and why it cannot come after the merge -------

def prep_repo(tmp_path):
    """A repo with a prep worktree holding ``release/v1.13.0``, as a cut leaves it."""
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "pyproject.toml").write_text('version = "1.12.0"\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    wt = repo / ".git" / "browden-release-prep-1.13.0"
    git(repo, "worktree", "add", "-q", "-b", BRANCH, str(wt), "HEAD")
    return repo, wt


def run_teardown(repo, wt, branch=BRANCH):
    script = (f'set -euo pipefail\nSOURCE_DIR="{repo}"\n'
              'log() { echo "LOG: $*" >&2; }\n'
              f"{extracted('remove_prep_worktree')}\n"
              f'remove_prep_worktree "{wt}" "{branch}"\n'
              'echo CONTINUED\n')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def branch_exists(repo, branch=BRANCH):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q",
                           f"refs/heads/{branch}"], capture_output=True).returncode == 0


def test_a_checked_out_prep_branch_cannot_be_deleted(tmp_path):
    """The root cause, reproduced rather than asserted: this is the git failure
    that made ``--delete-branch`` exit non-zero after a successful merge. If this
    ever stops failing, the ordering below stops mattering -- and we would want
    to know that from a test, not from a release."""
    repo, _ = prep_repo(tmp_path)
    done = subprocess.run(["git", "-C", str(repo), "branch", "-D", BRANCH],
                          capture_output=True, text=True)
    assert done.returncode != 0
    assert "cannot delete branch" in done.stderr


def test_the_teardown_removes_the_worktree_and_the_branch(tmp_path):
    repo, wt = prep_repo(tmp_path)
    done = run_teardown(repo, wt)
    assert done.returncode == 0, done.stderr
    assert not wt.exists()
    assert not branch_exists(repo)


def test_after_the_teardown_the_branch_delete_would_have_worked(tmp_path):
    """Why the order is the fix: with the worktree gone, nothing holds the
    branch, so the merge's own cleanup has nothing to fail at."""
    repo, wt = prep_repo(tmp_path)
    run_teardown(repo, wt)
    assert "browden-release-prep" not in git(repo, "worktree", "list")


def test_the_teardown_is_a_no_op_when_there_is_nothing_to_clean(tmp_path):
    """It runs on every --cut path, including the ones where no prep was built."""
    repo, _ = prep_repo(tmp_path)
    git(repo, "worktree", "remove", "--force",
        str(repo / ".git" / "browden-release-prep-1.13.0"))
    git(repo, "branch", "-D", BRANCH)
    done = run_teardown(repo, repo / ".git" / "browden-release-prep-9.9.9",
                        branch="release/v9.9.9")
    assert done.returncode == 0, done.stderr
    assert "CONTINUED" in done.stdout


def test_the_teardown_is_idempotent(tmp_path):
    """Stage 0b and stage 5c both call it; the second call must be harmless."""
    repo, wt = prep_repo(tmp_path)
    assert run_teardown(repo, wt).returncode == 0
    second = run_teardown(repo, wt)
    assert second.returncode == 0, second.stderr
    assert "CONTINUED" in second.stdout


def test_an_empty_worktree_path_is_tolerated(tmp_path):
    """``PREP_WT`` is only set on a --cut; an unset-then-called helper must not
    prune or delete anything on the strength of an empty string."""
    repo, wt = prep_repo(tmp_path)
    done = run_teardown(repo, "", branch="")
    assert done.returncode == 0, done.stderr
    assert wt.exists(), "it must not touch a worktree it was not given"
    assert branch_exists(repo)
