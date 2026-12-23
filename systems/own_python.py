"""BMO's own Python 3.12 (2026-12-22, the owner's OK): BMO's folder of packages (.venv) moved off the system's Python
onto the one installer/own_python.sh keeps in BMO's data folder, so a system upgrade can't take it away (Linux Mint 27
and Ubuntu 26.04 have only Python 3.14, and their upgrade removes the 3.12 the folder ran on).

After an update the new version does it in the background, never in BMO's way: a second folder (.venv.next) gets
BMO's exact packages and passes the self-test, then the two swap places, and BMO's parts pick it up as they restart
(the next wake, the next start). The old folder stays as .venv.system for a week, to go back to:
    python3 -m systems.own_python status | migrate | undo
Standard library only, so the system's own python3 (any version) can run it.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LOG = logging.getLogger("bemo-own-python")
NEED_FREE_GB = 6.0          # the new folder is about 4 GB; the old one stays a week
KEEP_OLD_DAYS = 7
STALE_LOCK_SECONDS = 3 * 3600
CORE_IMPORTS = "import numpy, cadquery, openpyxl, scipy, trimesh, piper, faster_whisper, openwakeword, pygame, pyaudio"


def venv_home(venv: Path) -> str:
    """Where a Python folder's interpreter lives (pyvenv.cfg's "home"), or "" when it can't be read."""
    try:
        for line in (Path(venv) / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "home":
                return value.strip()
    except OSError:
        pass
    return ""


def on_own_python(app: Path, data: Path) -> bool:
    home = venv_home(Path(app) / ".venv")
    return bool(home) and Path(home).resolve().is_relative_to((Path(data) / "python").resolve())


def own_python(app: Path, data: Path, run=subprocess.run) -> Path:
    """BMO's own Python (downloaded the first time); raises when it can't be had."""
    done = run(["bash", str(Path(app) / "installer" / "own_python.sh")], capture_output=True, text=True, timeout=1800,
               check=False, env=dict(os.environ, BEMO_DATA_DIR=str(data)))
    lines = (done.stdout or "").strip().splitlines()
    if done.returncode != 0 or not lines or not Path(lines[-1]).is_file():
        raise RuntimeError(f"BMO's own Python couldn't be set up: {(done.stderr or '').strip()[-300:]}")
    return Path(lines[-1])


def _packages(python: Path, app: Path, run) -> bool:
    """BMO's exact packages in the new folder; the coding extras too, as an update adds them (never required)."""
    for lock, extra, required in (("installer/build-tools.lock", [], True),
                                  ("installer/requirements.lock", ["--no-deps"], True),
                                  ("installer/coding-packages.lock", ["--no-deps"], False)):
        done = run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *extra, "-r",
                    str(app / lock)], capture_output=True, text=True, timeout=3600, check=False)
        if done.returncode != 0:
            LOG.warning("%s didn't install in BMO's own Python: %s", lock, (done.stderr or "").strip()[-300:])
            if required:
                return False
    return True


def _passes(python: Path, app: Path, run) -> bool:
    with tempfile.TemporaryDirectory(prefix="bemo-own-python-test-") as temp:
        env = dict(os.environ, BEMO_DATA_DIR=temp, SDL_AUDIODRIVER="dummy")
        for check in ([str(python), "-c", CORE_IMPORTS], [str(python), "self_test.py"]):
            done = run(check, cwd=app, capture_output=True, text=True, timeout=900, check=False, env=env)
            if done.returncode != 0:
                LOG.warning("BMO's own Python failed %s: %s", check[-1][:40], (done.stdout + done.stderr)[-400:])
                return False
    return True


def repoint(venv: Path, built_at: Path) -> int:
    """A folder built at `built_at` and moved to `venv`: its scripts' and settings' paths follow it. How many files."""
    changed = 0
    for path in [*sorted((venv / "bin").iterdir()), venv / "pyvenv.cfg"]:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # a program, not a script
        if str(built_at) in text:
            path.write_text(text.replace(str(built_at), str(venv)), encoding="utf-8")
            changed += 1
    return changed


