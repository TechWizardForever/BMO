"""What the Supervisor is saying out loud right now: a timer, a reminder, an alarm, an alert, the radio's "stopped
answering" (hunt 2026-12-16). BMO's own speech never reaches his microphone, but these come from another process, so
heard in the few seconds after one of his answers they could have been taken for a request. The words and how long
they last are kept in a small file; BMO's main loop drops a phrase that matches while it's being said."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import config

PATH = Path(config.SUPERVISOR_RUNTIME_DIR) / "announcing.json"
MARGIN_SECONDS = 4.0  # Whisper finishes a moment after the speech does


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def mark(text: str, path: Path = PATH, clock=time.time) -> None:
    """Called just before the Supervisor speaks `text`."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"words": _words(text), "until": clock() + 6.0 + 0.5 * len(_words(text))}),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def heard_own(heard: str, path: Path = PATH, clock=time.time) -> bool:
    """Whether `heard` is the Supervisor's announcement, heard back through the microphone."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if clock() > float(data.get("until") or 0) + MARGIN_SECONDS:
        return False
    said, words = set(data.get("words") or []), _words(heard)
    return bool(words) and sum(map(said.__contains__, words)) >= max(2, 0.6 * len(words))
