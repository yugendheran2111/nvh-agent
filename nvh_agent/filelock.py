"""Cross-process exclusive file lock (Windows ``msvcrt`` / POSIX ``fcntl``).

Used to serialise CalculiX runs started by separate MCP server processes (so
two solves do not oversubscribe the CPU threads) and to protect read-modify-
write cycles of the JSON artifact index. The lock is held on one byte of a
lock file and is released by the OS if the holding process dies.
"""

import os
import sys
import time
from pathlib import Path
from types import TracebackType

POLL_S = 0.2  # s between lock attempts


class LockTimeoutError(TimeoutError):
    """Raised when a lock is not acquired within the timeout."""


class FileLock:
    """Exclusive lock on ``path``; use as a context manager.

    Attributes:
        path: Lock file (created if missing).
        timeout_s: Longest wait in s (None waits forever).
        wait_s: Time spent waiting for the lock in s (set on entry).

    """

    def __init__(self, path: str | Path, timeout_s: float | None = None) -> None:
        """Prepare the lock; nothing is locked until ``acquire``."""
        self.path = Path(path)
        self.timeout_s = timeout_s
        self.wait_s = 0.0
        self._fd: int | None = None

    def _try_lock(self, fd: int) -> bool:
        """One non-blocking attempt; True if the lock was taken."""
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def acquire(self) -> float:
        """Wait for the lock.

        Returns:
            Wait time in s.

        Raises:
            LockTimeoutError: If ``timeout_s`` passes without getting the lock.

        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        t0 = time.perf_counter()
        while not self._try_lock(fd):
            waited = time.perf_counter() - t0
            if self.timeout_s is not None and waited >= self.timeout_s:
                os.close(fd)
                raise LockTimeoutError(
                    f"lock {self.path} still held by another process after {waited:.1f} s"
                )
            time.sleep(POLL_S)
        self._fd = fd
        self.wait_s = time.perf_counter() - t0
        return self.wait_s

    def release(self) -> None:
        """Release the lock (no-op if not held)."""
        if self._fd is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "FileLock":
        """Acquire the lock."""
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release the lock."""
        self.release()


class SlotLock:
    """Counting semaphore over ``slots`` lock files (``<stem>.lock``, ``<stem>-1.lock``, ...).

    With ``slots=1`` it behaves exactly like :class:`FileLock` on ``path``.
    Used to let a fixed number of ccx solves run at once across processes.

    Args:
        path: Lock file of slot 0; slot ``k`` uses ``<stem>-<k><suffix>``.
        slots: Number of holders allowed at once (>= 1).
        timeout_s: Longest wait in s (None waits forever).

    """

    def __init__(self, path: str | Path, slots: int = 1, timeout_s: float | None = None) -> None:
        """Prepare the slot locks; nothing is acquired yet."""
        if slots < 1:
            raise ValueError(f"slots={slots} must be >= 1")
        p = Path(path)
        self.paths = [p] + [p.with_name(f"{p.stem}-{k}{p.suffix}") for k in range(1, slots)]
        self.timeout_s = timeout_s
        self.wait_s = 0.0
        self.slot: int | None = None
        self._held: FileLock | None = None

    def acquire(self) -> float:
        """Take the first free slot; return the wait time in s.

        Raises:
            LockTimeoutError: If no slot frees up within ``timeout_s``.

        """
        t0 = time.perf_counter()
        while True:
            for k, path in enumerate(self.paths):
                lock = FileLock(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(path, os.O_RDWR | os.O_CREAT)
                if lock._try_lock(fd):
                    lock._fd = fd
                    self._held, self.slot = lock, k
                    self.wait_s = time.perf_counter() - t0
                    return self.wait_s
                os.close(fd)
            waited = time.perf_counter() - t0
            if self.timeout_s is not None and waited >= self.timeout_s:
                raise LockTimeoutError(
                    f"all {len(self.paths)} lock slot(s) {self.paths[0]} still held by other "
                    f"processes after {waited:.1f} s"
                )
            time.sleep(POLL_S)

    def release(self) -> None:
        """Release the held slot (no-op if none)."""
        if self._held is not None:
            self._held.release()
            self._held, self.slot = None, None

    def __enter__(self) -> "SlotLock":
        """Acquire a slot."""
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release the slot."""
        self.release()
