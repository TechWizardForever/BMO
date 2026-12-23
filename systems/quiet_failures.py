"""A failure BMO carries on past still leaves a line in the log (2026-12-22: 114 places caught any error and said
nothing, so a fault only showed up later as quietly wrong behavior). Only where and what kind, never the error's own
words, which can hold what was said: the log keeps commands, timings and numbers (2026-10-20). At most one line a minute
from each place, so a fault in a loop can't fill the log."""
from __future__ import annotations

import sys
import threading
import time

from loguru import logger

EVERY_SECONDS = 60.0
_last: dict[str, float] = {}
_lock = threading.Lock()


def noted(where: str) -> None:
    """First thing in an except block that carries on: which place, what kind of error, and the line it came from."""
    try:
        kind, _, trace = sys.exc_info()
        now = time.monotonic()
        with _lock:
            if now - _last.get(where, -EVERY_SECONDS) < EVERY_SECONDS:
                return
            _last[where] = now
        logger.debug("Carried on past {} in {} (line {})", kind.__name__ if kind else "an error", where,
                     trace.tb_lineno if trace is not None else 0)
    except Exception:  # noting it must never be what goes wrong
        pass
