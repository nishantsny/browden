"""The change signature hot-reload compares a config file by."""
from pathlib import Path

# ``(st_mtime, st_size)``, or None for a file that can't be stat'd (missing, unreadable).
FileSignature = tuple[float, int] | None


def file_signature(path: Path) -> FileSignature:
    """The change signature ``(st_mtime, st_size)`` of ``path``, or None if it can't be stat'd.

    Pairing size with mtime catches a same-second edit that leaves the file the
    same length but changed content — pure mtime can alias those on coarse
    filesystem timestamp resolution.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime, st.st_size)
