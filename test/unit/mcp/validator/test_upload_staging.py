"""The upload gate captures the file's contents, not just its path (issue #199).

Carrying a path was not enough. ``send_keys`` on an ``<input type=file>`` only
*sets* the input's file list; Chrome opens the name and reads the bytes later,
when the page submits the form, re-resolving it from scratch. So a party who can
write inside an ``allowed_upload_locations`` directory could append past
``max_upload_bytes``, or replace the file with a symlink pointing anywhere on
disk, in the window between the gate and the read.

The tests here are organised around the three things that close it:

* the file is opened with ``O_NOFOLLOW`` and judged by ``fstat`` on *that fd*, so
  a name that became a symlink after the containment check is refused;
* the bytes are copied into a browden-owned 0700 directory and the browser gets
  the copy, so later edits to the original cannot change what is sent;
* the copy is bounded again as it is read, so a file growing between the ``fstat``
  and the copy cannot ride past the cap.

Nothing is faked: real files, real symlinks, a real FIFO, and the real staging
directory under ``tmp_path``. The one thing that *is* simulated is the race
itself — ``resolve_upload_path`` is stubbed to skip resolution in the symlink
test, which is what puts a symlinked final component in front of the open exactly
as a writer winning the race would. Stubbing the resolve is stubbing the clock,
not the code under test: everything the gate then does is its own.
"""
import os
import stat
import tempfile
import time
from pathlib import Path

import pytest

from browden.mcp.validator import upload_staging
from browden.mcp.validator.access_rule_set import BrowdenAccessRuleSet
from browden.mcp.validator.errors import ValidationError
from browden.mcp.validator.write_gates import upload_file_gate

PAGE = "https://forms.test/upload"
CAP = 1 << 20


@pytest.fixture(autouse=True)
def staging_under_tmp(tmp_path, monkeypatch):
    """Keep every staged copy inside the test's own tmp_path, and reset the root.

    The staging root is process-global by design (a copy must outlive the request
    that made it), so without this one test's copies would be visible to the
    next, and the age-reap test could delete another test's file.
    """
    staging = tmp_path / "staging"
    staging.mkdir()
    # tempfile caches gettempdir() at first use, so setting TMPDIR is not enough
    # once anything in the process has already made a temp file.
    monkeypatch.setattr(tempfile, "tempdir", str(staging))
    monkeypatch.setattr(upload_staging, "_root", None)
    yield
    monkeypatch.setattr(upload_staging, "_root", None)


@pytest.fixture
def location(tmp_path):
    """An allowed upload location holding one file."""
    loc = tmp_path / "receipts"
    loc.mkdir()
    (loc / "lunch.png").write_bytes(b"original-bytes")
    return loc


def _found(*nodes):
    return {"total_count": len(nodes), "elements": list(nodes)}


def _file_input(node_id=None, **attrs):
    return {"tag": "input", "id": node_id, "classes": [],
            "attributes": {"type": "file", **attrs}, "text": "Attach a receipt"}


def _gate(location, file_path, **extra):
    rules = BrowdenAccessRuleSet({
        "upload-file": {"*": {"paths": [".*"], "label": ".*"}},
        "allowed_upload_locations": [str(location)],
        **extra,
    })
    return upload_file_gate(rules, str(file_path))


# -- the bytes are browden's own ---------------------------------------------

def test_the_admitted_bytes_are_captured_not_merely_referenced(location):
    """The whole point: editing the original after admission cannot change what is sent."""
    gate = _gate(location, location / "lunch.png")
    gate.check_page(PAGE)
    staged = gate.admitted.path

    # The racing writer: replace the contents entirely, after the verdict.
    (location / "lunch.png").write_bytes(b"swapped-for-something-else-entirely")

    assert staged.read_bytes() == b"original-bytes"
    assert gate.admitted.origin == location / "lunch.png"


def test_the_copy_keeps_the_basename_the_page_will_show(location):
    gate = _gate(location, location / "lunch.png")
    gate.check_page(PAGE)
    assert gate.admitted.path.name == "lunch.png"


