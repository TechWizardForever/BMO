"""Saving a file whole or not at all: it's written to a new file beside it, flushed to the disk, then put in its place
in one step, so a freeze or a power cut in the middle leaves the old file, never half of the new one (this PC froze
twice in December 2026). A file that's already there keeps its permissions; a new one gets mode, or the usual ones.
One copy of what systems/projects.py, backup.py, tasks.py and supervisor.py each did their own way (2026-12-22)."""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path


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
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    # The folder's entry too, so a power cut right after can't lose the swap once the file itself is on the disk.
    try:
        folder = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except (AttributeError, OSError):
        pass


def write_text(path, text: str, *, mode: int | None = None, errors: str = "strict") -> None:
    write_bytes(path, text.encode("utf-8", errors=errors), mode=mode)


def write_json(path, value, *, mode: int | None = None) -> None:
    write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n", mode=mode)
