"""Saving a file whole or not at all: it's written to a new file beside it, flushed to the disk, then put in its place
in one step, so a freeze or a power cut in the middle leaves the old file, never half of the new one (this PC froze
twice in December 2026). A file that's already there keeps its permissions; a new one gets mode, or the usual ones.
One copy of what systems/projects.py, backup.py, tasks.py and supervisor.py each did their own way (2026-12-22).

On Windows (2026-12-23, found running the tests on Windows Python): a file's mode there is only "read-only or not", so
modes aren't copied (os.fchmod isn't in Python 3.12 there), and a file another program has open for a moment can't be
replaced until it's let go, so the swap is tried again for up to a second."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

WINDOWS = os.name == "nt"


def write_bytes(path, data: bytes, *, mode: int | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o7777
        except FileNotFoundError:
            pass
    tmp = path.with_name(f".bemo-write-{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as handle:
            handle.write(data)
            handle.flush()
            if mode is not None and not WINDOWS:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        _swap(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if WINDOWS:  # NTFS keeps its own record of the swap, and a folder can't be opened like a file there
        return
    # The folder's entry too, so a power cut right after can't lose the swap once the file itself is on the disk.
    try:
        folder = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except (AttributeError, OSError):
        pass


def _swap(tmp: Path, path: Path) -> None:
    for attempt in range(20 if WINDOWS else 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not WINDOWS or attempt == 19:
                raise
            time.sleep(0.05)


def write_text(path, text: str, *, mode: int | None = None, errors: str = "strict") -> None:
    write_bytes(path, text.encode("utf-8", errors=errors), mode=mode)


def write_json(path, value, *, mode: int | None = None) -> None:
    write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n", mode=mode)
