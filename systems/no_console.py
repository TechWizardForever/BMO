"""No black console windows on Windows (2026-12-23). BMO runs there without a console (pythonw), so every console
program he starts (llama.cpp's server for his brain, ffplay for music, git for updates) would open a window of its
own. config.py installs this on Windows: each program BMO starts gets CREATE_NO_WINDOW unless its caller chose
creationflags itself. Windows programs (mpv, Dolphin, his own apps) show their windows as always."""
from __future__ import annotations

import subprocess

CREATE_NO_WINDOW = 0x08000000


def install(popen=subprocess.Popen) -> bool:
    """True when it was put in now; False when it already was."""
    if getattr(popen.__init__, "_bmo_no_console", False):
        return False
    original = popen.__init__

    def __init__(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    __init__._bmo_no_console = True
    popen.__init__ = __init__
    return True
