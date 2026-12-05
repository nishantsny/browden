"""``deploy.sh --cut``: reading the prep PR's state out of ``gh``.

This is the first question the phase machine asks, and the state every fresh
release starts from is "there is no prep PR yet". It shipped broken:

    $ jq -r '.[0] | "\\(.number) \\(.state)"' <<< '[]'
    null null

``.[0]`` on an empty list is null, and interpolating null produces the literal
string ``"null null"`` — which is neither empty nor ``"null"``, so a guard
testing for those treats "no PR" as "a PR numbered null". The first real
``--cut`` run then waited for ``#null``'s checks, ``gh pr checks null`` answered
*"no pull requests found for branch null"* (not its exit code 8 for pending), and
the run died reporting that the prep PR's checks had failed — having created
nothing at all.

Why there was no test before: ``close_unreleased.py`` is importable Python and
got 15, ``prep_branch_is_ours`` is a self-contained shell function and got 10,
and this one calls ``gh``, so testing it needs ``gh`` stubbed. That is a standing
pattern in this repo and it simply was not applied here. So the detection now
lives in a function of its own, and these drive it with a stub ``gh`` on PATH.

The function is extracted from the script text rather than copied, so renaming
or reshaping it fails these tests.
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

BRANCH = "release/v1.13.0"


def extracted_function():
    """The real ``prep_pr_state`` text, straight out of the script."""
    body = re.search(r"^prep_pr_state\(\) \{.*?^\}",
                     SCRIPT.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert body, "prep_pr_state() not found in deploy.sh — renamed?"
    return body.group(0)


def stub_gh(tmp_path, *, stdout="", returncode=0):
    """A fake `gh` on PATH that emulates ``--jq``, and records its argv.

    Emulating ``--jq`` is the whole point: ``gh`` applies the filter itself, so a
    stub that echoed raw JSON would never run the filter — and the filter is
    where the bug was. The stub finds ``--jq``'s value in its own argv and pipes
    the canned payload through the real ``jq``.

    (``gh`` embeds gojq rather than shelling out to ``jq``; ``.[0] // empty``
    behaves identically in both, so this is a faithful enough stand-in. A payload
    that is not valid JSON makes ``jq`` fail, which is also what ``gh`` would do.)
    """
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    payload = tmp_path / "payload.json"
    payload.write_text(stdout, encoding="utf-8")
    gh = bindir / "gh"
    gh.write_text(f"""#!/usr/bin/env bash
printf '%s' "$*" > {tmp_path / 'argv'}
if [ {returncode} -ne 0 ]; then
    cat {payload} >&2
    exit {returncode}
fi
filter=""
prev=""
for a in "$@"; do
    [ "$prev" = "--jq" ] && filter="$a"
    prev="$a"
done
if [ -n "$filter" ]; then
    jq -r "$filter" < {payload}
else
    cat {payload}
fi
""", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    return bindir


def run(tmp_path, *, stdout="", returncode=0, branch=BRANCH):
    """Run the extracted function against the stub; return its stdout verbatim."""
    bindir = stub_gh(tmp_path, stdout=stdout, returncode=returncode)
    script = f'set -u\n{extracted_function()}\nprep_pr_state "{branch}"\n'
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout


# -- the regression ---------------------------------------------------------

def test_no_prep_pr_yields_nothing_at_all(tmp_path):
    """The state every fresh release starts from, and the one that shipped broken."""
    assert run(tmp_path, stdout="[]") == ""


def test_no_prep_pr_never_yields_the_string_null(tmp_path):
    """Pinning the exact defect: "null null" is what `jq` produces without `// empty`.

    A caller does `[ -z "$prep_pr" ]`, so any non-empty answer here is read as a
    real PR — and a PR numbered "null" sends the release into the checks loop.
    """
    out = run(tmp_path, stdout="[]")
    assert "null" not in out
    assert out.strip() == ""


# -- the states it must report ----------------------------------------------

@pytest.mark.parametrize("state", ["OPEN", "MERGED", "CLOSED"])
def test_an_existing_pr_is_reported_with_its_state(tmp_path, state):
    out = run(tmp_path, stdout=f'[{{"number":227,"state":"{state}"}}]')
    assert out == f"227 {state}"


def test_the_caller_can_split_the_answer_into_number_and_state(tmp_path):
    """How the phase machine consumes it: ${v% *} and ${v#* }."""
    out = run(tmp_path, stdout='[{"number":227,"state":"OPEN"}]')
    number, _, state = out.partition(" ")
    assert number == "227"
    assert state == "OPEN"


def test_it_asks_gh_about_the_branch_it_was_given(tmp_path):
    bindir = stub_gh(tmp_path, stdout="[]")
    script = f'set -u\n{extracted_function()}\nprep_pr_state "release/v9.9.9"\n'
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, check=True)
    argv = (tmp_path / "argv").read_text(encoding="utf-8")
    assert "pr list" in argv
    assert "release/v9.9.9" in argv
    # --state all, or a merged prep would look like no prep and be rebuilt.
    assert "--state all" in argv


