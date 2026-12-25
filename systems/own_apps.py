"""BMO's own apps, the frame editor, the desktop pet and the drawing chat (2026-12-23, the owner: "Menu entries and voice
commands, it would be nice if someone can do it within BMO"; the drawing chat: a menu entry only). Voice commands start
the editor and the pet, find them and put the pet away, and each has an entry in the desktop's app menu.

Each runs on BMO's own Python, detached from him. Where systemd runs BMO (bemo.service), a scope of its own keeps it
out of his service: a service's stop ends every process in it, so restarting BMO (a "reload yourself", the night's
update) would close an editor with unsaved drawing in it.
"""
from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"


@dataclass(frozen=True)
class OwnApp:
    key: str          # also its log's and its menu entry's name
    script: str       # in BMO's folder
    title: str        # its window's title
    menu_name: str
    comment: str
    categories: str
    icon: str         # in assets/icons
    wm_class: str = ""  # its window's class, where it sets one (frame_editor.py), for the menu entry


EDITOR = OwnApp("frame-editor", "frame_editor.py", "BMO Frame Editor", "BMO Frame Editor",
                "Draw BMO's face and his desktop pet, or your own characters", "Graphics;2DGraphics;RasterGraphics;",
                "bemo-frame-editor.png", wm_class="frame-editor")
PET = OwnApp("desktop-pet", "desktop_pet.py", "BMO pet", "BMO Desktop Pet",
             "A little BMO who stays on top of your desktop", "Utility;", "bemo-desktop-pet.png")
# Menu only (the owner, 2026-12-23: "It needs a Menu entry but voice commands make no sense")
DRAWING_CHAT = OwnApp("drawing-chat", "drawing_chat_app.py", "BMO Drawing Chat", "BMO Drawing Chat",
                      "Draw together with other BMOs on one canvas", "Network;Chat;", "bemo-drawing-chat.png",
                      wm_class="drawing-chat")
APPS = (EDITOR, PET, DRAWING_CHAT)


def python(executable: str = sys.executable) -> str:
    """BMO's Python for a window app: on Windows its pythonw.exe beside it, so no console window opens too."""
    if WINDOWS:
        quiet = Path(executable).with_name("pythonw.exe")
        if quiet.is_file():
            return str(quiet)
    return executable


def argv(app: OwnApp, root: Path = ROOT, executable: str | None = None) -> list[str]:
    return [executable or python(), str(Path(root) / app.script)]


def _runs(app: OwnApp, cmdline, cwd, root: Path) -> bool:
    """Whether a process's command line is BMO's Python running this app from this BMO's folder: a Python first, then
    the script as its first argument that isn't a switch (an editor with frame_editor.py open in it doesn't count)."""
    if not cmdline or "python" not in Path(str(cmdline[0])).name.lower():
        return False
    rest, i = [str(part) for part in cmdline[1:]], 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i] in ("-c", "-m"):
            return False  # a command or a module, not a script
        i += 2 if rest[i] in ("-X", "-W") else 1  # these two take the next word
    if i >= len(rest) or Path(rest[i]).name != app.script:
        return False
    path = Path(rest[i])
    if not path.is_absolute():
        if not cwd:
            return False
        path = Path(cwd) / path
    try:
        return path.resolve() == (Path(root) / app.script).resolve()
    except OSError:
        return False


def data_root_of(env) -> Path:
    """The data folder a BMO process uses, from its environment, as config.py works it out."""
    return Path(env.get("BEMO_DATA_DIR") or str(Path.home() / ".bemo")).expanduser().resolve()


