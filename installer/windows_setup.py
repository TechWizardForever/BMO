"""BMO Lite's installer on Windows, the Python part (2026-12-23). install-windows.cmd fetches git and uv, copies BMO
from GitHub at his newest signed release, makes his Python, and runs this with it:

    python installer\\windows_setup.py install      everything, or whatever is missing (again to finish or repair)
    python installer\\windows_setup.py status       what's in
    python installer\\windows_setup.py uninstall    BMO off this PC; his memories stay unless --everything

Install: his packages at the tested versions (requirements.lock, then windows.lock, with --no-deps as on Linux), the
pinned downloads (systems/windows_install.py), the "Hey BMO" detector, the speech models, then BMO in the Start menu
with his own apps, starting when this person signs in (no automatic login), and in Windows' list of apps, where he
can be uninstalled. Everything is for this person only: no administrator needed. Nothing here runs on Linux.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))

from systems import windows_install  # noqa: E402  (standard library only: it works before the packages are in)

HOME = windows_install.HOME
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\BMO"
NAME = "BMO"
PUBLISHER = "TechWizardForever"   # under his name in Windows' list of apps (the owner's choice, 2026-12-24)
WAKE_WORD = ("hey_bmo.onnx", "melspectrogram.onnx", "embedding_model.onnx")
VIDEO_FOLDERS = ("Movies", "TV Shows")   # in Videos: BMO's movies and shows are read from these (systems/media.py)
MADE_FOLDERS = HOME / "made-folders.json"   # the ones made here, taken away again on uninstall while still empty
DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW, CREATE_BREAKAWAY_FROM_JOB = 0x8, 0x200, 0x08000000, \
    0x01000000


def say(text: str = "") -> None:
    print(text, flush=True)


def size_text(size: int) -> str:
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{round(size / 1e6)} MB" if size >= 1e6 else f"{max(1, round(size / 1e3))} KB"


def pythonw(python: str = sys.executable) -> str:
    quiet = Path(python).with_name("pythonw.exe")
    return str(quiet) if quiet.exists() else python


def start_menu(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Microsoft" / "Windows" / "Start Menu" / \
        "Programs"


def retried(argv: list[str], tries: int, what: str, run=subprocess.run, sleep=time.sleep) -> None:
    for attempt in range(1, tries + 1):
        if run(argv, cwd=str(CODE)).returncode == 0:
            return
        if attempt < tries:
            sleep(10 * attempt)
    raise SystemExit(f"{what} didn't work after {tries} tries. Run the installer again: it goes on from there.")


def install_packages(python: str = sys.executable, run=subprocess.run, sleep=time.sleep) -> None:
    say("Installing BMO's Python packages (exact versions)...")
    pip = [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    lists = CODE / "installer"
    for extra, name in (([], "build-tools.lock"), (["--no-deps"], "requirements.lock"),
                        (["--no-deps"], "windows.lock")):
        retried(pip + extra + ["-r", str(lists / name)], 4, "Installing BMO's Python packages", run, sleep)


class Progress:
    """One line per download, its percent going up in steps of 5."""

    def __init__(self, out=sys.stdout):
        self.out, self.shown = out, -1

    def __call__(self, piece, have: int) -> None:
        percent = min(100, int(have * 100 / max(1, piece.size)))
        if percent // 5 != self.shown // 5:
            self.shown = percent
            self.out.write(f"\r  {percent}% of {size_text(piece.size)}")
            self.out.flush()


def install_pieces(install=windows_install.install) -> None:
    for piece in windows_install.pieces().values():
        if windows_install.installed(piece):
            continue
        if piece.unpack and (windows_install.DOWNLOADS / piece.file_name).is_file():
            install(piece)   # uv, git and OpenSSH, which install-windows.cmd fetched: nothing to say again (2026-12-24)
            continue
        say(f"Getting {piece.what} ({size_text(piece.size)})...")
        install(piece, progress=Progress())
        say()


def install_wake_word() -> None:
    """The public "Hey BMO" detector, only where none is installed (one trained for this PC is never replaced)."""
    folder = windows_install.data_root() / "models" / "wakeword"
    folder.mkdir(parents=True, exist_ok=True)
    for name in WAKE_WORD:
        if not (folder / name).exists():
            shutil.copy2(CODE / "assets" / "wakeword" / name, folder / name)


def prefetch_speech(python: str = sys.executable, run=subprocess.run, sleep=time.sleep) -> None:
    say("Getting BMO's hearing ready (Whisper)...")
    retried([python, "prefetch_runtime_models.py", "prefetch"], 4, "Getting BMO's hearing ready", run, sleep)


def make_icon(png: Path, ico: Path) -> Path:
    """A .ico for the Start menu from one of BMO's pixel pictures, kept sharp when made bigger."""
    from PIL import Image
    picture = Image.open(png).convert("RGBA")
    big = picture.resize((256, 256), Image.Resampling.NEAREST)
    ico.parent.mkdir(parents=True, exist_ok=True)
    big.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico


