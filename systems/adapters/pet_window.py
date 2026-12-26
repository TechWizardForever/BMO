"""The desktop pet's window on each OS (roadmap #5, 2026-12-22): see-through around his outline, and BMO's own window
brought to the front.

Windows: Tk's transparent color, every pixel of it see-through (pet frames are pixel art, so no soft edges to halo).
Linux on X11: the window is cut to his outline with the X SHAPE extension (libX11/libXext through ctypes, nothing to
install). Elsewhere (Wayland, macOS) he sits on a small square of BMO's face color.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import sys

KEY = "#ff00fe"   # Windows: the color that turns see-through; nothing in BMO's pictures is this pink
SHAPE_BOUNDING, SHAPE_SET = 0, 0


def mask_bits(width: int, height: int, solid) -> bytes:
    """An X bitmap (rows of bytes, lowest bit first) with a bit set where solid(x, y)."""
    stride = (width + 7) // 8
    data = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            if solid(x, y):
                data[y * stride + x // 8] |= 1 << (x % 8)
    return bytes(data)


class X11Shaper:
    """Cuts a window to a shape. One connection of its own: the shape belongs to the window, not to Tk's connection."""

    def __init__(self):
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xext = ctypes.CDLL(ctypes.util.find_library("Xext") or "libXext.so.6")
        x11.XOpenDisplay.restype, x11.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
        x11.XCreateBitmapFromData.restype = ctypes.c_ulong
        x11.XCreateBitmapFromData.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_uint,
                                              ctypes.c_uint]
        x11.XFreePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                   ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                                   ctypes.POINTER(ctypes.c_uint)]
        x11.XFree.argtypes = [ctypes.c_void_p]
        xext.XShapeQueryExtension.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                              ctypes.POINTER(ctypes.c_int)]
        xext.XShapeCombineMask.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_ulong, ctypes.c_int]
        self._x11, self._xext = x11, xext
        self.display = x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("no X display")
        event, error = ctypes.c_int(), ctypes.c_int()
        if not xext.XShapeQueryExtension(self.display, ctypes.byref(event), ctypes.byref(error)):
            self.close()
            raise OSError("this X server can't shape windows")

    def toplevel(self, window_id: int) -> int:
        """The window's ancestor just below the screen's root: the one the screen shows (Tk's own window is a child
        of it, and shaping that one changed nothing on screen, 2026-12-22)."""
        current = int(window_id)
        while True:
            root, parent = ctypes.c_ulong(), ctypes.c_ulong()
            children, count = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if not self._x11.XQueryTree(self.display, current, ctypes.byref(root), ctypes.byref(parent),
                                        ctypes.byref(children), ctypes.byref(count)):
                return current
            if children:
                self._x11.XFree(children)
            if parent.value in (0, root.value):
                return current
            current = parent.value

    def shape(self, window_id: int, width: int, height: int, bits: bytes) -> None:
        window_id = self.toplevel(window_id)
        pixmap = self._x11.XCreateBitmapFromData(self.display, window_id, bits, width, height)
        self._xext.XShapeCombineMask(self.display, window_id, SHAPE_BOUNDING, 0, 0, pixmap, SHAPE_SET)
        self._x11.XFreePixmap(self.display, pixmap)
        self._x11.XFlush(self.display)

    def close(self) -> None:
        if self.display:
            self._x11.XCloseDisplay(self.display)
            self.display = None


def see_through(root) -> tuple[str, object]:
    """How this OS hides what's around the pet: ("key", KEY) on Windows, ("shape", shaper) on X11, ("none", None)."""
    if sys.platform.startswith("win"):
        root.wm_attributes("-transparentcolor", KEY)
        return "key", KEY
    if sys.platform.startswith("linux") and root.tk.call("tk", "windowingsystem") == "x11":
        try:
            return "shape", X11Shaper()
        except OSError:
            pass
    return "none", None


GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = -20, 0x00000080, 0x08000000


def never_takes_the_keyboard(root, user32=None) -> bool:
    """On Windows, the pet's window never becomes the one typing goes to: it came up over an app BMO had just opened
    and took its keyboard (the Windows test, 2026-12-25). Clicks and drags still reach it. Before it's first shown."""
    if user32 is None:
        if not sys.platform.startswith("win"):
            return False
        user32 = ctypes.windll.user32
    root.withdraw()
    root.update_idletasks()
    window = user32.GetParent(root.winfo_id()) or root.winfo_id()
    style = user32.GetWindowLongW(window, GWL_EXSTYLE)
    user32.SetWindowLongW(window, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    in_front = user32.GetForegroundWindow()
    root.deiconify()
    root.update_idletasks()
    if in_front and user32.GetForegroundWindow() == window:   # shown as the active one anyway: handed back
        user32.SetForegroundWindow(in_front)
    return True


def bring_up(title: str) -> bool:
    """BMO's own window to the front (and out of the taskbar); False when it isn't found."""
    if sys.platform.startswith("win"):
        user32 = ctypes.windll.user32
        window = user32.FindWindowW(None, title)
        if not window:
            return False
        user32.ShowWindow(window, 9)          # SW_RESTORE: up from the taskbar if it was there
        return bool(user32.SetForegroundWindow(window))
    from systems import adapters
    desktop = adapters.desktop()
    if not desktop.available()[0]:
        return False
    for window in desktop.windows().values():
        if window.title == title:
            try:
                desktop.activate(window.window_id)
            except adapters.Unavailable:
                return False
            return True
    return False
