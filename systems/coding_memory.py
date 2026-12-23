"""Room for Heavy Coding (2026-12-13, the owner's calls): when the brain needs more memory than is free, BMO asks to
close the biggest other apps, closes them like their title-bar X, and leaves save prompts to the owner.
Never offered: BMO himself, the Claude and ChatGPT apps, terminals, and editors and office
apps, which may hold unsaved work."""
import os
import re
import signal
import time

from hardware import available_ram_gb
from systems.adapters import desktop
from systems.apps import process_ancestors, wait_for_windows_gone
from systems.quiet_failures import noted

GIB = 1024 ** 3
# Never offered, by a word of the window's class ("xfce4-terminal.Xfce4-terminal" -> xfce4, terminal): the owner's
# coding agents, terminals, and editors and office apps.
NEVER_CLOSE = frozenset({
    "claude", "chatgpt", "codex", "anthropic", "openai",
    "terminal", "konsole", "xterm", "terminator", "tilix", "alacritty", "kitty", "urxvt", "guake", "tilda",
    "terminology", "wezterm", "foot", "yakuake",
    "xed", "gedit", "mousepad", "pluma", "kate", "kwrite", "geany", "featherpad", "leafpad", "notepadqq", "code",
    "codium", "vscodium", "sublime_text", "emacs", "gvim", "vim", "neovide", "pycharm", "idea", "thonny", "arduino",
    "soffice", "abiword", "gnumeric", "wps", "zim", "xournalpp", "gimp", "inkscape", "krita", "darktable", "audacity",
    "kdenlive", "shotcut", "openshot", "blender", "freecad", "openscad", "kicad", "drawing", "scan",
})
NEVER_CLOSE_STARTS = ("libreoffice", "onlyoffice", "calligra", "jetbrains")


def never_close(wm_class):
    words = [w for w in re.split(r"[^a-z0-9_]+", wm_class.lower()) if w]
    return any(w in NEVER_CLOSE or w.startswith(NEVER_CLOSE_STARTS) or w.endswith(("term", "terminal"))
               for w in words)


GENTLE_SECONDS = 8.0  # for its windows to close, as after a click on X
EXIT_SECONDS = 5.0    # then for the app itself to end
FORCE_SECONDS = 3.0   # after it's told to stop, before it's made to


def _psutil():
    import psutil
    return psutil


def _bmo_pids():
    """BMO's own processes: this one and its parents, and everything his service runs (the screensaver too)."""
    pids = set(process_ancestors())
    psutil = _psutil()
    for proc in psutil.process_iter(["pid"]):
        try:
            with open(f"/proc/{proc.pid}/cgroup") as f:
                if "bemo.service" in f.read():
                    pids.add(proc.pid)
        except OSError:
            pass
    return pids


def _family(pid):
    """The process and everything it started (Chrome's tabs are its children)."""
    psutil = _psutil()
    try:
        root = psutil.Process(pid)
    except psutil.Error:
        return []
    try:
        return [root, *root.children(recursive=True)]
    except psutil.Error:
        return [root]


def _bytes(procs):
    psutil = _psutil()
    total = 0
    for proc in procs:
        try:
            total += proc.memory_full_info().pss  # shared memory counted once across the family
        except (psutil.Error, AttributeError):
            try:
                total += proc.memory_info().rss
            except psutil.Error:
                pass
    return total


def app_name(wm_class):
    """'google-chrome.Google-chrome' -> 'Google Chrome'."""
    name = wm_class.split(".")[-1] if wm_class else "an app"
    return re.sub(r"[-_]+", " ", name).strip().title() or "an app"


def closable_apps(adapter=None):
    """[(name, bytes, root pid, [window ids])], biggest first: the apps BMO may offer to close."""
    adapter = adapter or desktop()
    if not adapter.available()[0]:
        return []
    protected = _bmo_pids()
    apps = {}
    for window in adapter.windows().values():
        if window.pid <= 0 or not window.wm_class or window.pid in protected or never_close(window.wm_class):
            continue
        app = apps.setdefault(window.pid, {"name": app_name(window.wm_class), "windows": []})
        app["windows"].append(window.window_id)
    found = [(app["name"], _bytes(_family(pid)), pid, app["windows"]) for pid, app in apps.items()]
    return sorted((a for a in found if a[1] > 0), key=lambda a: -a[1])


