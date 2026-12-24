"""BMO's Windows desktop adapter (2026-12-23, systems/adapters/windows_desktop.py), on a made-up user32: the window
list, the stacking order the desktop pet's face check reads, bringing his face forward, closing an app, the idle time,
and no clicking or typing (the owner, 2026-12-23). Tried for real under Windows Python in Wine too."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import adapters, own_apps  # noqa: E402
from systems.adapters import windows_desktop as wd  # noqa: E402

FACE_PID = 4242


def window(hwnd, title, rect, cls="Window", pid=7, **more):
    return {"hwnd": hwnd, "title": title, "rect": rect, "cls": cls, "pid": pid, **more}


class FakeUser32:
    """user32 as the adapter calls it: windows listed from the top of the stack down."""

    def __init__(self, windows, foreground=None, last_input=0):
        self.wins, self.fg, self.last_input = windows, foreground, last_input
        self.posted, self.shown = [], []

    def _w(self, hwnd):
        return next(w for w in self.wins if w["hwnd"] == hwnd)

    def EnumWindows(self, each, lparam):
        for w in self.wins:
            each(w["hwnd"], lparam)
        return True

    def GetWindowTextLengthW(self, hwnd):
        return len(self._w(hwnd)["title"])

    def GetWindowTextW(self, hwnd, buffer, size):
        buffer.value = self._w(hwnd)["title"][:size - 1]
        return len(buffer.value)

    def GetClassNameW(self, hwnd, buffer, size):
        buffer.value = self._w(hwnd)["cls"]
        return len(buffer.value)

    def GetWindowThreadProcessId(self, hwnd, pid):
        pid._obj.value = self._w(hwnd)["pid"]
        return 1

    def GetWindowRect(self, hwnd, rect):
        x, y, w, h = self._w(hwnd)["rect"]
        rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = x, y, x + w, y + h
        return True

    def GetWindowLongW(self, hwnd, index):
        return self._w(hwnd).get("ex", 0)

    def IsWindowVisible(self, hwnd):
        return self._w(hwnd).get("visible", True)

    def IsIconic(self, hwnd):
        return self._w(hwnd).get("iconic", False)

    def ShowWindow(self, hwnd, how):
        self.shown.append((hwnd, how))
        self._w(hwnd)["iconic"] = False

    def SetForegroundWindow(self, hwnd):
        self.fg = hwnd
        return True

    def GetForegroundWindow(self):
        return self.fg

    def PostMessageW(self, hwnd, message, wparam, lparam):
        self.posted.append((hwnd, message))
        return True

    def GetLastInputInfo(self, info):
        info._obj.dwTime = self.last_input
        return True


class FakeKernel32:
    def __init__(self, tick):
        self.tick = tick

    def GetTickCount(self):
        return self.tick


def screen(foreground=0x20, face_minimized=False, pet_over_face=False, other_rect=(150, 100, 900, 600)):
    """The pet (a topmost tool window), another app, BMO's face, the taskbar and the desktop, top first."""
    wins = [window(0x50, "BMO pet", (600, 300, 108, 120), ex=wd.WS_EX_TOOLWINDOW | wd.WS_EX_TOPMOST)] \
        if pet_over_face else []
    wins += [window(0x20, "Other app", other_rect),
             window(0x10, "Bemo / WIB", (0, 0, 1280, 800), pid=FACE_PID, iconic=face_minimized),
             window(0x30, "", (0, 0, 10, 10)),                                         # no title: not a window
             window(0x31, "Hidden thing", (0, 0, 500, 500), visible=False),
             window(0x40, "", (0, 1040, 1920, 40), cls="Shell_TrayWnd"),
             window(0x41, "Program Manager", (0, 0, 1920, 1080), cls="Progman")]
    user32 = FakeUser32(wins, foreground=foreground)
    return wd.WindowsDesktop(user32=user32, kernel32=FakeKernel32(0)), user32


