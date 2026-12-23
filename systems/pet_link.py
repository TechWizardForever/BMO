"""What BMO's desktop pet hears from BMO (roadmap #5, 2026-12-22): the mouth his face is showing while he talks.

The face writes its mouth frame to one tiny file in the session's memory-only folder (XDG_RUNTIME_DIR) when it
changes, and every half second while he talks; the pet reads it ten times a second. A file older than a second means
he stopped (or BMO isn't running), so a BMO that quits mid-word doesn't leave the pet talking.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

RESTING = 1        # render.py's MOUTH_FRAMES[1], Mouth_Small: the closed mouth between words
FRESH_SECONDS = 1.0
# The face's mouths (render.py MOUTH_FRAMES order) and the pet's three: small, open, wide
_PET_MOUTH = {0: "talk-1", 1: "talk-1", 2: "talk-3", 3: "talk-3", 4: "talk-1", 5: "talk-3", 6: "talk-2", 7: "talk-2",
              8: "talk-3", 9: "talk-3"}


def path() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / "bemo-mouth"


class Teller:
    """The face's side: tell(frame) every frame it draws; it writes only when there's something new to say."""

    def __init__(self, where: Path | None = None, clock=time.monotonic):
        self.where, self.clock = where, clock
        self._last, self._at = None, 0.0

    def tell(self, frame: int) -> None:
        now = self.clock()
        if frame == self._last and (frame == RESTING or now - self._at < FRESH_SECONDS / 2):
            return
        try:
            (self.where or path()).write_text(str(int(frame)))
        except (OSError, ValueError):
            return
        self._last, self._at = frame, now


def heard(where: Path | None = None, now: float | None = None) -> int | None:
    """The mouth frame BMO's face showed in the last second, or None when he isn't talking."""
    target = where or path()
    try:
        if (time.time() if now is None else now) - target.stat().st_mtime > FRESH_SECONDS:
            return None
        frame = int(target.read_text().strip() or RESTING)
    except (OSError, ValueError):
        return None
    return None if frame == RESTING else frame


def pet_mouth(frame: int) -> str:
    """Which of the pet's talking frames matches the face's mouth."""
    return _PET_MOUTH.get(int(frame), "talk-2")
