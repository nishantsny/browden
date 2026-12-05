"""A private, browden-owned copy of each admitted upload (issue #199).

Why a copy exists at all
------------------------
``upload_file``'s gate judges a file — that it sits inside an
``allowed_upload_locations`` directory, that it is a regular file, that it is
within the size cap — and then hands ChromeDriver a **path**. ``send_keys`` on an
``<input type=file>`` only *sets* the input's file list; Chrome opens the path and
reads the bytes later, when the page submits the form or a script reads the
``File``. Between those two moments the filesystem is free to change, and the path
is re-resolved by Chrome from scratch, so a party who can write inside an allowed
location could:

* append to the file and ship more than ``max_upload_bytes``, or
* replace it with a symlink to anything on disk, which Chrome would follow out of
  the allowed location entirely.

Validating harder at check time does not close either one: an ``O_NOFOLLOW``
open and an ``fstat`` describe the inode that was there *then*, while Chrome
follows the name *later*. Only sending bytes browden has already captured makes
the gate's verdict cover what is actually transmitted. So the admitted file is
copied here, and Chrome is handed the copy.

Both holes need write access inside an allowed location, and such a party could
equally copy the file it wants into that location and upload it within policy —
so this does not widen the boundary the gate draws ("nothing outside the allowed
locations"). It makes the cap and that boundary hold against a racing writer as
well as against honest mistakes.

Lifetime
--------
The copy **cannot** be removed when the tool call returns: that is before Chrome
has read it, so deleting it would break every real upload. It has to outlive the
request, and nothing in browden observes the form submit that consumes it.

So copies live under one 0700 root per process, each in its own 0700 subdirectory
(keeping the original basename, which is what the page sees as the filename), and
they are removed:

* when the process exits, via :func:`atexit`;
* opportunistically, on each new staging call, for any copy older than
  :data:`MAX_STAGED_AGE_SECONDS`.

The age reap is the bound on disk use, and it is a judgement call rather than a
guarantee: an upload set on an input and submitted more than that long
afterwards would find its copy gone and fail. An hour is far outside any
agent-driven flow, and failing a year-old staged upload is better than a server
whose disk fills with copies. Live disk use is bounded by roughly
``max_upload_bytes`` times the uploads in one reap window, which is why that cap
is the lever for an operator who cares.

Windows
-------
``O_NOFOLLOW`` does not exist there, so the open cannot refuse a symlinked final
component and that half degrades to the gate's pre-resolve check. The copy itself
— and therefore the size cap holding against a racing append, and the bytes being
browden's own — works the same on every platform.
"""
import atexit
import errno
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

from ...common.logger import logger

# A staged copy older than this is assumed consumed (or abandoned) and removed on
# the next staging call. See the lifetime note above for why this is a bound
# rather than a guarantee.
MAX_STAGED_AGE_SECONDS = 3600

# How much is copied at a time. Large enough not to syscall per kilobyte on a
# video, small enough not to hold a big buffer per upload.
_COPY_CHUNK_BYTES = 1 << 20

# The process's staging root, created on first use. Module-level because it is a
# property of the process, not of a request or a session: a request's copy must
# outlive the request, and the next request's reap needs to see it.
_root: "Path | None" = None


class StagingError(Exception):
    """A staged copy could not be made. The caller turns this into a refusal."""


def staging_root() -> Path:
    """The 0700 directory holding this process's staged copies, made on first use."""
    global _root
    if _root is None:
        # mkdtemp is 0700 by owner and atomic: no window in which the directory
        # exists with wider permissions, and no name an attacker can predict and
        # pre-create.
        _root = Path(tempfile.mkdtemp(prefix="browden-uploads-"))
        atexit.register(_discard_root)
        logger.info(f"Upload staging root: {_root}")
    return _root


def _discard_root() -> None:
    """Remove the whole staging root. Registered with atexit; never raises."""
    global _root
    if _root is None:
        return
    shutil.rmtree(_root, ignore_errors=True)
    _root = None