def shortcuts(python: str = sys.executable) -> list[dict]:
    """BMO and his own apps, as Start menu shortcuts."""
    from systems import own_apps
    quiet = pythonw(python)
    found = [{"name": NAME, "target": quiet, "arguments": f'"{CODE / "bmo_windows.pyw"}" --awake',
              "description": "Wake BMO up", "icon": "bemo-desktop-pet.png"}]
    for app in own_apps.APPS:
        found.append({"name": app.menu_name, "target": quiet, "arguments": f'"{CODE / app.script}"',
                      "description": app.comment, "icon": app.icon})
    return found


def add_entries(python: str = sys.executable, registry=None, make_shortcut=None) -> None:
    """In the Start menu, starting at sign-in, and in Windows' list of apps."""
    if registry is None:
        import winreg as registry
    if make_shortcut is None:
        from systems.adapters.windows_com import make_shortcut
    menu = start_menu()
    menu.mkdir(parents=True, exist_ok=True)
    for entry in shortcuts(python):
        icon = make_icon(CODE / "assets" / "icons" / entry["icon"], HOME / "icons" / f"{Path(entry['icon']).stem}.ico")
        make_shortcut(menu / f"{entry['name']}.lnk", entry["target"], entry["arguments"], str(CODE), str(icon),
                      entry["description"])
    with registry.CreateKey(registry.HKEY_CURRENT_USER, RUN_KEY) as key:
        registry.SetValueEx(key, NAME, 0, registry.REG_SZ, f'"{pythonw(python)}" "{CODE / "bmo_windows.pyw"}"')
    import config
    version = str(config.APP_VERSION).split("-")[1].lstrip("v") if "-" in str(config.APP_VERSION) else ""
    with registry.CreateKey(registry.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        for name, value in (("DisplayName", NAME), ("DisplayVersion", version), ("Publisher", PUBLISHER),
                            ("InstallLocation", str(HOME)),
                            ("DisplayIcon", str(HOME / "icons" / "bemo-desktop-pet.ico")),
                            # pythonw: no console window comes and goes; a box says it's done (2026-12-24)
                            ("UninstallString", f'"{pythonw(python)}" "{Path(__file__).resolve()}" uninstall --box')):
            registry.SetValueEx(key, name, 0, registry.REG_SZ, value)
        for name, value in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", folder_size(HOME) // 1024)):
            registry.SetValueEx(key, name, 0, registry.REG_DWORD, int(value))


def folder_size(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def remove_entries(python: str = sys.executable, registry=None) -> None:
    if registry is None:
        import winreg as registry
    for entry in shortcuts(python):
        (start_menu() / f"{entry['name']}.lnk").unlink(missing_ok=True)
    try:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, RUN_KEY, 0, registry.KEY_SET_VALUE) as key:
            registry.DeleteValue(key, NAME)
    except OSError:
        pass   # not there
    try:
        registry.DeleteKey(registry.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass


FIRST_BOOT_STEPS = ("microphone", "voice")


def open_first_boot(data: Path | None = None) -> bool:
    """A brand-new BMO's spoken first boot, its microphone and voice steps (2026-12-23): the installer has done the
    internet, updates and downloads, and Windows does Wi-Fi and the screen. A BMO already in use (a repair, an
    update) is never asked again. True when it was opened."""
    data = Path(data or windows_install.data_root())
    if (data / "install" / "first-boot.json").exists() or (data / "memory" / "conversation.sqlite3").exists():
        return False
    from systems.first_boot import FirstBootState
    FirstBootState(data / "install" / "first-boot.json").begin(list(FIRST_BOOT_STEPS))
    return True


def make_video_folders(home: Path | None = None, record: Path | None = None) -> list[Path]:
    """Videos\\Movies and Videos\\TV Shows, where he looks for movies and shows (the Windows test, 2026-12-24: a video
    put straight in Videos wasn't found, as on Linux, where only those two are read). The ones made."""
    videos = Path(home or Path.home()) / "Videos"
    made = []
    for folder in (videos, *(videos / name for name in VIDEO_FOLDERS)):
        if not folder.exists():
            folder.mkdir()
            made.append(str(folder))
    if made:
        record = Path(record or MADE_FOLDERS)
        earlier = json.loads(record.read_text(encoding="utf-8")) if record.exists() else []
        record.write_text(json.dumps([*earlier, *made]), encoding="utf-8")
    return [Path(folder) for folder in made]


def remove_video_folders(record: Path | None = None) -> None:
    """The folders the installer made, each only if it's still empty: never anything put in them."""
    try:
        made = json.loads(Path(record or MADE_FOLDERS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for folder in reversed(made):
        try:
            os.rmdir(folder)
        except OSError:
            pass


def start_bmo(python: str = sys.executable, popen=subprocess.Popen) -> None:
    popen([pythonw(python), str(CODE / "bmo_windows.pyw"), "--awake"], cwd=str(CODE), stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=DETACHED_PROCESS)


def stop_bmo(processes=None, keep=None, wait=None) -> int:
    """Every program running from BMO's folder (his Supervisor, his face, his engine, his apps) but this one and the
    ones that started it (a venv's python.exe starts the real one, and this one ends with it)."""
    try:
        import psutil
    except ImportError:   # a first install, before his packages are in: nothing of his can be running (2026-12-24)
        return 0
    if keep is None:
        me = psutil.Process()
        keep = {me.pid, *(parent.pid for parent in me.parents())}
    home = str(HOME).lower() + os.sep
    stopped = []
    for process in (psutil.process_iter() if processes is None else processes):
        try:   # a program this person may not look at, or one that ended meanwhile, is passed by
            if process.pid in keep:
                continue
            try:
                program = process.exe()
            except OSError:   # Wine doesn't say: the first word of its command line does
                program = (process.cmdline() or [""])[0]
            if not str(program or "").lower().startswith(home):
                continue
            process.terminate()
        except (psutil.Error, OSError):
            continue
        stopped.append(process)
    (wait or psutil.wait_procs)(stopped, timeout=10)
    return len(stopped)


ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002


@contextlib.contextmanager
def kept_awake(kernel=None):
    """The PC awake, its screen on, while BMO installs: on the Windows test (2026-12-24) a laptop on battery went to
    sleep twice partway through the 6.2 GB brain, and Windows cut its network."""
    try:
        if kernel is None:
            import ctypes
            kernel = ctypes.windll.kernel32
        kernel.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    except (AttributeError, OSError):   # not on Windows (the tests), or no kernel32: it installs as before
        kernel = None
    try:
        yield
    finally:
        if kernel is not None:
            kernel.SetThreadExecutionState(ES_CONTINUOUS)


def install(args) -> int:
    with kept_awake():
        return _install(args)


def _install(args) -> int:
    # pip's download cache inside BMO's folder (several GB of packages): used again on a repair, gone on uninstall
    os.environ.setdefault("PIP_CACHE_DIR", str(windows_install.DOWNLOADS / "pip"))
    stop_bmo()   # a BMO that's running holds his packages and programs open, and Windows can't replace those
    if not args.skip_packages:
        install_packages()
    install_pieces()
    install_wake_word()
    prefetch_speech()
    make_video_folders()
    say("Putting BMO in the Start menu...")
    add_entries()
    open_first_boot()
    # Windows starts what runs at sign-in a while after the desktop comes up: on the test PC his "Hey BMO" worked about
    # a minute after it (2026-12-25)
    say("BMO is installed. He starts about a minute after you sign in to Windows; then say \"Hey BMO\" to wake him up.")
    if not args.no_start:
        start_bmo()
    return 0


def status(_args) -> int:
    for piece in windows_install.pieces().values():
        say(f"{'in' if windows_install.installed(piece) else 'MISSING'}: {piece.what}")
    say(f"Start menu: {'in' if (start_menu() / f'{NAME}.lnk').exists() else 'MISSING'}")
    return 0


def uninstall(args, box=None) -> int:
    say("Taking BMO off this PC...")
    stop_bmo()
    remove_entries()
    remove_video_folders()
    data = windows_install.data_root()
    rooms_opened = _firewall_asked(data)
    last = []
    if args.everything:
        shutil.rmtree(data, ignore_errors=True)
    else:
        last.append(f"His memories and settings stay in {data} (delete that folder to remove them too).")
    if rooms_opened:   # Windows' own rules, which only an administrator can take off (the Windows test, 2026-12-25)
        last.append(FIREWALL_RULES_LEFT)
    # This Python runs from BMO's folder, so the folder goes once it has stopped: a small batch file outside it waits
    # for that, removes the folder, then removes itself.
    remove_later(HOME)
    last.append("BMO is uninstalled.")
    for line in last:
        say(line)
    if getattr(args, "box", False):   # from Windows' list of apps, on pythonw, with nowhere to print
        (box or message_box)("\n\n".join(reversed(last)))
    return 0


FIREWALL_RULES_LEFT = ("Windows keeps the firewall rules it made when a drawing chat room opened. To take them off: "
                       "Windows Security, Firewall & network protection, Allow an app through firewall, then Python "
                       "(it needs an administrator).")


def _firewall_asked(data: Path) -> bool:
    try:
        return bool(json.loads((data / "drawing-chat.json").read_text(encoding="utf-8")).get("firewall_asked"))
    except (OSError, ValueError, AttributeError):
        return False


def message_box(text: str, user32=None) -> None:
    import ctypes
    user32 = user32 or ctypes.windll.user32
    try:   # in real pixels, so a screen at 125% or 150% doesn't stretch it blurry (the Windows test, 2026-12-25)
        from systems.adapters import windows_display
        windows_display.ask_for_real_pixels(user32)
    except (ImportError, AttributeError, OSError):
        pass
    user32.MessageBoxW(None, text, NAME, 0x40 | 0x10000)   # MB_ICONINFORMATION, MB_SETFOREGROUND


def remove_later(folder: Path, popen=subprocess.Popen, pid: int | None = None) -> Path:
    """His folder, removed once this uninstaller (its Python runs from the folder) has ended, however long its box
    stays open: tried for 30 s from the start, a box left open longer left the folder (the Windows test, 2026-12-25)."""
    script = Path(os.environ.get("TEMP") or Path.home()) / "bmo-uninstall.cmd"
    pid = int(pid or os.getpid())
    waiting = (f'tasklist /fi "PID eq {pid}" /fo csv /nh 2>nul | find """{pid}""" >nul && '
               f'(ping -n 2 127.0.0.1 >nul & goto wait)')
    lines = ["@echo off", ":wait", waiting, "set /a tries=0", ":again", f'if not exist "{folder}" goto done',
             f'rmdir /s /q "{folder}" 2>nul', "set /a tries+=1", "if %tries% geq 30 goto done",
             "ping -n 2 127.0.0.1 >nul", "goto again", ":done", 'del "%~f0"']
    script.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    quiet = dict(cwd=str(script.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:   # out of the job a venv's python.exe may run this in, which would end it along with this Python
        popen(["cmd", "/c", str(script)], creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW |
              CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except OSError:   # a job that doesn't allow it lets what this starts outlive it anyway
        popen(["cmd", "/c", str(script)], creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW, **quiet)
    return script


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO Lite on Windows")
    commands = parser.add_subparsers(dest="command", required=True)
    put_in = commands.add_parser("install")
    put_in.add_argument("--skip-packages", action="store_true", help="the packages are in already")
    put_in.add_argument("--no-start", action="store_true", help="don't start BMO at the end")
    commands.add_parser("status")
    take_out = commands.add_parser("uninstall")
    take_out.add_argument("--everything", action="store_true", help="his memories and settings too")
    take_out.add_argument("--box", action="store_true", help="say it's done in a box (no console to print to)")
    args = parser.parse_args(argv)
    try:
        return {"install": install, "status": status, "uninstall": uninstall}[args.command](args)
    except windows_install.DownloadError as problem:
        say()
        say(f"{problem}. Run the installer again: it goes on from where it stopped.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