def running(app: OwnApp, root: Path = ROOT, *, processes=None, exclude=None,
            data_root: Path | None = None) -> list:
    """The processes running this app now, however they were started (by voice, from the menu, from a terminal).
    With data_root, only those using that data folder: a BMO with another one (a test's) never touches this one's.
    exclude: a process id, or several."""
    import psutil
    left_out = {exclude} if isinstance(exclude, int) else set(exclude or ())
    found = []
    for process in (processes if processes is not None else psutil.process_iter(["pid", "cmdline"])):
        try:
            if process.pid in left_out:
                continue
            cmdline = process.info.get("cmdline") if hasattr(process, "info") else process.cmdline()
            if not cmdline or app.script not in " ".join(str(c) for c in cmdline):
                continue
            if not _runs(app, cmdline, process.cwd(), root):
                continue
            if data_root is not None and data_root_of(process.environ()) != Path(data_root).expanduser().resolve():
                continue
            found.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


_SCOPES: dict[str, bool] = {}  # per systemd run of BMO (INVOCATION_ID): whether a scope could be made
_UNITS = itertools.count(1)


def scopes_work(env=None, run=None) -> bool:
    """Whether a program can start in a systemd scope of its own here: BMO runs inside a systemd unit (INVOCATION_ID
    is systemd's) and his user manager makes one. Tried once per run of BMO, with `true`."""
    env = os.environ if env is None else env
    run = run or subprocess.run   # looked up now, not when this loaded, so a test that blocks programs blocks these
    marker = env.get("INVOCATION_ID")
    if WINDOWS or not marker or not env.get("XDG_RUNTIME_DIR") or shutil.which("systemd-run") is None:
        return False
    if marker not in _SCOPES:
        try:
            done = run(["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"],
                       capture_output=True, timeout=15, check=False, env=dict(env))
            _SCOPES[marker] = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _SCOPES[marker] = False
    return _SCOPES[marker]


def outside_bmo(command: list[str], name: str, env=None, run=None) -> list[str]:
    """`command` in a systemd scope of its own where systemd runs BMO, so stopping or restarting his service doesn't
    close it: a service's stop ends every process in it (2026-12-23: an app opened by voice closed with him). As it is
    elsewhere, and on Windows."""
    if not scopes_work(env, run):
        return list(command)
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(name))[:40] or "app"
    unit = f"bemo-{label}-{os.getpid()}-{next(_UNITS)}"
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "--", *command]


