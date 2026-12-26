"""BMO on Windows (Lite, 2026-12-23): what his Start menu entry and his start at sign-in run, with pythonw (no console
window). It starts his Supervisor, asleep until "Hey BMO" as on Linux (--awake: his face up straight away). When his
Supervisor is running already, --awake wakes him and a plain start does nothing. The Supervisor runs on python.exe
with no console window, printing to logs\\windows-start.log: under pythonw there's nowhere to print, and his face
needs somewhere to write if it crashes (faulthandler). His tools go on PATH when config loads. installer/
windows_setup.py makes the entries; on Linux start.sh does this.

    pythonw.exe bmo_windows.pyw [--awake] [--after PID]

Before starting him, with nothing of his running (Windows keeps a running program's files locked): an update to
finish (systems/windows_update.py), else any pinned download a release changed or a start missed. --after: the
Supervisor that asked for this, finishing an update; it's waited for first.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CREATE_NO_WINDOW = 0x08000000
LOG_LIMIT = 5_000_000   # bytes: past this the log starts over at the next start, the last one kept as .old
ANSWER_SECONDS = 120    # a start waits this long for the new Supervisor to answer, so a second start finds him


def console_python(python: str = sys.executable) -> str:
    """python.exe beside pythonw.exe, for programs that need somewhere to print."""
    path = Path(python)
    console = path.with_name("python.exe")
    return str(console) if path.name.lower() == "pythonw.exe" and console.exists() else python


def open_log(logs: Path):
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "windows-start.log"
    if log.exists() and log.stat().st_size > LOG_LIMIT:
        os.replace(log, logs / "windows-start.old.log")
    return open(log, "ab")


def log_line(logs: Path):
    """The launcher's own lines, in the start log beside the Supervisor's."""
    def write(text: str) -> None:
        try:
            logs.mkdir(parents=True, exist_ok=True)
            with open(logs / "windows-start.log", "a", encoding="utf-8") as out:
                out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} launcher: {text}\n")
        except OSError:
            pass
    return write


def wait_gone(pid: int, timeout: float = 120.0) -> None:
    import psutil
    try:
        psutil.wait_procs([psutil.Process(pid)], timeout=timeout)
    except psutil.Error:   # gone already
        pass


def before_start(log, updater=None, finish=None, install_missing=None, left_behind=None) -> None:
    from systems import windows_install, windows_jobs, windows_update
    # A face or engine left by a Supervisor that stopped without ending them holds the microphone, gigabytes and
    # files an update replaces (2026-12-24; his Supervisor ends them with him from 1.46.1 on)
    ended = (left_behind or windows_jobs.end_left_behind)(windows_install.HOME)
    if ended:
        log(f"ended {ended} of his programs that a Supervisor before had left running")
    updater = updater or windows_update.updater_for()
    if windows_update.due(updater):
        (finish or windows_update.finish)(updater, log=log)
    else:
        (install_missing or windows_install.install_missing)(log=log)


def main(argv=None, popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic, prepare=before_start) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    awake = "--awake" in argv
    os.environ.setdefault("PYTHONUTF8", "1")   # text in UTF-8 as on Linux, not the Windows code page, printing too
    if "--after" in argv:
        wait_gone(int(argv[argv.index("--after") + 1]))
    import config
    from systems import file_lock
    from systems.supervisor import SupervisorClient
    running = SupervisorClient(config.SUPERVISOR_SOCKET_PATH)
    lock_path = Path(config.SUPERVISOR_RUNTIME_DIR) / "windows-start.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as lock:
        while not file_lock.try_lock(lock):   # another start is bringing him up: wait for it, then find him
            sleep(0.5)
        if awake:   # clicked in the Start menu: Windows lets this come to the front, and this passes it on to his face
            from systems.adapters import windows_desktop
            windows_desktop.let_the_next_one_forward()
        try:
            if running.available():
                if awake:
                    running.start_bemo("the Start menu")
                return 0
            log = log_line(Path(config.SUPERVISOR_LOG_DIR))
            try:
                prepare(log)
            except Exception as exc:   # whatever went wrong getting ready, BMO still starts
                from systems.quiet_failures import noted
                noted("bmo_windows.before_start")
                log(f"getting ready didn't work: {exc!r}")
            python = console_python()
            # Always with his "Hey BMO" listener: one started awake had none, so once his face was closed he couldn't be
            # woken until the next sign-in (the Windows test, 2026-12-25). --awake brings his face up at once too.
            command = [python, "supervisor.py", "run", "--standby", *(["--awake"] if awake else []), "--", python,
                       "__init__.py"]
            with open_log(Path(config.SUPERVISOR_LOG_DIR)) as log:
                child = popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=CREATE_NO_WINDOW)
            deadline = clock() + ANSWER_SECONDS
            while child.poll() is None and not running.available() and clock() < deadline:
                sleep(0.5)
            return 0 if child.poll() is None else 1
        finally:
            file_lock.unlock(lock)


if __name__ == "__main__":
    raise SystemExit(main())