class _Lock:
    """One move at a time (an update's, the installer's, by hand); a lock left by a crash goes stale."""

    def __init__(self, path: Path, clock=time.time):
        self.path, self.clock, self.held = Path(path), clock, False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.clock() - self.path.stat().st_mtime > STALE_LOCK_SECONDS:
                self.path.unlink()
        except OSError:
            pass
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            self.held = True
        except FileExistsError:
            self.held = False
        return self

    def __exit__(self, *exc):
        if self.held:
            self.path.unlink(missing_ok=True)


def _save(data: Path, record: dict) -> None:
    path = data / "install" / "own-python.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def migrate(app, data, run=subprocess.run, clock=time.time, free_gb=None) -> dict:
    """Move BMO's folder onto his own Python; {"ok": True} when it's there, else why not (nothing changed)."""
    app, data = Path(app), Path(data)
    venv, built, old = app / ".venv", app / ".venv.next", app / ".venv.system"
    with _Lock(data / "install" / "own-python.lock", clock) as lock:
        if not lock.held:
            return {"ok": False, "reason": "busy"}
        if on_own_python(app, data):
            if old.exists() and clock() - old.stat().st_mtime > KEEP_OLD_DAYS * 86400:
                shutil.rmtree(old, ignore_errors=True)  # a week on the new one: the old one goes
            return {"ok": True, "already": True}
        free = shutil.disk_usage(app).free / 1e9 if free_gb is None else free_gb
        if free < NEED_FREE_GB:
            return {"ok": False, "reason": "disk", "free_gb": round(free, 1)}
        try:
            python = own_python(app, data, run)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            return {"ok": False, "reason": "python", "detail": str(error)[-300:]}
        shutil.rmtree(built, ignore_errors=True)
        try:
            if run([str(python), "-m", "venv", str(built)], capture_output=True, text=True, timeout=600,
                   check=False).returncode != 0:
                return {"ok": False, "reason": "venv"}
            if not _packages(built / "bin" / "python", app, run):
                shutil.rmtree(built, ignore_errors=True)
                return {"ok": False, "reason": "packages"}
            if not _passes(built / "bin" / "python", app, run):
                shutil.rmtree(built, ignore_errors=True)
                return {"ok": False, "reason": "self-test"}
        except (subprocess.SubprocessError, OSError) as error:
            shutil.rmtree(built, ignore_errors=True)
            return {"ok": False, "reason": "stalled", "detail": str(error)[-300:]}
        before = venv_home(venv)
        if old.exists():
            shutil.rmtree(old)
        if venv.exists():
            venv.rename(old)
        built.rename(venv)
        repoint(venv, built)
        _save(data, {"moved_at": clock(), "from": before, "to": venv_home(venv)})
        LOG.info("BMO's folder is on his own Python now (%s); the old one is %s", venv_home(venv), old)
        return {"ok": True, "from": before, "to": venv_home(venv)}


def undo(app, data) -> dict:
    """Back to the folder on the system's Python, while it's still kept."""
    app = Path(app)
    venv, old, aside = app / ".venv", app / ".venv.system", app / ".venv.own-python"
    if not old.exists():
        return {"ok": False, "reason": "no old folder"}
    shutil.rmtree(aside, ignore_errors=True)
    if venv.exists():
        venv.rename(aside)
    old.rename(venv)
    shutil.rmtree(aside, ignore_errors=True)
    return {"ok": True, "to": venv_home(venv)}


def start_in_background(app, data) -> bool:
    """After an update: the move on a low-priority process of its own; False when there's nothing to do."""
    app, data = Path(app), Path(data)
    if on_own_python(app, data):
        return False
    log = data / "install" / "own-python.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as out:
        subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "systems.own_python", "migrate"], cwd=app,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                         env=dict(os.environ, BEMO_DATA_DIR=str(data)))
    return True


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    app = Path(__file__).resolve().parents[1]
    data = Path(os.environ.get("BEMO_DATA_DIR") or Path.home() / ".bemo")
    command = args[0] if args else "status"
    if command == "status":
        result = {"own_python": on_own_python(app, data), "home": venv_home(app / ".venv")}
    elif command == "migrate":
        result = migrate(app, data)
    elif command == "undo":
        result = undo(app, data)
    else:
        print(__doc__)
        return 2
    print(json.dumps(result))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