def test_the_copy_is_private_to_browden(location):
    """0700 directories and a 0600 file: nobody else on the host can read the copy.

    browden has just read a file the operator allowed and written it somewhere
    else; that somewhere must not be more widely readable than the original was.
    """
    gate = _gate(location, location / "lunch.png")
    gate.check_page(PAGE)
    staged = gate.admitted.path

    assert stat.S_IMODE(staged.stat().st_mode) == 0o600
    assert stat.S_IMODE(staged.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(upload_staging.staging_root().stat().st_mode) == 0o700


def test_two_uploads_of_the_same_basename_do_not_collide(location):
    (location / "sub").mkdir()
    (location / "sub" / "lunch.png").write_bytes(b"the-other-one")

    first = _gate(location, location / "lunch.png")
    first.check_page(PAGE)
    second = _gate(location, location / "sub" / "lunch.png")
    second.check_page(PAGE)

    assert first.admitted.path != second.admitted.path
    assert first.admitted.path.read_bytes() == b"original-bytes"
    assert second.admitted.path.read_bytes() == b"the-other-one"


# -- a name that became a symlink after the containment check ----------------

def test_a_final_component_that_became_a_symlink_is_refused(location, tmp_path, monkeypatch):
    """O_NOFOLLOW: the gate resolved a regular file, the name now points elsewhere.

    ``resolve_upload_path`` is stubbed to skip resolution, which is what the race
    looks like from the open's point of view: containment was judged on a path
    whose last component is *now* a symlink out of the allowed location. Without
    O_NOFOLLOW the bytes of the target would be read and shipped.
    """
    secret = tmp_path / "id_rsa"
    secret.write_bytes(b"PRIVATE KEY")
    victim = location / "lunch.png"
    victim.unlink()
    victim.symlink_to(secret)

    monkeypatch.setattr("browden.mcp.validator.write_gates.resolve_upload_path",
                        lambda p: Path(p).expanduser())

    gate = _gate(location, victim)
    with pytest.raises(ValidationError, match="is a symbolic link"):
        gate.check_page(PAGE)
    assert gate.admitted._path is None, "nothing may be admitted"


def test_nothing_is_staged_when_the_open_is_refused(location, tmp_path, monkeypatch):
    secret = tmp_path / "id_rsa"
    secret.write_bytes(b"PRIVATE KEY")
    victim = location / "lunch.png"
    victim.unlink()
    victim.symlink_to(secret)
    monkeypatch.setattr("browden.mcp.validator.write_gates.resolve_upload_path",
                        lambda p: Path(p).expanduser())

    with pytest.raises(ValidationError):
        _gate(location, victim).check_page(PAGE)

    root = upload_staging._root
    assert root is None or not any(root.iterdir()), "a refused upload must leave no copy"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_a_fifo_is_refused_rather_than_blocking_the_request(location):
    """A FIFO in an allowed location must not hang the open waiting for a writer.

    The open is O_NONBLOCK for exactly this; fstat then refuses it on its type.
    Without the flag this test would not fail, it would never finish.
    """
    fifo = location / "pipe.png"
    os.mkfifo(fifo)
    gate = _gate(location, fifo)
    with pytest.raises(ValidationError, match="not an existing regular file"):
        gate.check_page(PAGE)


def test_a_directory_is_still_refused(location):
    d = location / "folder"
    d.mkdir()
    with pytest.raises(ValidationError, match="not an existing regular file"):
        _gate(location, d).check_page(PAGE)


def test_a_missing_file_keeps_its_plain_message(location):
    with pytest.raises(ValidationError, match="not an existing regular file"):
        _gate(location, location / "nope.png").check_page(PAGE)


# -- the cap holds against a file that grows ---------------------------------

def test_the_copy_is_bounded_independently_of_the_earlier_size_check(tmp_path):
    """stage() refuses mid-copy, so growth after the fstat cannot ride past the cap.

    Called directly with a small cap, because that is what "the file got bigger
    between the fstat and the read" looks like to the copy: more bytes arrive
    than the check accounted for.
    """
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 5000)
    fd = upload_staging.open_for_upload(big)
    try:
        with pytest.raises(upload_staging.StagingError, match="grew past the 100-byte upload cap"):
            upload_staging.stage(fd, "big.bin", max_bytes=100)
    finally:
        os.close(fd)
    root = upload_staging._root
    assert root is None or not any(root.iterdir()), "a refused copy leaves nothing behind"


