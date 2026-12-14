"""A Tkinter app started on a hidden screen, each of its buttons and menu commands pressed once, and every crash
reported (2026-12-13: Heavy Coding's task manager compiled, so BMO's check passed, but its Add button crashed on every
computer). Run by ProjectManager.run_project_check("python-gui-smoke") on a copy of the project, never the project:

    python3 gui_smoke.py PROGRAM.py

Dialogs are answered yes or OK, file pickers cancelled, a window the app opens is closed after a look. Quit, exit and
close buttons are left alone. Exit 0 when nothing crashed, 1 when something did, 2 when it couldn't start at all."""
from pathlib import Path
import re
import runpy
import sys
import time
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

CRASHES: list[str] = []
ROOTS: list[tk.Tk] = []
LEAVE = re.compile(r"\b(quit|exit|close|shut ?down|log ?out)\b", re.I)

for _name, _answer in [("showinfo", "ok"), ("showwarning", "ok"), ("showerror", "ok"), ("askquestion", "yes"),
                       ("askokcancel", True), ("askyesno", True), ("askyesnocancel", True),
                       ("askretrycancel", False)]:
    setattr(messagebox, _name, lambda *a, _answer=_answer, **k: _answer)
for _name in ("askstring", "askinteger", "askfloat"):
    setattr(simpledialog, _name, lambda *a, **k: None)
for _name in ("askopenfilename", "asksaveasfilename", "askdirectory", "askopenfilenames"):
    setattr(filedialog, _name, lambda *a, **k: "")

_init = tk.Tk.__init__


def _tk_init(self, *a, **k):
    _init(self, *a, **k)
    ROOTS.append(self)


tk.Tk.__init__ = _tk_init
tk.Tk.report_callback_exception = lambda self, e, v, tb: CRASHES.append(
    "".join(traceback.format_exception(e, v, tb))[-1200:])
tk.Misc.mainloop = lambda self, n=0: None
tk.mainloop = lambda n=0: None
tk.Misc.wait_window = lambda self, window=None: None  # a dialog that waits is looked at, then closed
tk.Misc.grab_set = lambda self: None


def root():
    for r in reversed(ROOTS):
        try:
            if r.winfo_exists():
                return r
        except tk.TclError:
            pass
    return None


def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end and root() is not None:
        try:
            root().update()
        except tk.TclError:
            return
        time.sleep(0.01)


def walk(widget, *, include_dialogs=True):
    for child in widget.winfo_children():
        yield child
        if include_dialogs or not isinstance(child, tk.Toplevel):
            yield from walk(child, include_dialogs=include_dialogs)


def label(widget):
    try:
        return str(widget.cget("text"))
    except (tk.TclError, AttributeError):
        return ""


def controls(r):
    """Every button of the main window, and every command in its menus: (what it says, how to press it)."""
    found = []
    for w in walk(r, include_dialogs=False):
        if isinstance(w, tk.Toplevel):
            continue
        if isinstance(w, (tk.Button, ttk.Button)) and not LEAVE.search(label(w)):
            found.append((label(w) or "a button", w.invoke))
    try:
        menu = r.nametowidget(r.cget("menu")) if str(r.cget("menu")) else None
    except (tk.TclError, KeyError):
        menu = None

    def visit(m):
        end = m.index("end")
        for i in range(0 if end is None else end + 1):
            kind = m.type(i)
            if kind == "cascade":
                try:
                    visit(m.nametowidget(m.entrycget(i, "menu")))
                except (tk.TclError, KeyError):
                    pass
            elif kind == "command" and not LEAVE.search(str(m.entrycget(i, "label"))):
                found.append((str(m.entrycget(i, "label")), lambda m=m, i=i: m.invoke(i)))
    if menu is not None:
        visit(menu)
    return found


def close_new_windows(before):
    for w in list(walk(root())):
        if isinstance(w, tk.Toplevel) and str(w) not in before:
            try:
                for b in walk(w):  # its own buttons pressed once too, OK/Save last
                    if isinstance(b, (tk.Button, ttk.Button)) and not LEAVE.search(label(b)) and \
                            not re.search(r"\bcancel\b", label(b), re.I):
                        try:
                            b.invoke()
                            pump(0.1)
                        except tk.TclError:
                            pass
                if w.winfo_exists():
                    w.destroy()
            except tk.TclError:
                pass


def main():
    program = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(program.parent))
    sys.argv[:] = [str(program)]
    try:
        runpy.run_path(str(program), run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(f"The app exited during startup with status {exc.code!r}.")
            return 2
    except Exception:
        print("It crashed as it started:\n" + traceback.format_exc()[-1500:])
        return 2
    if root() is None:
        print("It started, but opened no window.")
        return 2
    pump(0.5)
    started = len(CRASHES)
    print(f"Started with {started} crash(es)." if started else "Started.")
    for crash in CRASHES:
        print(crash.strip())
    if root() is None:
        print("The window closed during startup.")
        return 2
    pressed = 0
    for name, press in controls(root()):
        if root() is None:
            print("The app closed itself.")
            break
        before = {str(w) for w in walk(root()) if isinstance(w, tk.Toplevel)}
        crashes = len(CRASHES)
        try:
            press()
        except Exception:
            CRASHES.append(traceback.format_exc()[-1200:])
        pump(0.3)
        if root() is not None:
            close_new_windows(before)
            pump(0.1)
        pressed += 1
        if len(CRASHES) > crashes:
            print(f"Pressing '{name}' crashed:\n{CRASHES[-1].strip()}")
    print(f"Pressed {pressed} button(s) and menu command(s); {len(CRASHES)} crash(es).")
    return 1 if CRASHES else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    import os
    os._exit(code)