def start(app: OwnApp, root: Path = ROOT, *, env=None, popen=None, log_dir: Path | None = None,
          executable: str | None = None, run=None):
    """Start the app on its own; the process. In a scope of its own when BMO runs as a systemd service (outside_bmo).
    Popen is looked up when it's called (2026-12-23): bound when this loaded, a test's block on programs didn't reach
    it, and a full test run put a real editor and pet on the owner's screen."""
    popen = popen or subprocess.Popen
    env = dict(os.environ if env is None else env)
    command = outside_bmo(argv(app, root, executable), app.key, env, run)
    log = None
    if log_dir is not None:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        log = open(Path(log_dir) / f"app-{app.key}.log", "ab", buffering=0)
    common = {"cwd": str(root), "stdin": subprocess.DEVNULL, "stdout": log or subprocess.DEVNULL,
              "stderr": subprocess.STDOUT if log else subprocess.DEVNULL, "env": env, "close_fds": True}
    if WINDOWS:
        common["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP
    else:
        common["start_new_session"] = True
    try:
        return _reaped(popen(command, **common))
    finally:
        if log is not None:
            log.close()  # the app has its own copy


def _reaped(process):
    """Waited for on a thread, so it doesn't stay behind as a zombie once it closes."""
    threading.Thread(target=process.wait, name="bemo-own-app-wait", daemon=True).start()
    return process


def stop(app: OwnApp, root: Path = ROOT, *, processes=None, timeout: float = 3.0, data_root: Path | None = None) -> int:
    """Close every copy of the app; how many there were. For the pet: it has nothing unsaved."""
    import psutil
    found = running(app, root, processes=processes, data_root=data_root)
    for process in found:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    _gone, alive = psutil.wait_procs(found, timeout=timeout)
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    return len(found)


class PetKeeper:
    """The desktop pet out or away as BMO's face is minimized or comes back, and away when he sleeps, shuts down or
    starts (the owner, 2026-12-23: "BMO pet is out whenever the main BMO face is minimized ... When BMO wakes up it
    should always be the full face"). One change at a time, on a thread of its own, the newest wish winning (a quick
    minimize and restore leaves him away), so BMO's window and his Supervisor never wait for it. Only the pet of this
    BMO's data folder."""

    QUIT_AT_ONCE = 2.0    # seconds: a pet gone by then didn't start
    BACK_OFF = (30.0, 600.0)   # then it waits this long before another try, doubling up to the second

    def __init__(self, data_root: Path, *, log_dir: Path | None = None, root: Path = ROOT, starter=None, stopper=None,
                 checker=None, clock=None):
        import time
        self.data_root, self.log_dir, self.root = Path(data_root), log_dir, Path(root)
        self._start = starter or (lambda: start(PET, self.root, log_dir=self.log_dir))
        self._stop = stopper or (lambda: stop(PET, self.root, data_root=self.data_root))
        self._is_out = checker or (lambda: bool(running(PET, self.root, data_root=self.data_root)))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._wanted: bool | None = None
        self._worker: threading.Thread | None = None
        # A pet that quits at once isn't started again every second (2026-12-24, Windows: 12 in 10 s)
        self._quiet_until, self._back_off = 0.0, 0.0

    def _started(self) -> None:
        if self._clock() < self._quiet_until:
            return
        process = self._start()
        if not isinstance(process, subprocess.Popen):   # a test's stand-in
            return
        try:
            process.wait(timeout=self.QUIT_AT_ONCE)
        except subprocess.TimeoutExpired:   # still there: it started
            self._back_off = 0.0
            return
        low, high = self.BACK_OFF
        self._back_off = min(high, self._back_off * 2 if self._back_off else low)
        self._quiet_until = self._clock() + self._back_off

    def want(self, out: bool, *, wait: bool = False) -> None:
        with self._lock:
            self._wanted = bool(out)
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, name="bemo-pet-keeper", daemon=True)
                self._worker.start()
            worker = self._worker
        if wait:
            worker.join(10)

    def _work(self) -> None:
        from systems.quiet_failures import noted
        while True:
            with self._lock:
                wanted = self._wanted
            try:
                if wanted and not self._is_out():
                    self._started()
                elif not wanted and self._is_out():
                    self._stop()
            except Exception:  # a pet that won't start or stop: BMO carries on, as before he had one
                noted("own_apps.PetKeeper")
            with self._lock:
                if self._wanted == wanted:
                    self._worker = None
                    return


FACE_TITLE = "Bemo / WIB"  # his face's window (app.py)


def _overlap(a, b) -> int:
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, width) * max(0, height)


def face_covered(pid: int | None = None, desktop=None) -> bool:
    """While BMO's face isn't the window in use: whether it's out of sight. Another window on top of it on its screen
    (not one minimized, on another workspace, or on another monitor), or his face's workspace not shown. Without the
    stacking order (no xprop), whether the window in use shares his face's screen; True when nothing can be told (no
    window list: Wayland). On Windows the same through user32 (systems/adapters/windows_desktop.py, 2026-12-23)."""
    from systems import adapters
    from systems.quiet_failures import noted
    try:
        desktop = desktop or adapters.desktop()
        if not desktop.available()[0]:
            return True
        # wmctrl writes the computer's name before each title there ("mypc Bemo / WIB")
        face = next((r for r in desktop.window_regions(pid or os.getpid())
                     if r[2] == FACE_TITLE or r[2].endswith(" " + FACE_TITLE)), None)
        if face is None:
            return True
        face_id, face_rect = face[0], face[1]
        order = desktop.stacking() if hasattr(desktop, "stacking") else []
        if face_id not in order:
            return _in_use_shares_screen(desktop, face_id, face_rect)
        places, shown = desktop.places(), desktop.current_workspace()
        mine = places.get(face_id)
        if mine is not None and shown is not None and mine[0] not in (-1, shown):
            return True  # his face's workspace isn't the one on screen
        for other in order[order.index(face_id) + 1:]:  # the windows above his face
            place = places.get(other)
            if place is None or place[0] == -1 or (shown is not None and place[0] != shown):
                continue  # panels, the desktop, other workspaces
            smaller = min(face_rect[2] * face_rect[3], place[3] * place[4]) or 1
            if _overlap(face_rect, place[1:]) >= 0.1 * smaller and not desktop.hidden(other):
                return True
        return False
    except Exception:
        noted("own_apps.face_covered")
        return True


