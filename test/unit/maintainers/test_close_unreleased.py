"""``close_unreleased.py``: dating a release section in CHANGELOG.md (issue #215).

The release flow moved out of a Claude skill and into ``deploy.sh --cut``. One
step of it edits the release notes, and that is the one part of a release nobody
can check afterwards — a wrong date or a mangled compare link ships and stays
shipped. So it lives in a module of its own rather than a heredoc, and the cases
that matter are pinned here.

The strictness is the point of most of these: inside a resumable script, a step
that *silently* does the wrong thing on a second run is far worse than one that
refuses. Every refusal below leaves the file untouched.

Loaded by path because ``maintainers/`` is tooling that ships beside the package
rather than inside it, so it is not importable as ``browden.*``.
"""
import datetime
import importlib.util
from pathlib import Path

import pytest

_MODULE_PATH = (Path(__file__).resolve().parents[3]
                / "maintainers" / "github-release" / "close_unreleased.py")
_spec = importlib.util.spec_from_file_location("close_unreleased", _MODULE_PATH)
close_unreleased_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(close_unreleased_mod)

close_unreleased = close_unreleased_mod.close_unreleased
ChangelogError = close_unreleased_mod.ChangelogError
main = close_unreleased_mod.main

URL = "https://github.com/nishantsny/browden"

CHANGELOG = f"""# Changelog

Some preamble.

## [Unreleased]

### Added
- A new thing.

### Fixed
- An old thing.

## [1.12.0] — 2026-11-28

### Added
- The previous release.

[Unreleased]: {URL}/compare/v1.12.0...HEAD
[1.12.0]: {URL}/compare/v1.11.0...v1.12.0
[1.11.0]: {URL}/compare/v1.10.0...v1.11.0
"""


def test_the_notes_move_under_a_dated_heading():
    out = close_unreleased(CHANGELOG, "1.13.0", today="2026-12-05")
    assert "## [1.13.0] — 2026-12-05" in out
    # The notes themselves moved, in order, and did not stay behind.
    body = out[out.index("## [1.13.0]"):out.index("## [1.12.0]")]
    assert "- A new thing." in body
    assert "- An old thing." in body
    assert body.index("### Added") < body.index("### Fixed")


def test_unreleased_survives_but_empty():
    """Keep a Changelog keeps the heading between releases; the next PR adds to it."""
    out = close_unreleased(CHANGELOG, "1.13.0", today="2026-12-05")
    unreleased = out[out.index("## [Unreleased]"):out.index("## [1.13.0]")]
    assert unreleased.strip() == "## [Unreleased]"


def test_the_compare_links_are_repointed():
    out = close_unreleased(CHANGELOG, "1.13.0", today="2026-12-05")
    assert f"[Unreleased]: {URL}/compare/v1.13.0...HEAD" in out
    # The new row spans from what Unreleased used to compare from.
    assert f"[1.13.0]: {URL}/compare/v1.12.0...v1.13.0" in out
    # Older rows are untouched.
    assert f"[1.12.0]: {URL}/compare/v1.11.0...v1.12.0" in out
    assert f"[1.11.0]: {URL}/compare/v1.10.0...v1.11.0" in out
    # ...and the new row sits directly under [Unreleased], as the format expects.
    lines = [ln for ln in out.splitlines() if ln.startswith("[")]
    assert lines[0].startswith("[Unreleased]:")
    assert lines[1].startswith("[1.13.0]:")


def test_everything_outside_the_edited_regions_is_byte_identical():
    out = close_unreleased(CHANGELOG, "1.13.0", today="2026-12-05")
    assert out.startswith("# Changelog\n\nSome preamble.\n\n")
    assert "## [1.12.0] — 2026-11-28\n\n### Added\n- The previous release.\n" in out


def test_the_date_defaults_to_today():
    out = close_unreleased(CHANGELOG, "1.13.0")
    assert f"## [1.13.0] — {datetime.date.today().isoformat()}" in out


# -- the refusals ------------------------------------------------------------

def test_an_empty_unreleased_section_is_refused():
    """Almost always a mistake about which branch or version is being cut."""
    empty = CHANGELOG.replace("### Added\n- A new thing.\n\n### Fixed\n- An old thing.\n", "")
    with pytest.raises(ChangelogError, match="empty .Unreleased. section"):
        close_unreleased(empty, "1.13.0")


def test_a_whitespace_only_unreleased_section_is_refused():
    blank = CHANGELOG.replace("### Added\n- A new thing.\n\n### Fixed\n- An old thing.\n",
                              "   \n\n\t\n")
    with pytest.raises(ChangelogError, match="empty .Unreleased. section"):
        close_unreleased(blank, "1.13.0")


def test_cutting_a_version_that_already_has_a_section_is_refused():
    """What a second run of --cut would do; it must not double-date a release."""
    with pytest.raises(ChangelogError, match="already has a '## \\[1.12.0\\]' section"):
        close_unreleased(CHANGELOG, "1.12.0")


def test_running_twice_refuses_rather_than_corrupting():
    once = close_unreleased(CHANGELOG, "1.13.0", today="2026-12-05")
    with pytest.raises(ChangelogError):
        close_unreleased(once, "1.13.0")


def test_a_missing_unreleased_heading_is_refused():
    with pytest.raises(ChangelogError, match="no '## \\[Unreleased\\]' heading"):
        close_unreleased(CHANGELOG.replace("## [Unreleased]", "## Unreleased"), "1.13.0")


def test_a_missing_compare_link_is_refused_not_guessed():
    without = "\n".join(ln for ln in CHANGELOG.splitlines()
                        if not ln.startswith("[Unreleased]:"))
    with pytest.raises(ChangelogError, match="could not find the '\\[Unreleased\\]"):
        close_unreleased(without, "1.13.0")


def test_a_reshaped_compare_link_is_refused_not_guessed():
    reshaped = CHANGELOG.replace(f"[Unreleased]: {URL}/compare/v1.12.0...HEAD",
                                 f"[Unreleased]: {URL}/commits/main")
    with pytest.raises(ChangelogError, match="could not find the '\\[Unreleased\\]"):
        close_unreleased(reshaped, "1.13.0")


# -- the CLI the script actually calls ---------------------------------------

def test_the_cli_rewrites_the_file_in_place(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG, encoding="utf-8")
    assert main([str(path), "1.13.0", "--date", "2026-12-05"]) == 0
    assert "## [1.13.0] — 2026-12-05" in path.read_text(encoding="utf-8")


def test_the_cli_accepts_a_v_prefixed_version(tmp_path):
    """The script carries tags around as vX.Y.Z; tolerate being handed one."""
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG, encoding="utf-8")
    assert main([str(path), "v1.13.0", "--date", "2026-12-05"]) == 0
    text = path.read_text(encoding="utf-8")
    assert "## [1.13.0] — 2026-12-05" in text
    assert "## [v1.13.0]" not in text


def test_the_cli_fails_nonzero_and_leaves_the_file_alone(tmp_path, capsys):
    """`deploy.sh --cut` dies on a non-zero exit, so a refusal must not half-write."""
    path = tmp_path / "CHANGELOG.md"
    empty = CHANGELOG.replace("### Added\n- A new thing.\n\n### Fixed\n- An old thing.\n", "")
    path.write_text(empty, encoding="utf-8")
    assert main([str(path), "1.13.0"]) == 1
    assert path.read_text(encoding="utf-8") == empty
    assert "ERROR:" in capsys.readouterr().err
