"""Files: locks that processes share, and atomic replacement.

`FileSession` and `FileMemory` keep their content in JSON files that several
processes may use at once. `locked` holds a lock file while a block runs, and
`replace` gives a file new content atomically, after aisuite's
`FileStateStore`.

Typical usage:

    with files.locked(lock_path, timeout=30.0):
        content = read(path)
        files.replace(path, change(content))
"""

from collections.abc import Iterator
import contextlib
import os
import pathlib
import sys
import tempfile
import time

if sys.platform == "win32":
    import msvcrt  # pylint: disable=import-error
else:
    import fcntl  # pylint: disable=import-error


@contextlib.contextmanager
def locked(path: pathlib.Path, timeout: float) -> Iterator[None]:
    """Holds a lock file while the block runs.

    Processes and threads that lock the same file run their blocks one at a
    time. The operating system releases the lock if a process dies.

    Args:
        path: The lock file, which the lock creates, folders included.
        timeout: How many seconds to wait for another holder.

    Yields:
        Nothing, once the lock is held.

    Raises:
        TimeoutError: Another holder kept the lock for `timeout` seconds.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock_file:
        deadline = time.monotonic() + timeout
        while not _try_lock(lock_file.fileno()):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Could not lock {path} within {timeout} seconds."
                )
            time.sleep(0.01)
        try:
            yield
        finally:
            _unlock(lock_file.fileno())


def replace(path: pathlib.Path, text: str) -> None:
    """Gives a file new content atomically.

    Writes a temporary file beside the file and renames it over the file, so
    readers see the old content or the new, never part of either.

    Args:
        path: The file, whose folder must exist.
        text: The new content, which the file gets in UTF-8.
    """
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)
        raise


if sys.platform == "win32":

    def _try_lock(descriptor: int) -> bool:
        """Locks a file's first byte if no one holds it; returns success."""
        os.lseek(descriptor, 0, os.SEEK_SET)
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(descriptor: int) -> None:
        """Unlocks a file's first byte."""
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)

else:

    def _try_lock(descriptor: int) -> bool:
        """Locks a file if no one holds it; returns success."""
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(descriptor: int) -> None:
        """Unlocks a file."""
        fcntl.flock(descriptor, fcntl.LOCK_UN)
