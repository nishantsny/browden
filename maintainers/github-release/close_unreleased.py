#!/usr/bin/env python3
"""Close off ``## [Unreleased]`` as a dated release section in CHANGELOG.md.

Called by ``deploy.sh --cut`` while it prepares the version-bump PR. A separate
file rather than a heredoc inside the script for one reason: this edits the text
of the release notes, which is the part of a release nobody can eyeball after the
fact, and a file can be unit-tested. See test/unit/maintainers/.

What it does, given a version:

* moves everything under ``## [Unreleased]`` beneath a new
  ``## [<version>] — <date>`` heading, leaving ``[Unreleased]`` present and empty
  (Keep a Changelog keeps the heading between releases);
* re-points the ``[Unreleased]`` compare link at the new tag and adds the new
  version's own compare row beneath it.

It is deliberately strict — it would rather fail the release than write notes
that are subtly wrong:

* an empty ``[Unreleased]`` is an error, because a release with no notes is
  almost always a mistake about *which* branch or version is being cut;
* a missing or reshaped ``[Unreleased]`` compare link is an error rather than
  something to guess at;
* a version that already has a section is an error, so a re-run cannot
  double-date a release.

Rerunning after a successful run therefore fails loudly instead of corrupting
the file, which is what makes it safe inside a resumable script.
"""
import argparse
import datetime
import re
import sys

UNRELEASED_HEADING = "## [Unreleased]"
# [Unreleased]: https://github.com/owner/repo/compare/v1.12.0...HEAD
UNRELEASED_LINK = re.compile(
    r"^\[Unreleased\]: (?P<url>\S+)/compare/(?P<prev>v[0-9]+\.[0-9]+\.[0-9]+)\.\.\.HEAD$",
    re.MULTILINE)


class ChangelogError(Exception):
    """The changelog is not in a shape this can safely edit."""


def close_unreleased(text: str, version: str, today: "str | None" = None) -> str:
    """Return ``text`` with ``[Unreleased]`` closed off as ``version``.

    ``version`` is the bare number ("1.13.0"), not the tag.
    """
    today = today or datetime.date.today().isoformat()

    if re.search(rf"^## \[{re.escape(version)}\]", text, re.MULTILINE):
        raise ChangelogError(
            f"CHANGELOG.md already has a '## [{version}]' section — "
            f"this version has been cut already")

    start = text.find(UNRELEASED_HEADING)
    if start == -1:
        raise ChangelogError(f"CHANGELOG.md has no '{UNRELEASED_HEADING}' heading")
    # The next release heading, which bounds the Unreleased body. A changelog
    # with no previous release (a first release) ends the body at the link block.
    nxt = text.find("\n## [", start + 1)
    end = nxt if nxt != -1 else len(text)

    body = text[start + len(UNRELEASED_HEADING):end].strip("\n")
    if not body.strip():
        raise ChangelogError(
            "refusing to cut a release with an empty [Unreleased] section — "
            "nothing has been added since the last one")

    text = (text[:start]
            + UNRELEASED_HEADING + "\n\n"
            + f"## [{version}] — {today}\n\n{body}\n"
            + text[end:])

    match = UNRELEASED_LINK.search(text)
    if match is None:
        raise ChangelogError(
            "could not find the '[Unreleased]: <url>/compare/vX.Y.Z...HEAD' link "
            "to re-point — fix the link block by hand and re-run")
    url, prev = match.group("url"), match.group("prev")
    if prev == f"v{version}":
        raise ChangelogError(
            f"the [Unreleased] link already compares from v{version} — "
            f"this version has been cut already")
    replacement = (f"[Unreleased]: {url}/compare/v{version}...HEAD\n"
                   f"[{version}]: {url}/compare/{prev}...v{version}")
    return text[:match.start()] + replacement + text[match.end():]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("changelog", help="path to CHANGELOG.md")
    parser.add_argument("version", help="the release version, without the leading v")
    parser.add_argument("--date", default=None, help="override today's date (ISO)")
    args = parser.parse_args(argv)

    with open(args.changelog, encoding="utf-8") as fh:
        original = fh.read()
    try:
        updated = close_unreleased(original, args.version.lstrip("v"), args.date)
    except ChangelogError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    with open(args.changelog, "w", encoding="utf-8") as fh:
        fh.write(updated)
    print(f"CHANGELOG.md: [{args.version}] dated {args.date or datetime.date.today().isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
