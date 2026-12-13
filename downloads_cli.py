#!/usr/bin/env python3
"""BMO's brain downloads (installer plan, milestone I4): Main first, the game player and screensavers, the rest, the benchmark.

  status    how far it got, in BMO's words
  start     start the background downloader (does nothing if it is running or everything is done)
  run       the downloader itself (started by BMO; one at a time)
"""
from __future__ import annotations

import argparse
import fcntl
import sys
import time

from systems import downloads


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("status", "start", "run"), nargs="?", default="status")
    args = parser.parse_args(argv)
    if args.command == "status":
        print(downloads.report(downloads.DownloadState()))
        return 0
    if args.command == "start":
        print("Downloader started." if downloads.start_in_background() else "Nothing to start.")
        return 0
    path = downloads.lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("Another downloader is already running.")
            return 0
        from systems.wifi import online
        ok = downloads.run_all(downloads.DownloadState(), benchmark=downloads.simple_benchmark,
                               extras=downloads.EXTRAS, online=online)
        print("All done." if ok else "Something didn't download; the install screen says what.")
        if ok:
            _restart_for_engine()
        return 0 if ok else 1


def _restart_for_engine(wait=time.sleep, hours: float = 24.0) -> bool:
    """The engine was just built and the running Supervisor started without it: BMO's service restarts once, the
    next time he's asleep, so his brains run on it (systems/vision_upgrade.py). The last thing this process does."""
    import config
    from systems import vision_upgrade
    from systems.supervisor import SupervisorClient
    if not vision_upgrade.engine_installed() or vision_upgrade.engine_answering():
        return False
    client = SupervisorClient(config.SUPERVISOR_SOCKET_PATH, timeout=3.0)

    def bemo_running() -> bool:
        try:
            return bool(client.status().get("bemo_running"))
        except Exception:
            return True  # no answer: don't restart blind
    for _ in range(int(hours * 60)):
        if vision_upgrade.restart_for_engine(bemo_running):
            print("Restarting BMO's service to run his new engine.", flush=True)
            return True
        wait(60)
    return False


if __name__ == "__main__":
    sys.exit(main())
