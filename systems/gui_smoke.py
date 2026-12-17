"""A Tkinter app started on a hidden screen, each of its buttons and menu commands pressed once, and every crash
reported (2026-12-13: Heavy Coding's task manager compiled, so BMO's check passed, but its Add button crashed on every
computer). Run by ProjectManager.run_project_check("python-gui-smoke") on a copy of the project, never the project:

    python3 gui_smoke.py PROGRAM.py

Dialogs are answered yes or OK, file pickers cancelled, a window the app opens is closed after a look. Quit, exit and
close buttons are left alone. Then, when the window has text boxes or lists, every control is pressed again with 1 typed
in each empty box and each list's first item picked, the way someone uses it (2026-12-16: with empty boxes only, Add
never added a habit, so the crash once one was in the list went unseen). Exit 0 when nothing crashed, 1 when something
did, 2 when it couldn't start at all."""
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
TYPED = "1"  # typed into each empty box for the second round: it reads as a name and as a number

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


def fillable(r):
    """Whether the main window has a text box or a list, so the second round has something to fill."""
    return any(isinstance(w, (tk.Entry, ttk.Entry, tk.Spinbox, tk.Text, tk.Listbox, ttk.Treeview))
               for w in walk(r, include_dialogs=False))


def fill(r):
    """TYPED in each empty box of the main window that takes typing, and the first item picked in each list that has
    items and nothing picked, as someone would before pressing a button."""
    for w in walk(r, include_dialogs=False):
        try:
            if isinstance(w, (tk.Entry, ttk.Entry, tk.Spinbox)):  # ttk's Combobox and Spinbox are Entries
                if str(w.cget("state")) not in ("disabled", "readonly") and not w.get():
                    w.insert(0, TYPED)
            elif isinstance(w, tk.Text):
                if str(w.cget("state")) != "disabled" and not w.get("1.0", "end").strip():
                    w.insert("1.0", TYPED)
            elif isinstance(w, tk.Listbox):
                if w.size() and not w.curselection() and str(w.cget("state")) != "disabled":
                    w.selection_set(0)
                    w.activate(0)
                    w.event_generate("<<ListboxSelect>>")
            elif isinstance(w, ttk.Treeview):
                items = w.get_children()
                if items and not w.selection():
                    w.selection_set(items[0])
                    w.focus(items[0])
                    w.event_generate("<<TreeviewSelect>>")
        except tk.TclError:
            continue


def press_all(typed=False):
    """Each control of the main window pressed once, every box filled and each list picked first when typed. How many
    were pressed."""
    pressed = 0
    for name, press in controls(root()):
        if root() is None:
            print("The app closed itself.")
            break
        before = {str(w) for w in walk(root()) if isinstance(w, tk.Toplevel)}
        crashes = len(CRASHES)
        try:
            if typed:
                fill(root())
            press()
        except tk.TclError as exc:  # the control went away with an earlier press: not the app's crash
            if "invalid command name" not in str(exc) and "bad window path" not in str(exc):
                CRASHES.append(traceback.format_exc()[-1200:])
        except Exception:
            CRASHES.append(traceback.format_exc()[-1200:])
        pump(0.3)
        if root() is not None:
            close_new_windows(before)
            pump(0.1)
        pressed += 1
        if len(CRASHES) > crashes:
            how = f" with {TYPED} typed in each box and each list's first item picked" if typed else ""
            print(f"Pressing '{name}'{how} crashed:\n{CRASHES[-1].strip()}")
    return pressed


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


def app_traceback(limit: int = 1500) -> str:
    """The current error's traceback without the checker's own lines (2026-12-16: gui_smoke.py and runpy took up the
    report, and its first line was cut off), so it shows only where the app went wrong."""
    kind, value, tb = sys.exc_info()
    frames = [f for f in traceback.extract_tb(tb)
              if not (f.filename.startswith("<frozen") or Path(f.filename).name in {"gui_smoke.py", "gui_smoke_qt.py"})]
    body = "".join(traceback.format_list(frames)) + "".join(traceback.format_exception_only(kind, value))
    if len(body) > limit:
        body = "...\n" + body[-limit:]
    return "Traceback (most recent call last):\n" + body


def start_app(program: Path) -> None:
    """The app run as __main__: a file inside a package (folders with __init__.py) as that package's module, so its
    relative imports work (2026-12-15); any other file by its path, with its folder importable."""
    package, top = [], program.parent
    while (top / "__init__.py").is_file():
        package.insert(0, top.name)
        top = top.parent
    sys.path.insert(0, str(top if package else program.parent))
    sys.argv[:] = [str(program)]
    if package:
        runpy.run_module(".".join(package + [program.stem]), run_name="__main__", alter_sys=True)
    else:
        runpy.run_path(str(program), run_name="__main__")


def main():
    program = Path(sys.argv[1]).resolve()
    try:
        start_app(program)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(f"The app exited during startup with status {exc.code!r}.")
            return 2
    except Exception:
        print("It crashed as it started:\n" + app_traceback())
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
    pressed = press_all()
    if pressed and root() is not None and fillable(root()):
        press_all(typed=True)
        print(f"Pressed {pressed} button(s) and menu command(s) with the boxes empty, then again with {TYPED} typed in "
              f"each box and each list's first item picked; {len(CRASHES)} crash(es).")
    else:
        print(f"Pressed {pressed} button(s) and menu command(s); {len(CRASHES)} crash(es).")
    return 1 if CRASHES else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    import os
    os._exit(code)
