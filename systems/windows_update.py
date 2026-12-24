"""The rest of an update on Windows, at BMO's restart (2026-12-23). Windows keeps a running program's files locked, so
an update whose packages change can't replace the ones BMO has open, and a newer download (llama.cpp, ffmpeg) can't
replace one in use. The updater (systems/updates.py) checks the signature, backs up and checks the new version out,
then BMO stops altogether; his launcher (bmo_windows.pyw) runs this before anything of his starts again: the new
package lists, the new pinned downloads, the self-test. Then the new version is checked at its first start as on
Linux. Anything here failing puts the version before back, which BMO says at his next start."""
from __future__ import annotations

from pathlib import Path


def updater_for(python: str | None = None):
    """BMO's updater, its programs on python.exe (the launcher itself is pythonw, with nowhere to print)."""
    import config
    import os
    from systems.updates import Updater
    if python is None:
        import sys
        console = Path(sys.executable).with_name("python.exe")
        python = str(console) if console.is_file() else sys.executable
    return Updater(Path(config.APP_ROOT), Path(config.DATA_ROOT),
                   remote=os.environ.get("BEMO_UPDATE_REMOTE", "origin"), python=python)


def due(updater) -> bool:
    record = updater.state()
    from systems.updates import INSTALLING
    return record.get("status") == INSTALLING and bool(record.get("finish_at_start"))


def finish(updater, *, install_missing=None, log=None) -> dict:
    """{'ok': True} once the new version's packages, downloads and self-test are in and it's waiting for its first
    start; else {'ok': False, 'reason': ..., 'rolled_back': ...}."""
    from systems.updates import VERIFYING
    import subprocess
    log = log or (lambda text: None)
    record = updater.state()
    previous, new = record.get("from"), record.get("to_ref") or record.get("to")
    try:
        log(f"Finishing the update to {record.get('to')}: packages")
        if not updater._packages(previous, new):
            return _back(updater, record, "packages", "the new package list didn't install", log)
        log("Finishing the update: downloads")
        if install_missing is None:
            from systems.windows_install import install_missing
        install_missing(log=log)   # one that doesn't come now is tried again at the next start
        log("Finishing the update: self-test")
        if not updater._self_test():
            return _back(updater, record, "self-test", "the new version failed its self-test", log)
    except (subprocess.TimeoutExpired, OSError):
        return _back(updater, record, "stalled", "a step of it stopped answering", log)
    record.pop("finish_at_start", None)
    record["status"] = VERIFYING
    updater.save(record)
    log(f"Update to {record.get('to')} ready for its first start")
    return {"ok": True, "tag": record.get("to")}


def _back(updater, record, reason: str, spoken: str, log) -> dict:
    log(f"The update didn't finish ({spoken}): going back to the version before")
    record.pop("finish_at_start", None)
    return {"ok": False, "reason": reason, "rolled_back": updater.roll_back(record, spoken)}