def _in_use_shares_screen(desktop, face_id, face_rect) -> bool:
    active = desktop.active_window()
    if active is None:
        return True
    active_id = f"0x{active:08x}"
    if active_id == face_id:
        return False  # his face is the window in use
    other = desktop.window_rect(active_id)
    if other is None:
        return True  # a panel or the desktop in front: not a window to measure
    smaller = min(face_rect[2] * face_rect[3], other[2] * other[3]) or 1
    return _overlap(face_rect, other) >= 0.1 * smaller


class FaceWatcher:
    """Whether BMO's face is out of sight, for the desktop pet (the owner, 2026-12-23: "I want it to show up whenever
    you leave the full face tab not just exiting to desktop"): minimized, or left for another window on its screen.
    His window's events tell it; while his face is left, it looks once a second whether the window now in front still
    shares its screen. The pet comes out once his face has been out of sight for SETTLE seconds (a quick alt-tab past
    him doesn't flash it), and goes as soon as he's back. Put away by asking ("hide the desktop pet"), it stays away
    until his face is back in sight (2026-12-23: it came straight back, his face being still out of sight)."""

    SETTLE = 0.7
    BACK = 1.0

    def __init__(self, keeper, *, covered=face_covered, log=None, every: float = 1.0, busy=None):
        self.keeper, self.covered, self.log, self.every = keeper, covered, log, every
        # One of his own programs in front of his face (a game, the game library, a movie, the frame editor...): the
        # pet never sits over it (the owner, 2026-12-24)
        self.busy = busy or (lambda: False)
        self.minimized, self.focused = False, True
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None
        self._shown: bool | None = None
        self._asked_away = False

    def seen(self, *, minimized: bool | None = None, focused: bool | None = None) -> None:
        with self._lock:
            if minimized is not None:
                self.minimized = bool(minimized)
            if focused is not None:
                self.focused = bool(focused)
            back = self.focused and not self.minimized
            if self._stop is not None:
                self._stop.set()
            stop = self._stop = threading.Event()
        threading.Thread(target=self._back if back else self._watch, args=(stop,), name="bemo-face-watch",
                         daemon=True).start()

    def _back(self, stop: threading.Event) -> None:
        """His face has the focus again: back in sight, unless another window is still on top of it. The focus can
        pass through his face for a moment (2026-12-23: as the pet's window went, and the pet put away by asking came
        straight back out). Back, the pet goes at once, and one put away by asking may come out by itself again only
        after his face has been in sight for BACK seconds."""
        if self.covered():
            self._watch(stop, settle=0)  # still behind that window: as out of sight
            return
        if stop.is_set():
            return
        self._show(False)
        if stop.wait(self.BACK):
            return
        with self._lock:
            self._asked_away = False

    def _watch(self, stop: threading.Event, settle: float | None = None) -> None:
        if stop.wait(self.SETTLE if settle is None else settle):
            return
        while not stop.is_set():
            with self._lock:
                minimized, asked_away = self.minimized, self._asked_away
            if asked_away:
                if stop.wait(self.every):
                    return
                continue
            hidden = minimized or bool(self.covered())
            busy = hidden and bool(self.busy())
            if stop.is_set():
                return
            self._show(hidden and not busy, busy=busy)
            if stop.wait(self.every):
                return

    def stand_down(self) -> None:
        """The pet put away by asking: while his face is out of sight it stays away, until his face is back. Waits for
        the pet keeper, so a pet it was just starting goes too."""
        with self._lock:
            if not (self.focused and not self.minimized):
                self._asked_away = True
        if self.log is not None and self._asked_away:
            self.log("FACE out of sight, the desktop pet put away by asking: away until his face is back")
        self._shown = False
        self.keeper.want(False, wait=True)

    def _show(self, out: bool, busy: bool = False) -> None:
        if out != self._shown and self.log is not None:
            self.log("FACE behind one of his programs: the desktop pet stays away" if busy else
                     "FACE {}: the desktop pet {}".format("out of sight" if out else "in sight", "out" if out else "away"))
        self._shown = out
        self.keeper.want(out)