def test_a_file_within_the_cap_copies_whole(tmp_path):
    payload = os.urandom(3 * (1 << 20) + 17)  # spans several copy chunks
    src = tmp_path / "video.mp4"
    src.write_bytes(payload)
    fd = upload_staging.open_for_upload(src)
    try:
        staged = upload_staging.stage(fd, "video.mp4", max_bytes=len(payload))
    finally:
        os.close(fd)
    assert staged.read_bytes() == payload


# -- lifetime ----------------------------------------------------------------

def test_a_refusal_at_the_element_check_discards_the_copy(location):
    """The page check stages; the element check can still refuse on a smaller cap.

    Nothing has reached the browser at that point, so the copy goes immediately
    rather than waiting for the age reap.
    """
    gate = _gate(location, location / "lunch.png",
                 **{"upload-file": {"*": {"paths": [".*"], "label": "^never-matches$"}}})
    gate.check_page(PAGE)
    staged = gate.admitted.path
    assert staged.exists()

    with pytest.raises(ValidationError):
        gate.check_element(PAGE, "#f", _found(_file_input(node_id="f")))

    assert not staged.exists(), "a refused upload must not leave its copy behind"
    assert not staged.parent.exists()


def test_a_successful_upload_keeps_its_copy_for_chrome_to_read(location):
    """Deliberately NOT cleaned up when the call returns.

    ``send_keys`` only sets the input's file list — Chrome reads the bytes when
    the form is submitted, after the tool call has returned. Deleting the copy
    here would break every real upload, which is why the lifetime is the age
    reap and process exit instead.
    """
    gate = _gate(location, location / "lunch.png")
    gate.check_page(PAGE)
    gate.check_element(PAGE, "#f", _found(_file_input(node_id="f")))
    assert gate.admitted.path.exists()


def test_the_reap_removes_old_copies_and_keeps_fresh_ones(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"a")

    def staged():
        fd = upload_staging.open_for_upload(src)
        try:
            return upload_staging.stage(fd, "a.bin", max_bytes=CAP)
        finally:
            os.close(fd)

    old = staged()
    fresh = staged()
    # Age the first one's request directory past the cutoff.
    long_ago = time.time() - (upload_staging.MAX_STAGED_AGE_SECONDS + 60)
    os.utime(old.parent, (long_ago, long_ago))

    assert upload_staging.reap_old() == 1
    assert not old.exists()
    assert fresh.exists()


def test_staging_a_new_upload_reaps_on_the_way_in(tmp_path):
    """The reap has no timer of its own; it rides on the next upload."""
    src = tmp_path / "a.bin"
    src.write_bytes(b"a")
    fd = upload_staging.open_for_upload(src)
    try:
        old = upload_staging.stage(fd, "a.bin", max_bytes=CAP)
    finally:
        os.close(fd)
    long_ago = time.time() - (upload_staging.MAX_STAGED_AGE_SECONDS + 60)
    os.utime(old.parent, (long_ago, long_ago))

    fd = upload_staging.open_for_upload(src)
    try:
        upload_staging.stage(fd, "a.bin", max_bytes=CAP)
    finally:
        os.close(fd)
    assert not old.exists()


def test_discard_refuses_to_delete_outside_the_staging_root(tmp_path):
    """Housekeeping must never become an arbitrary-delete primitive."""
    outsider = tmp_path / "precious"
    outsider.mkdir()
    (outsider / "file.txt").write_bytes(b"keep me")
    upload_staging.staging_root()  # make the root exist so the check is meaningful

    upload_staging.discard(outsider / "file.txt")

    assert (outsider / "file.txt").exists()
    assert outsider.exists()