def pick(apps, short_bytes):
    """Prefer the smallest app that covers the gap, or the fewest apps if it takes several."""
    single = min((app for app in apps if app[1] >= short_bytes), key=lambda app: app[1], default=None)
    if single is not None:
        return [single]
    chosen, freed = [], 0
    for app in apps:
        if freed >= short_bytes:
            break
        chosen.append(app)
        freed += app[1]
    return chosen if freed >= short_bytes else []


def gb(n_bytes):
    size = n_bytes / GIB
    return "less than 0.1 gigabytes" if 0 < size < 0.05 else f"{size:.1f} gigabytes"


def question(chosen, short_bytes):
    names = [a[0] for a in chosen]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    using = gb(sum(a[1] for a in chosen))
    them = "it" if len(names) == 1 else "them"
    verb = "is" if len(names) == 1 else "are"
    return (f"Heavy Coding needs about {gb(short_bytes)} more available memory. "
            f"{listed} {verb} using about {using}. Close {them}? "
            "Say Hey BMO, yes, or just say no.")


def close_app(app, adapter=None, *, sleep=time.sleep, clock=time.monotonic):
    """Like its title-bar X first. True when the app and what it started are gone.

    The owner's call (2026-12-13): close gently, and force it only if it's hung. A window still open may be asking
    about unsaved work, in a dialog or in the window itself, so that's left to the owner (False). Its windows gone and
    the app still running (Chrome's background mode, or stuck on the way out) is ended. The windows are the app's own
    at the time of closing, not the ones seen when BMO asked (2026-12-13: a window opened during the question kept the
    app open)."""
    adapter = adapter or desktop()
    _, _, pid, _asked = app
    windows = [wid for wid, window in adapter.windows().items() if window.pid == pid]
    family = _family(pid)
    if not windows and not family:
        return True
    for window_id in windows:
        adapter.close(window_id)
    if wait_for_windows_gone(adapter, windows, timeout=GENTLE_SECONDS, sleep=sleep, clock=clock):
        return False  # still open: perhaps a question about saving, the owner's to answer
    _psutil()
    deadline = clock() + EXIT_SECONDS
    while True:
        family = _alive(family)
        if not family or clock() >= deadline:
            break
        sleep(0.25)
    if not family:
        return True
    for proc in family:  # hung, or still running with its windows gone
        try:
            os.kill(proc.pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = clock() + FORCE_SECONDS
    while _alive(family) and clock() < deadline:
        sleep(0.25)
    for proc in _alive(family):
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    return not _alive(family)


def _alive(procs):
    psutil = _psutil()
    alive = []
    for proc in procs:
        try:
            if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                alive.append(proc)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            alive.append(proc)
    return alive


MEMORY_BACK_SECONDS = 15.0


def make_room(required_gib, confirm, *, sleep=time.sleep, clock=time.monotonic):
    """Ask to close what Heavy Coding needs closed, and close it. (enough room now, what to say, names closed)."""
    available = available_ram_gb()
    if available <= 0:
        return False, "", []
    short = (required_gib - available) * GIB
    if short <= 0:
        return True, "", []
    adapter = desktop()
    try:
        chosen = pick(closable_apps(adapter), short)
    except Exception:
        noted("coding_memory.make_room")
        chosen = []
    if not chosen:
        return False, "", []
    if not confirm(question(chosen, short)):
        return False, "Okay, I'll leave them open. Heavy Coding stays unloaded until there's room.", []
    closed = []
    for app in chosen:
        available = available_ram_gb()
        if available >= required_gib or available <= 0:
            break
        try:
            if not close_app(app, adapter):
                break  # The app may be waiting for an answer to a save prompt.
        except Exception:  # the desktop stopped answering
            noted("coding_memory.make_room")
            break
        closed.append(app[0])
        # Let the OS reclaim the app's memory before closing another.
        deadline = clock() + MEMORY_BACK_SECONDS
        while available_ram_gb() < required_gib and clock() < deadline:
            sleep(0.5)
    return available_ram_gb() >= required_gib, "", closed
