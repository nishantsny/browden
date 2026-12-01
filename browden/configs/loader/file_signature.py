"""The change signature hot-reload compares a config file by."""
from pathlib import Path

# ``(st_mtime_ns, st_size, st_ino, st_dev, st_ctime_ns)``, or None for a file that
# can't be stat'd (missing, unreadable, an unusable path).
FileSignature = tuple[int, int, int, int, int] | None


def file_signature(path: Path) -> FileSignature:
    """The change signature of ``path``, or None if it can't be stat'd.

    mtime and size alone miss a same-size swap that keeps the old mtime: an
    ``os.replace`` of a temp file written by ``cp -p`` / ``rsync -t``, or any
    edit on a filesystem with coarse timestamps. That is the common edit to a
    list of document URLs, whose ids are all the same length — and a missed
    one can delay revoking a page. The inode and device change on a replace,
    and ctime changes on any write or replace and cannot be set back by the
    writer, so together they catch it.
    """
    try:
        st = path.stat()
    except (OSError, ValueError):   # ValueError: a NUL in the path
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino, st.st_dev, st.st_ctime_ns)
