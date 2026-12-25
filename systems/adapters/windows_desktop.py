"""Windows desktop adapter (2026-12-23): BMO's windows and the person's idle time through user32, the same
operations as X11Desktop's.

Only what BMO himself needs there: the window list (apps closed by name), his face brought forward, the stacking
order and places the desktop pet's face check reads, the window in use, and how long since the last key or mouse
move (his screensaver). No clicking or typing on Windows (the owner, 2026-12-23: "it also does NOT need to click
anything on the screen"), so move, click, type_text and key say so. Window ids are hex text like X11's
("0x0001a2b4"), so the rest of BMO compares them the same way.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from systems.adapters import Unavailable, Window

NO_INPUT = "BMO doesn't click or type on Windows"
SW_RESTORE = 9
WM_CLOSE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
DWMWA_CLOAKED = 14
# the desktop and the taskbar: never a window in front of BMO's face
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# EnumWindows' callback (WINFUNCTYPE is Windows' calling convention; the tests on Linux use the C one)
_EACH_WINDOW = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _id(hwnd: int) -> str:
    return f"0x{hwnd:08x}"


def _hwnd(window_id) -> int:
    return int(window_id, 16) if isinstance(window_id, str) else int(window_id)


ASFW_ANY = 0xFFFFFFFF   # every program, until the next key or click
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040


def _front_user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    return user32


def let_the_next_one_forward(user32=None) -> bool:
    """Windows brings a program's window to the front only if the program in front lets it (the Windows test,
    2026-12-24: "open calculator" opened behind his face, the Supervisor that starts it being in the background). His
    face, in front, or his launcher, just clicked in the Start menu, lets the next one come forward. True if allowed."""
    if user32 is None:
        if os.name != "nt":
            return False
        user32 = _front_user32()
    return bool(user32.AllowSetForegroundWindow(ASFW_ANY))


def to_the_front(hwnd: int, user32=None) -> bool:
    """His own window above the others when it opens, though Windows may keep the keyboard where it is: after "Hey
    BMO" his Supervisor starts it from the background, and his face came up behind the window in use (the Windows
    test, 2026-12-24). Above every window for a moment, then an ordinary one at the top. True when it went there."""
    if user32 is None:
        if os.name != "nt":
            return False
        user32 = _front_user32()
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
    raised = bool(user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags))
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    user32.SetForegroundWindow(hwnd)   # the keyboard too, where Windows allows it
    return raised


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class WindowsDesktop:
    name = "Windows (user32)"

    def __init__(self, user32=None, dwmapi=None, kernel32=None):
        if user32 is None and os.name == "nt":
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            try:
                dwmapi = ctypes.WinDLL("dwmapi")
            except OSError:   # no desktop composition here: no windows are cloaked
                dwmapi = None
            self._types(user32)
        self._user32, self._dwmapi, self._kernel32 = user32, dwmapi, kernel32

    @staticmethod
    def _types(user32) -> None:
        user32.EnumWindows.argtypes = [_EACH_WINDOW, wintypes.LPARAM]
        for name in ("IsWindowVisible", "IsIconic", "GetForegroundWindow", "SetForegroundWindow"):
            getattr(user32, name).restype = wintypes.BOOL if name != "GetForegroundWindow" else wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]

    # ------------------------------------------------------------- availability
    def available(self) -> tuple[bool, str]:
        return (True, "") if self._user32 is not None else (False, "not Windows")

    def input_available(self) -> bool:
        return False

    # ------------------------------------------------------------- windows
    def _top_level(self) -> list[int]:
        """Every top-level window, the one in front first (EnumWindows goes from the top of the stack down)."""
        found: list[int] = []

        @_EACH_WINDOW
        def each(hwnd, _):
            found.append(int(hwnd or 0))
            return True
        self._user32.EnumWindows(each, 0)
        return [hwnd for hwnd in found if hwnd]

    def _text(self, hwnd: int) -> str:
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value

    def _class(self, hwnd: int) -> str:
        buffer = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, buffer, 256)
        return buffer.value

    def _pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        rect = wintypes.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top

    def _cloaked(self, hwnd: int) -> bool:
        """On another virtual desktop, or a store app that's suspended: there, but not shown."""
        if self._dwmapi is None:
            return False
        value = wintypes.DWORD(0)
        try:
            done = self._dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value),
                                                      ctypes.sizeof(value))
        except (AttributeError, OSError):
            return False
        return done == 0 and bool(value.value)

    def _normal(self, hwnd: int) -> bool:
        """A window people use: shown, with a title, not a tool window, not the desktop or the taskbar."""
        if not self._user32.IsWindowVisible(hwnd) or not self._text(hwnd):
            return False
        if self._user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return False
        return self._class(hwnd) not in SHELL_CLASSES

    def windows(self) -> dict[str, Window]:
        return {_id(h): Window(_id(h), self._pid(h), self._class(h), self._text(h))
                for h in self._top_level() if self._normal(h)}

    def window_regions(self, pid: int) -> list[tuple[str, tuple[int, int, int, int], str]]:
        found = []
        for hwnd in self._top_level():
            if self._pid(hwnd) == pid and self._user32.IsWindowVisible(hwnd):
                rect = self._rect(hwnd)
                if rect and rect[2] > 50 and rect[3] > 50:
                    found.append((_id(hwnd), rect, self._text(hwnd)))
        return found

    def window_rect(self, window_id: str) -> tuple[int, int, int, int] | None:
        return self._rect(_hwnd(window_id))

    def stacking(self) -> list[str]:
        """Shown windows from the bottom of the stack to the top, as X11's _NET_CLIENT_LIST_STACKING. The window in use
        is above every ordinary window, as Windows keeps it (Wine's own desktop can leave it lower)."""
        order = [h for h in self._top_level() if self._user32.IsWindowVisible(h)]   # top first
        active = self.active_window()
        if active in order:
            order.remove(active)
            topmost = [h for h in order if self._user32.GetWindowLongW(h, GWL_EXSTYLE) & WS_EX_TOPMOST]
            order.insert(len(topmost) if order[:len(topmost)] == topmost else 0, active)
        return [_id(h) for h in reversed(order)]

    def places(self) -> dict[str, tuple[int, int, int, int, int]]:
        """(workspace, x, y, w, h) for each shown window: 0 for the desktop on screen, -1 for the desktop itself, the
        taskbar, tool windows (the desktop pet's among them) and windows on another virtual desktop: never counted as in
        front of anything."""
        found = {}
        for hwnd in self._top_level():
            if not self._user32.IsWindowVisible(hwnd):
                continue
            rect = self._rect(hwnd)
            if rect is None:
                continue
            away = (self._class(hwnd) in SHELL_CLASSES or self._cloaked(hwnd)
                    or bool(self._user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW))
            found[_id(hwnd)] = (-1 if away else 0, *rect)
        return found

    def current_workspace(self) -> int | None:
        return 0

    def hidden(self, window_id: str) -> bool:
        hwnd = _hwnd(window_id)
        return bool(self._user32.IsIconic(hwnd)) or not self._user32.IsWindowVisible(hwnd) or self._cloaked(hwnd)

    def window_ids(self, pid: int) -> list[str]:
        return [_id(h) for h in self._top_level() if self._pid(h) == pid and self._normal(h)]

    def all_window_ids(self) -> set[str]:
        return {_id(h) for h in self._top_level() if self._normal(h)}

    def activate(self, window_id: str) -> None:
        hwnd = _hwnd(window_id)
        if self._user32.IsIconic(hwnd):
            self._user32.ShowWindow(hwnd, SW_RESTORE)
        self._user32.SetForegroundWindow(hwnd)

    def close(self, window_id: str) -> None:
        """Asks it to close, as its X button does (it can still ask to save)."""
        self._user32.PostMessageW(_hwnd(window_id), WM_CLOSE, 0, 0)

    def active_window(self) -> int | None:
        hwnd = self._user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None

    def active_window_name(self) -> str:
        hwnd = self.active_window()
        return self._text(hwnd) if hwnd else ""

    # ------------------------------------------------------------- no input on Windows
    def move(self, x: int, y: int) -> None:
        raise Unavailable(NO_INPUT)

    def click(self, button: int = 1, repeat: int = 1) -> None:
        raise Unavailable(NO_INPUT)

    def type_text(self, text: str, delay_ms: int = 10) -> None:
        raise Unavailable(NO_INPUT)

    def key(self, combo: str) -> None:
        raise Unavailable(NO_INPUT)

    # ------------------------------------------------------------- the screen
    def capture(self, region: tuple[int, int, int, int]):
        from PIL import ImageGrab
        x, y, w, h = region
        return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)

    def screenshot_command(self) -> tuple[str | None, list[str] | None]:
        return None, None   # Pillow takes it (capture), no program needed

    # ------------------------------------------------------------- idle time
    def idle_available(self) -> bool:
        return self._user32 is not None

    def idle_seconds(self) -> float:
        """Since the last key press or mouse move anywhere on this PC."""
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not self._user32.GetLastInputInfo(ctypes.byref(info)):
            raise Unavailable("Windows didn't say when the last input was")
        now = self._kernel32.GetTickCount() if self._kernel32 is not None else info.dwTime
        return max(0.0, ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0)
