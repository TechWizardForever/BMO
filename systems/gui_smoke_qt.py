"""The Qt twin of gui_smoke.py (2026-12-15: PySide6 was installed for coding jobs, and the app check only knew Tkinter).
A Qt app started off-screen, each of its buttons, menu and toolbar commands pressed once, and every crash reported. Run
by ProjectManager.run_project_check("python-gui-smoke") on a copy of the project, never the project:

    python3 gui_smoke_qt.py PROGRAM.py

Message boxes are answered yes or OK, file pickers and input boxes cancelled, a dialog the app opens is looked at and
closed. Quit, exit and close commands are left alone. Then, when the window has text boxes or lists, every control is
pressed again with 1 typed in each empty box and each list's first item picked, as gui_smoke.py does (2026-12-16). Exit
0 when nothing crashed, 1 when something did, 2 when it couldn't start at all."""
import os
from pathlib import Path
import re
import runpy
import sys
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no screen needed at all

from PySide6 import QtCore, QtWidgets
# The off-screen plugin's own notes ("does not support propagateSizeHints()") aren't the app's.
QtCore.qInstallMessageHandler(lambda mode, context, message: None if "does not support" in message
                              else print(message, file=sys.stderr))

CRASHES: list[str] = []
LEAVE = re.compile(r"\b(quit|exit|close|shut ?down|log ?out)\b", re.I)
TYPED = "1"  # typed into each empty box for the second round: it reads as a name and as a number
W = QtWidgets
Box = W.QMessageBox
YES = getattr(Box, "StandardButton", Box).Yes
OK = getattr(Box, "StandardButton", Box).Ok

sys.excepthook = lambda e, v, tb: CRASHES.append("".join(traceback.format_exception(e, v, tb))[-1200:])
for _name, _answer in [("information", OK), ("warning", OK), ("critical", OK), ("question", YES), ("about", None),
                       ("aboutQt", None)]:
    setattr(Box, _name, staticmethod(lambda *a, _answer=_answer, **k: _answer))
for _name in ("getOpenFileName", "getSaveFileName", "getOpenFileNames"):
    setattr(W.QFileDialog, _name, staticmethod(lambda *a, **k: ("", "")))
W.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")
for _name, _empty in [("getText", ""), ("getInt", 0), ("getDouble", 0.0), ("getItem", ""), ("getMultiLineText", "")]:
    setattr(W.QInputDialog, _name, staticmethod(lambda *a, _empty=_empty, **k: (_empty, False)))


def _look_and_close(self, *a, **k):  # a dialog that waits is looked at, then closed
    self.show()
    pump(0.1)
    self.reject()
    return 0


for _cls in (W.QDialog, Box):
    _cls.exec = _look_and_close
    if hasattr(_cls, "exec_"):
        _cls.exec_ = _look_and_close
# Every window shown, and the app, kept alive here (2026-12-16): with "sys.exit(app.exec())" at the end of a main(), the
# usual layout, the exit unwound main() and Python deleted its window and app, so a working app "opened no window".
# The Tkinter checker keeps its windows the same way (ROOTS).
KEPT: list = []


def _keeping(name):
    original = getattr(W.QWidget, name)

    def show(self, *a, **k):
        KEPT.append(self)
        return original(self, *a, **k)
    return show


for _name in ("show", "showMaximized", "showFullScreen", "showNormal"):
    setattr(W.QWidget, _name, _keeping(_name))


def _app_loop(*a, **k):  # the app's loop: BMO runs its own, below
    KEPT.append(W.QApplication.instance())
    return 0


for _cls in (W.QApplication,):
    _cls.exec = _app_loop
    if hasattr(_cls, "exec_"):
        _cls.exec_ = _app_loop


def app():
    return W.QApplication.instance()


def windows():
    a = app()
    return [w for w in (a.topLevelWidgets() if a else []) if w.isVisible() and not isinstance(w, (W.QMenu,))]


def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end and app() is not None:
        app().processEvents()
        time.sleep(0.01)


