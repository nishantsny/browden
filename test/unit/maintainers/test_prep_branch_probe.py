"""``deploy.sh --cut``: deciding whether an existing prep branch may be replaced.

A run can push ``release/vX.Y.Z`` and then die before the PR exists. The next run
must not *adopt* that branch: ``close_unreleased.py`` ran against origin/main's
CHANGELOG as it was then, so if main has gained ``[Unreleased]`` entries since,
an adopted branch ships release notes missing them — and every content check
still passes, because the branch is perfectly well-formed. It is only *stale*,
which nothing on the branch can tell you.

So the script always rebuilds from today's main and uses the branch only to
decide whether overwriting is safe. That decision is two checks, both pinned
here:

* tree equality — identical to the rebuild, so the push is skipped entirely;
* ``prep_branch_is_ours`` — one commit off its merge-base, that exact subject,
  and exactly the three files a prep may touch. Anything else stops the release
  rather than force-pushing over it.

The function is extracted from the real script text rather than copied, so this
fails if it is renamed or reshaped. These are the first automated tests of the
``--cut`` phase machine; the rest of it is still shell that only runs for real.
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

PREP_FILES = {
    "pyproject.toml": 'version = "1.13.0"\n',
    "uv.lock": "lock-after\n",
    "CHANGELOG.md": "# Changelog\n\n## [Unreleased]\n\n## [1.13.0] - 2026-12-05\n\n- a thing\n",
}


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True, **kw).stdout.strip()


def extracted_function():
    """The real ``prep_branch_is_ours`` text, straight out of the script."""
    body = re.search(r"^prep_branch_is_ours\(\) \{.*?^\}",
                     SCRIPT.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert body, "prep_branch_is_ours() not found in deploy.sh — renamed?"
    return body.group(0)


def base_repo(tmp_path, name="repo"):
    """A repo whose ``origin/main`` is one commit, as main looks before a cut."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "pyproject.toml").write_text('version = "1.12.0"\n')
    (repo / "uv.lock").write_text("lock-before\n")
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n- a thing\n")
    (repo / "browden.py").write_text("src\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def write_prep(repo, extra=None):
    for name, text in PREP_FILES.items():
        (repo / name).write_text(text)
    if extra:
        (repo / extra).write_text("tampered\n")


def make_prep(repo, branch="prep", subject="release: cut v1.13.0", extra=None,
              when=None):
    git(repo, "checkout", "-q", "-b", branch)
    write_prep(repo, extra)
    git(repo, "add", "-A")
    # The commit date is settable because the two runs this models are minutes or
    # hours apart. Left to itself, git's one-second granularity gives the rebuild
    # the *same* sha as the pushed commit (same tree, parent, message and second),
    # which would make the "a different commit, same tree" case vacuous.
    env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else None
    git(repo, "commit", "-q", "-m", subject, env=env and {**os.environ, **env})
    return git(repo, "rev-parse", branch)


def is_ours(repo, sha, version="v1.13.0"):
    """Run the extracted shell function; True when it admits the commit."""
    script = (f'set -u\nSOURCE_DIR="{repo}"\n{extracted_function()}\n'
              f'prep_branch_is_ours "{sha}" "{version}"\n')
    return subprocess.run(["bash", "-c", script], capture_output=True).returncode == 0


def tree(repo, rev):
    return git(repo, "rev-parse", f"{rev}^{{tree}}")


# -- the shape check ---------------------------------------------------------

def test_a_prep_commit_this_script_made_is_ours(tmp_path):
    repo = base_repo(tmp_path)
    assert is_ours(repo, make_prep(repo))


def test_a_prep_for_another_version_is_refused(tmp_path):
    """The subject names the version, so v1.13.0's branch is not v1.14.0's."""
    repo = base_repo(tmp_path)
    assert not is_ours(repo, make_prep(repo), version="v1.14.0")


def test_a_fourth_touched_file_is_refused(tmp_path):
    """A prep may touch exactly pyproject.toml, uv.lock and CHANGELOG.md."""
    repo = base_repo(tmp_path)
    assert not is_ours(repo, make_prep(repo, extra="browden.py"))


def test_a_foreign_commit_subject_is_refused(tmp_path):
    repo = base_repo(tmp_path)
    assert not is_ours(repo, make_prep(repo, subject="chore: something a human did"))


def test_a_human_commit_on_top_is_refused(tmp_path):
    """The case worth stopping for: someone pushed a fix and opened no PR."""
    repo = base_repo(tmp_path)
    make_prep(repo)
    (repo / "CHANGELOG.md").write_text(PREP_FILES["CHANGELOG.md"] + "- review fix\n")
    git(repo, "commit", "-q", "-am", "fix: review comment")
    assert not is_ours(repo, git(repo, "rev-parse", "prep"))


def test_main_itself_is_not_a_prep(tmp_path):
    repo = base_repo(tmp_path)
    assert not is_ours(repo, git(repo, "rev-parse", "main"))


# -- tree equality: the stuck-branch case that started this -----------------

def test_an_identical_rebuild_compares_equal_so_the_push_is_skipped(tmp_path):
    """Same base, same edits: a different commit, but the same tree."""
    repo = base_repo(tmp_path)
    pushed = make_prep(repo, when="2026-12-05T10:00:00")
    git(repo, "checkout", "-q", "main")
    rebuilt = make_prep(repo, branch="rebuilt", when="2026-12-05T14:30:00")
    assert pushed != rebuilt, "the later run should produce a different sha"
    assert tree(repo, pushed) == tree(repo, rebuilt)


def test_a_stale_branch_does_not_compare_equal_once_main_moves(tmp_path):
    """Why adopting is wrong: the stale branch is missing main's newer notes.

    Its tree differs from the rebuild, so it takes the replace path instead of
    being reused, and the entry that merged while the release stalled survives.
    """
    repo = base_repo(tmp_path)
    pushed = make_prep(repo)

    git(repo, "checkout", "-q", "main")
    later = "# Changelog\n\n## [Unreleased]\n\n- a thing\n- merged while the release stalled\n"
    (repo / "CHANGELOG.md").write_text(later)
    git(repo, "commit", "-q", "-am", "feat: later work")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    git(repo, "checkout", "-q", "-b", "rebuilt")
    (repo / "pyproject.toml").write_text(PREP_FILES["pyproject.toml"])
    (repo / "uv.lock").write_text(PREP_FILES["uv.lock"])
    (repo / "CHANGELOG.md").write_text(
        later.replace("## [Unreleased]\n\n", "## [Unreleased]\n\n## [1.13.0] - 2026-12-05\n\n"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release: cut v1.13.0")

    assert tree(repo, pushed) != tree(repo, "rebuilt")
    # Still recognisably ours, so it is replaced rather than stopping the release.
    assert is_ours(repo, pushed)
    assert "merged while the release stalled" in (repo / "CHANGELOG.md").read_text()
