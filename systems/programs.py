"""subprocess.run and subprocess.Popen, looked up when they're called (2026-12-23), for use as defaults. A default of
subprocess.Popen itself is bound when its module loads, so a test that blocks programs by patching subprocess (the
command-routing probe, tests/command_router.py) never reached it: full test runs started the real frame editor and
desktop pet on the owner's screen. The players, first boot's recording and Wi-Fi start programs through these."""
from __future__ import annotations

import subprocess


def run(*args, **kwargs):
    return subprocess.run(*args, **kwargs)


def popen(*args, **kwargs):
    return subprocess.Popen(*args, **kwargs)