def controls(window):
    """Every button of a window, and every command in its menus and toolbars: (what it says, how to press it)."""
    found, seen = [], set()
    for button in window.findChildren(W.QAbstractButton):
        if button.isVisible() and button.isEnabled() and not LEAVE.search(button.text()) and button.text() != "":
            found.append((button.text().replace("&", ""), button.click))

    def visit(actions):
        for action in actions:
            if id(action) in seen or action.isSeparator():
                continue
            seen.add(id(action))
            if action.menu() is not None:
                visit(action.menu().actions())
            elif action.isEnabled() and action.text() and not LEAVE.search(action.text()):
                found.append((action.text().replace("&", ""), action.trigger))
    bar = window.menuBar() if isinstance(window, W.QMainWindow) else None
    if bar is not None:
        visit(bar.actions())
    for toolbar in window.findChildren(W.QToolBar):
        visit(toolbar.actions())
    return found


def _boxes(window):
    """The window's own text boxes, not the ones inside a spin box or a combo box."""
    edits = [e for e in window.findChildren(W.QLineEdit)
             if not isinstance(e.parent(), (W.QAbstractSpinBox, W.QComboBox))]
    return edits + window.findChildren(W.QTextEdit) + window.findChildren(W.QPlainTextEdit)


def _lists(window):
    return [v for v in window.findChildren(W.QAbstractItemView) if v.isVisible() and v.model() is not None]


def fillable(window):
    """Whether the window has a text box or a list, so the second round has something to fill."""
    return bool(_boxes(window) or _lists(window))


def fill(window):
    """TYPED in each empty box that takes typing, and the first item picked in each list that has items and nothing
    picked, as someone would before pressing a button."""
    for box in _boxes(window):
        try:
            if box.isEnabled() and not box.isReadOnly():
                if isinstance(box, W.QLineEdit) and not box.text():
                    box.setText(TYPED)
                elif not isinstance(box, W.QLineEdit) and not box.toPlainText().strip():
                    box.setPlainText(TYPED)
        except RuntimeError:  # it went away with an earlier press
            continue
    for view in _lists(window):
        try:
            model, picked = view.model(), view.selectionModel()
            if view.isEnabled() and model.rowCount() and (picked is None or not picked.hasSelection()):
                view.setCurrentIndex(model.index(0, 0))
        except RuntimeError:
            continue


def press_all(main_window, typed=False):
    """Each control of the main window pressed once, every box filled and each list picked first when typed. How many
    were pressed."""
    pressed = 0
    for name, press in controls(main_window):
        if not windows():
            print("The app closed itself.")
            break
        before = {id(w) for w in windows()}
        crashes = len(CRASHES)
        try:
            if typed:
                fill(main_window)
            press()
        except RuntimeError as exc:  # the control went away with an earlier press
            if "deleted" not in str(exc):
                CRASHES.append(traceback.format_exc()[-1200:])
        except Exception:
            CRASHES.append(traceback.format_exc()[-1200:])
        pump(0.3)
        close_new_windows(before)
        pressed += 1
        if len(CRASHES) > crashes:
            how = f" with {TYPED} typed in each box and each list's first item picked" if typed else ""
            print(f"Pressing '{name}'{how} crashed:\n{CRASHES[-1].strip()}")
    return pressed


def close_new_windows(before):
    for w in windows():
        if id(w) not in before:
            try:
                w.close()
            except RuntimeError:
                pass
    pump(0.1)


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
    if not windows():
        print("It started, but opened no window.")
        return 2
    pump(0.5)
    started = len(CRASHES)
    print(f"Started with {started} crash(es)." if started else "Started.")
    for crash in CRASHES:
        print(crash.strip())
    main_window = windows()[0]
    pressed = press_all(main_window)
    if pressed and windows() and fillable(main_window):
        press_all(main_window, typed=True)
        print(f"Pressed {pressed} button(s) and menu command(s) with the boxes empty, then again with {TYPED} typed in "
              f"each box and each list's first item picked; {len(CRASHES)} crash(es).")
    else:
        print(f"Pressed {pressed} button(s) and menu command(s); {len(CRASHES)} crash(es).")
    return 1 if CRASHES else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
