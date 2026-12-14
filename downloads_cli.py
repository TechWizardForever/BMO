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
        from systems import vision_upgrade
        heavy_before = vision_upgrade.heavy_coding_installed()
        ok = downloads.run_all(downloads.DownloadState(), benchmark=downloads.simple_benchmark,
                               extras=downloads.wanted_extras(), online=online)
        print("All done." if ok else "Something didn't download; the install screen says what.")
        if ok:
            # Heavy Coding shows up once BMO starts again with its brain here: the same restart, while he's asleep.
            _restart_for_engine(new_brain=not heavy_before and vision_upgrade.heavy_coding_installed())
        return 0 if ok else 1


def _restart_for_engine(wait=time.sleep, hours: float = 24.0, new_brain: bool = False) -> bool:
    """The engine was just built and the running Supervisor started without it, or a brain came that BMO only lists
    when he starts (Heavy Coding): BMO's service restarts once, the next time he's asleep (systems/vision_upgrade.py).
    The last thing this process does."""
    import config
    from systems import vision_upgrade
    from systems.supervisor import SupervisorClient
    if not vision_upgrade.engine_installed() or (vision_upgrade.engine_answering() and not new_brain):
        return False
    client = SupervisorClient(config.SUPERVISOR_SOCKET_PATH, timeout=3.0)

    def bemo_running() -> bool:
        try:
            return bool(client.status().get("bemo_running"))
        except Exception:
            return True  # no answer: don't restart blind
    for _ in range(int(hours * 60)):
        if vision_upgrade.restart_for_engine(bemo_running, new_brain=new_brain):
            print("Restarting BMO's service to run his new engine.", flush=True)
            return True
        wait(60)
    return False


if __name__ == "__main__":
    sys.exit(main())
