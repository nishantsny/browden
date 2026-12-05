"""``deploy.sh`` argument parsing — now that the DEFAULT is to cut a release.

This is the riskiest logic in the script and it had no coverage. Bare
``deploy.sh`` used to deploy and stop; it now tags and publishes. So what the
flags resolve to is the difference between a redeploy and an irreversible
release, and two refusals are load-bearing:

* naming e2e tests without ``--dry-run`` is refused, because
  ``deploy.sh test/e2e/test_tabs.py`` used to mean "deploy and run these tests"
  and must not now quietly mean "publish a release";
* an unknown option is refused rather than swallowed as a pytest argument,
  because ``--yes`` mistyped as ``--yess`` would otherwise become an e2e path.

The block is extracted from the script text and run in isolation, so no part of
the real deploy runs here — and renaming a variable fails these tests.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="deploy.sh is bash-only; it never runs on Windows")

SCRIPT = (Path(__file__).resolve().parents[3]
          / "maintainers" / "github-release" / "release_new_version.sh")

REPORT = ('printf "DO_CUT=%s DRY_RUN=%s DO_STATUS=%s ASSUME_YES=%s '
          'CUT_VERSION=%s RELEASE_TAG=%s E2E=%s\\n" '
          '"$DO_CUT" "$DRY_RUN" "$DO_STATUS" "$ASSUME_YES" '
          '"$CUT_VERSION" "$RELEASE_TAG" "${E2E_ARGS[*]}"')


def extracted_block():
    """The real argument-parsing block, straight out of the script."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("# Split out the mode flags")
    end = text.index("# ---- helpers for", start)
    block = text[start:end]
    assert "DO_CUT=1" in block, "the default-is-cut line is gone — reshaped?"
    return block


def parse(*args):
    """Run the block with ``args``; return (exit code, parsed vars or stderr)."""
    script = ("set -u\n"
              "usage() { echo '<usage>'; }\n"
              f"{extracted_block()}\n"
              f"{REPORT}\n")
    done = subprocess.run(["bash", "-c", script, "deploy.sh", *args],
                          capture_output=True, text=True,
                          env={**os.environ, "PATH": os.environ["PATH"]})
    if done.returncode != 0:
        return done.returncode, done.stderr.strip()
    fields = dict(kv.split("=", 1) for kv in
                  re.findall(r"\S+?=\S*|E2E=.*", done.stdout.strip()))
    return 0, fields


# -- the default is a release ------------------------------------------------

def test_no_arguments_means_cut():
    """The headline behaviour change. Bare deploy.sh releases."""
    rc, v = parse()
    assert rc == 0
    assert v["DO_CUT"] == "1"
    assert v["DRY_RUN"] == "0"
    assert v["ASSUME_YES"] == "0"      # so it will ask before doing it
    assert v["CUT_VERSION"] == ""      # resolved later from the latest tag
    assert v["E2E"] == "test/e2e"


def test_an_exact_version_is_carried_through():
    rc, v = parse("--cut=v1.13.0")
    assert (rc, v["DO_CUT"], v["CUT_VERSION"]) == (0, "1", "v1.13.0")


@pytest.mark.parametrize("flag", ["-y", "--yes", "--no-prompt"])
def test_the_confirmation_can_be_skipped(flag):
    rc, v = parse(flag)
    assert rc == 0
    assert v["ASSUME_YES"] == "1"
    assert v["DO_CUT"] == "1", "skipping the prompt must not change the mode"


def test_cut_stays_available_explicitly():
    """Muscle memory and the old docs both say --cut; it must keep working."""
    rc, v = parse("--cut")
    assert (rc, v["DO_CUT"]) == (0, "1")


# -- the modes that release nothing -----------------------------------------

def test_dry_run_is_the_old_default_and_cuts_nothing():
    rc, v = parse("--dry-run")
    assert rc == 0
    assert v["DRY_RUN"] == "1"
    assert v["DO_CUT"] == "0"
    assert v["RELEASE_TAG"] == ""


def test_status_cuts_nothing():
    rc, v = parse("--status")
    assert rc == 0
    assert v["DO_STATUS"] == "1"
    assert v["DO_CUT"] == "0"


def test_the_low_level_release_escape_hatch_turns_cut_off():
    """--release=<tag> is the no-prep path; it must not also run the prep phase."""
    rc, v = parse("--release=v1.13.0")
    assert rc == 0
    assert v["RELEASE_TAG"] == "v1.13.0"
    assert v["DO_CUT"] == "0"


# -- the refusals -----------------------------------------------------------

def test_naming_e2e_tests_without_dry_run_is_refused():
    """`deploy.sh test/e2e/test_tabs.py` must not become "publish a release"."""
    rc, err = parse("test/e2e/test_tabs.py")
    assert rc == 2
    assert "--dry-run" in err


def test_naming_e2e_tests_with_dry_run_is_fine():
    rc, v = parse("--dry-run", "test/e2e/test_tabs.py")
    assert rc == 0
    assert v["E2E"] == "test/e2e/test_tabs.py"
    assert v["DRY_RUN"] == "1"


def test_an_unknown_option_is_refused_not_passed_to_pytest():
    """--yess must not silently become an e2e path (and then a release)."""
    rc, err = parse("--yess")
    assert rc == 2
    assert "unknown option" in err


@pytest.mark.parametrize("args", [("--cut", "--release=v1.13.0"),
                                  ("--release=v1.13.0", "--cut")])
def test_cut_and_release_together_are_refused_in_either_order(args):
    """Order-independence is the point: the mode flags switch DO_CUT off, so a
    check written against DO_CUT instead of "was --cut typed" lets one order
    through. It did, until this test."""
    rc, err = parse(*args)
    assert rc == 2
    assert "pick one" in err


@pytest.mark.parametrize("args", [("--dry-run", "--cut"),
                                  ("--cut", "--dry-run"),
                                  ("--dry-run", "--release=v1.13.0")])
def test_dry_run_with_a_release_mode_is_refused(args):
    """"Release nothing" and "release" cannot both be meant."""
    rc, err = parse(*args)
    assert rc == 2
    assert "opposites" in err


def test_help_exits_zero_without_parsing_a_mode():
    rc, _ = parse("--help")
    assert rc == 0


# -- the menu names the command you actually ran -----------------------------

def _commands_help(invoked_as):
    """Run the extracted ``commands_help`` as if invoked by that name."""
    text = SCRIPT.read_text(encoding="utf-8")
    body = re.search(r"^commands_help\(\) \{.*?^\}", text, re.MULTILINE | re.DOTALL)
    assert body, "commands_help() not found in deploy.sh — renamed?"
    script = f'set -u\nSELF="$(basename "$0")"\n{body.group(0)}\ncommands_help\n'
    done = subprocess.run(["bash", "-c", script, invoked_as],
                          capture_output=True, text=True, check=True)
    return done.stdout


@pytest.mark.parametrize("invoked_as, expected", [
    ("./release_new_version.sh", "release_new_version.sh"),
    ("/home/u/scripts/deploy.sh", "deploy.sh"),
])
def test_the_menu_names_the_command_as_invoked(invoked_as, expected):
    """`deploy.sh` is only the installed symlink's name.

    Hardcoding it printed examples for a command that does not exist when the
    checked-in copy is run directly, which is how it is run from the repo.
    """
    out = _commands_help(invoked_as)
    assert f"  {expected} " in out
    assert "--dry-run" in out
    if expected != "deploy.sh":
        assert "deploy.sh" not in out