class TheWindows(unittest.TestCase):
    def test_the_windows_people_use(self):
        desk, _ = screen(pet_over_face=True)
        self.assertEqual({w.title for w in desk.windows().values()}, {"Other app", "Bemo / WIB"})
        face = desk.windows()["0x00000010"]
        self.assertEqual((face.pid, face.wm_class), (FACE_PID, "Window"))
        self.assertEqual(desk.window_regions(FACE_PID), [("0x00000010", (0, 0, 1280, 800), "Bemo / WIB")])
        self.assertEqual(desk.window_rect("0x00000020"), (150, 100, 900, 600))
        self.assertEqual(desk.window_ids(FACE_PID), ["0x00000010"])
        self.assertEqual(desk.available(), (True, ""))

    def test_the_stacking_order_with_the_window_in_use_on_top_of_ordinary_ones(self):
        desk, user32 = screen(foreground=0x10, pet_over_face=True)
        order = desk.stacking()   # bottom first
        self.assertEqual(order[-1], "0x00000050")                # the pet: topmost, above everything
        self.assertEqual(order[-2], "0x00000010")                # his face in use, above the other app
        self.assertLess(order.index("0x00000020"), order.index("0x00000010"))
        places = desk.places()
        self.assertEqual(places["0x00000050"][0], -1)            # a tool window never counts as in front
        self.assertEqual(places["0x00000040"][0], -1)            # nor the taskbar
        self.assertEqual(places["0x00000020"], (0, 150, 100, 900, 600))

    def test_the_pets_face_check(self):
        desk, _ = screen(foreground=0x20)
        self.assertTrue(own_apps.face_covered(FACE_PID, desk))    # another app in front of his face
        desk, _ = screen(foreground=0x10, pet_over_face=True)
        self.assertFalse(own_apps.face_covered(FACE_PID, desk))   # his face in use; the pet itself doesn't cover it
        desk, _ = screen(foreground=0x20, other_rect=(1300, 0, 600, 400))
        self.assertFalse(own_apps.face_covered(FACE_PID, desk))   # the other app beside him, not over him
        desk, _ = screen(foreground=0x20, face_minimized=True)
        self.assertTrue(desk.hidden("0x00000010"))
        self.assertTrue(own_apps.face_covered(FACE_PID, desk))    # minimized

    def test_his_face_forward_and_an_app_closed(self):
        desk, user32 = screen(foreground=0x20, face_minimized=True)
        desk.activate("0x00000010")
        self.assertEqual((user32.shown, user32.fg), ([(0x10, wd.SW_RESTORE)], 0x10))
        self.assertEqual(desk.active_window(), 0x10)
        self.assertEqual(desk.active_window_name(), "Bemo / WIB")
        desk.close("0x00000020")
        self.assertEqual(user32.posted, [(0x20, wd.WM_CLOSE)])

    def test_idle_time_and_no_clicking_or_typing(self):
        desk, user32 = screen()
        user32.last_input, desk._kernel32 = 10_000, FakeKernel32(12_500)
        self.assertAlmostEqual(desk.idle_seconds(), 2.5)
        user32.last_input, desk._kernel32 = 0xFFFFF000, FakeKernel32(0x400)   # the tick count wrapped around
        self.assertAlmostEqual(desk.idle_seconds(), (0x1000 + 0x400) / 1000)
        self.assertFalse(desk.input_available())
        for act in (lambda: desk.click(), lambda: desk.type_text("hi"), lambda: desk.key("ctrl+s"),
                    lambda: desk.move(1, 1)):
            with self.assertRaises(adapters.Unavailable):
                act()

    def test_picked_on_windows(self):
        saved = adapters._DESKTOP
        try:
            adapters.set_desktop(None)
            with mock.patch.object(adapters.os, "name", "nt"), \
                    mock.patch.object(wd, "WindowsDesktop", lambda: "the Windows one"):
                self.assertEqual(adapters.desktop(), "the Windows one")
        finally:
            adapters.set_desktop(saved)


if __name__ == "__main__":
    unittest.main()
