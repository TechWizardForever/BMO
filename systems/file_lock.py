"""A lock on a file that says "someone's already doing this" (2026-12-23, Windows Lite step 3): flock on Linux; on
Windows, which has no fcntl, a lock on the file's first byte (msvcrt). Either way it's let go when the file is closed
or the program holding it ends, so a crash never leaves it held."""
from __future__ import annotations

import os

if os.name == "nt":
    import msvcrt

    def try_lock(handle) -> bool:
        """True when this open file now holds the lock; False when another one does."""
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def try_lock(handle) -> bool:
        """True when this open file now holds the lock; False when another one does."""
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def unlock(handle) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)