def reap_old(max_age_seconds: float = MAX_STAGED_AGE_SECONDS) -> int:
    """Remove staged copies older than ``max_age_seconds``. Returns how many went.

    Opportunistic and best-effort: a directory that cannot be removed is left for
    the next pass (and for the atexit sweep), because failing an upload over
    housekeeping would be the wrong trade.
    """
    if _root is None:
        return 0
    cutoff = time.time() - max_age_seconds
    removed = 0
    try:
        entries = list(_root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            removed += 1
    if removed:
        logger.info(f"Reaped {removed} staged upload(s) older than {max_age_seconds}s")
    return removed


def open_for_upload(path: Path) -> int:
    """Open ``path`` refusing a symlinked final component; returns a raw fd.

    ``O_NOFOLLOW`` is the point: the gate has already resolved the whole chain and
    checked containment, but between that resolve and this open the final
    component could have become a symlink pointing out of the allowed location.
    Opening with it refuses that outright rather than reading through it.

    ``O_NONBLOCK`` guards the other shape of the same problem: if the name has
    become a FIFO, a plain open would *block here forever* waiting for a writer,
    hanging the request. The fd is checked with ``fstat`` by the caller, so a FIFO
    is then refused on its type — this only makes sure the refusal is reached.

    Raises ``OSError``; the caller turns it into a refusal.
    """
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    # Absent on Windows: there the gate's pre-resolve check is all there is
    # against a symlinked final component. The copy below is unaffected.
    flags |= getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    return os.open(path, flags)


def stage(fd: int, basename: str, max_bytes: int) -> Path:
    """Copy ``fd``'s contents into a private 0700 directory; return the copy's path.

    ``fd`` must already have been checked (regular file, within the cap) by the
    caller. The copy is bounded independently anyway, at ``max_bytes``: a file
    that grows between the ``fstat`` and this read must not get past the cap just
    because the check happened first. One byte over and the upload is refused.

    The copy keeps ``basename``, because that is the filename the page sees.

    Raises :class:`StagingError`; nothing is left behind when it does.
    """
    reap_old()
    root = staging_root()
    # One directory per request, so two uploads of files with the same basename
    # cannot collide, and so a single rmtree cleans one request up.
    request_dir = Path(tempfile.mkdtemp(dir=root))
    destination = request_dir / basename
    copied = 0
    try:
        # O_EXCL: the destination is inside a directory only this process can
        # reach, so this is belt-and-braces against ever writing through
        # something that already exists there.
        out_fd = os.open(destination,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0),
                         stat.S_IRUSR | stat.S_IWUSR)
        try:
            while True:
                chunk = os.read(fd, _COPY_CHUNK_BYTES)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > max_bytes:
                    raise StagingError(
                        f"{basename!r} grew past the {max_bytes}-byte upload cap while "
                        f"being copied ({copied} bytes read) — refusing to upload")
                os.write(out_fd, chunk)
        finally:
            os.close(out_fd)
    except StagingError:
        shutil.rmtree(request_dir, ignore_errors=True)
        raise
    except OSError as e:
        shutil.rmtree(request_dir, ignore_errors=True)
        if e.errno == errno.EAGAIN:
            # O_NONBLOCK on something with no data ready and no writer. A regular
            # file never does this, so the name is not what fstat said it was.
            raise StagingError(
                f"{basename!r} could not be read as a regular file — refusing to upload"
            ) from None
        raise StagingError(f"could not copy {basename!r} for upload: {e}") from None
    return destination


def discard(staged_path: Path) -> None:
    """Remove one staged copy and its request directory. Never raises.

    Used when a request fails *after* staging, so a refused upload leaves nothing
    behind. A successful upload's copy is not discarded here — Chrome has not read
    it yet (see the lifetime note) — and goes on the age reap instead.
    """
    try:
        parent = staged_path.parent
        if _root is not None and parent.parent == _root:
            shutil.rmtree(parent, ignore_errors=True)
    except Exception as e:  # pragma: no cover - housekeeping must never propagate
        logger.warning(f"Failed to discard staged upload {staged_path}: {e}")