# --- the desktop's app menu (Linux: freedesktop desktop entries) ------------------------------------------------------

def _exec_quote(part: str) -> str:
    """One Exec argument as the desktop entry spec has it: quoted, with " ` $ \\ escaped, and % doubled."""
    escaped = "".join("\\" + c if c in '"`$\\' else c for c in str(part)).replace("%", "%%")
    return '"' + escaped.replace("\\", "\\\\") + '"'


def _value(text: str) -> str:
    """A desktop entry string value: no line breaks, backslashes doubled."""
    return str(text).replace("\\", "\\\\").replace("\n", " ").replace("\r", " ")


def menu_entry(app: OwnApp, root: Path = ROOT, executable: str | None = None) -> str:
    root = Path(root)
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        f"Name={_value(app.menu_name)}",
        f"Comment={_value(app.comment)}",
        "Exec=" + " ".join(_exec_quote(part) for part in argv(app, root, executable)),
        f"Path={_value(str(root))}",
        f"Icon={_value(str(root / 'assets' / 'icons' / app.icon))}",
        "Terminal=false",
        f"Categories={app.categories}",
        *([f"StartupWMClass={app.wm_class}"] if app.wm_class else []),
        "X-BMO-Own-App=true",
        "",
    ])


def menu_folder(env=None) -> Path:
    env = os.environ if env is None else env
    data = env.get("XDG_DATA_HOME") or str(Path(env.get("HOME") or Path.home()) / ".local" / "share")
    return Path(data) / "applications"


def write_menu_entries(root: Path = ROOT, *, folder: Path | None = None, executable: str | None = None) -> list[Path]:
    """Each app in the desktop's app menu, written only when one is missing or differs (a new BMO folder, a new
    Python); the paths written. Not on Windows, whose Start menu shortcuts come with its installer."""
    if WINDOWS or sys.platform == "darwin":
        return []
    from systems import safe_files
    folder = Path(folder or menu_folder())
    written = []
    for app in APPS:
        path = folder / f"bemo-{app.key}.desktop"
        text = menu_entry(app, root, executable)
        try:
            if path.read_text(encoding="utf-8") == text:
                continue
        except (OSError, UnicodeError):
            pass
        folder.mkdir(parents=True, exist_ok=True)
        safe_files.write_text(path, text, mode=0o644)
        written.append(path)
    return written


def one_copy(app: OwnApp, root: Path = ROOT) -> bool:
    """For the app itself as it starts: False when another copy is already running (it's brought to the front, when
    its window can be found), so a second click on the menu entry doesn't open a second one."""
    from systems.quiet_failures import noted
    try:
        import psutil
        me = psutil.Process()
        # and the processes that started this one: on Windows a venv's pythonw.exe is a launcher that starts the real
        # Python with the same command line, which had every app take its launcher for another copy and quit
        # (2026-12-24, on a real Windows PC)
        mine = {me.pid, *(parent.pid for parent in me.parents())}
        others = running(app, root, exclude=mine, data_root=data_root_of(os.environ))
    except Exception:  # psutil missing or refused: start anyway, as before
        noted("own_apps.one_copy")
        return True
    if not others:
        return True
    try:
        from systems.adapters import pet_window
        pet_window.bring_up(app.title)
    except Exception:
        noted("own_apps.one_copy.bring_up")
    return False