# -- it must fail towards "no PR", never towards "a broken PR" ---------------

def test_a_failing_gh_is_treated_as_no_pr(tmp_path):
    """"No PR" is recoverable (the prep gets built); a bad number stops a release."""
    assert run(tmp_path, stdout="", returncode=1) == ""


def test_an_unauthenticated_gh_is_treated_as_no_pr(tmp_path):
    assert run(tmp_path, stdout="gh: not logged in", returncode=4) == ""


@pytest.mark.parametrize("junk", ["[{\"number\":\"abc\",\"state\":\"OPEN\"}]",
                                  "[{\"number\":null,\"state\":\"OPEN\"}]",
                                  "not json at all",
                                  ""])
def test_anything_without_a_numeric_number_is_treated_as_no_pr(tmp_path, junk):
    """Whatever shape a future gh or jq returns, a non-number must not go forward."""
    assert run(tmp_path, stdout=junk) == ""


# -- opening the PR: gh pr create has no --json ------------------------------

def extracted_create():
    body = re.search(r"^create_prep_pr\(\) \{.*?^\}",
                     SCRIPT.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert body, "create_prep_pr() not found in deploy.sh — renamed?"
    return body.group(0)


def run_create(tmp_path, *, stdout="", returncode=0):
    """Drive create_prep_pr against a stub `gh`; return (number, log output)."""
    bindir = stub_gh(tmp_path, stdout=stdout, returncode=returncode)
    wt = tmp_path / "prep"
    wt.mkdir(exist_ok=True)
    script = ("set -u\n"
              'log() { echo "LOG: $*" >&2; }\n'
              f'SELF="deploy.sh"\nPREP_WT="{wt}"\n'
              f"{extracted_create()}\n"
              'create_prep_pr "release/v1.13.0" "v1.13.0"\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip(), done.stderr


def test_the_pr_number_comes_out_of_the_url_gh_prints(tmp_path):
    """`gh pr create` has no --json: it prints the URL. Passing --json made it
    fail with "unknown flag", and `2>/dev/null` hid that, so the run reported
    only "could not find its PR" after pushing the branch."""
    num, _ = run_create(tmp_path, stdout="https://github.com/nishantsny/browden/pull/228")
    assert num == "228"


def test_the_url_is_found_among_gh_s_other_chatter(tmp_path):
    """gh prints remote hints and warnings around the URL."""
    noisy = ("Warning: 1 uncommitted change\n"
             "\nCreating pull request for release/v1.13.0 into main\n"
             "\nhttps://github.com/nishantsny/browden/pull/228\n")
    num, _ = run_create(tmp_path, stdout=noisy)
    assert num == "228"


def test_a_failing_gh_pr_create_yields_no_number_and_is_logged(tmp_path):
    """The message must not be swallowed — hiding it is what made the real
    failure unreadable."""
    num, err = run_create(tmp_path, stdout="unknown flag: --json", returncode=1)
    assert num == ""
    assert "gh pr create failed" in err
    assert "unknown flag" in err, "gh's own message has to reach the log"


def test_output_with_no_pull_url_yields_no_number(tmp_path):
    num, _ = run_create(tmp_path, stdout="https://github.com/nishantsny/browden/tree/x")
    assert num == ""
