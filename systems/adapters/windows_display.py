"""BMO's screen on Windows (2026-12-23), in place of xrandr: the main screen's size in real pixels, so his face fills
it the way it does on Linux. No resolution changes or desktop-wide shrinking on Windows (its own Settings do those);
a shrink inside BMO's own window ("app" fit) works as everywhere. The face asks Windows for real pixels too
(per-monitor DPI awareness, app.py), or a screen at 150% would make his face blurry and too big."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

ENUM_CURRENT_SETTINGS = -1
IDENTITY = "1,0,0,0,1,0,0,0,1"
PER_MONITOR_AWARE_V2 = -4   # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
SPI_GETWORKAREA = 0x0030
WS_OVERLAPPEDWINDOW = 0x00CF0000


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", ctypes.c_ushort),
                ("dmDriverVersion", ctypes.c_ushort), ("dmSize", ctypes.c_ushort), ("dmDriverExtra", ctypes.c_ushort),
                ("dmFields", ctypes.c_ulong), ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", ctypes.c_ulong), ("dmDisplayFixedOutput", ctypes.c_ulong),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32),
                ("dmLogPixels", ctypes.c_ushort), ("dmBitsPerPel", ctypes.c_ulong), ("dmPelsWidth", ctypes.c_ulong),
                ("dmPelsHeight", ctypes.c_ulong), ("dmDisplayFlags", ctypes.c_ulong),
                ("dmDisplayFrequency", ctypes.c_ulong), ("dmICMMethod", ctypes.c_ulong),
                ("dmICMIntent", ctypes.c_ulong), ("dmMediaType", ctypes.c_ulong), ("dmDitherType", ctypes.c_ulong),
                ("dmReserved1", ctypes.c_ulong), ("dmReserved2", ctypes.c_ulong),
                ("dmPanningWidth", ctypes.c_ulong), ("dmPanningHeight", ctypes.c_ulong)]


class WindowsDisplayBackend:
    name = "Windows"
    real = True

    def __init__(self, user32=None):
        self._user32 = user32

    @property
    def user32(self):
        if self._user32 is None:
            self._user32 = ctypes.windll.user32
        return self._user32

    def query(self, *, current: bool = False):
        """The main screen's mode, as XrandrBackend.query gives it; None when Windows doesn't say."""
        mode = DEVMODEW()
        mode.dmSize = ctypes.sizeof(DEVMODEW)
        if not self.user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(mode)):
            return None
        width, height, rate = int(mode.dmPelsWidth), int(mode.dmPelsHeight), float(mode.dmDisplayFrequency or 0)
        if width <= 0 or height <= 0:
            return None
        return {"output": "main", "width": width, "height": height, "modes": ((width, height),),
                "monitor_id": f"windows-main-{width}x{height}", "rates": {(width, height): (rate,)} if rate else {},
                "current_rate": rate}

    def set_mode(self, output: str, width: int, height: int, rate: float = 0.0) -> tuple[bool, str | None]:
        return False, "Windows changes its screen's resolution in its own Settings"

    def set_transform(self, output: str, width: int, height: int, matrix: str) -> bool:
        return matrix == IDENTITY   # nothing to undo; a desktop-wide shrink isn't possible here


# His own apps on a scaled screen (2026-12-24). They asked Windows for nothing, so at 125% or 150% Windows stretched
# their windows, blurry and bigger: the Frame Editor's 1280 x 800 came out 1944 x 1259, bigger than the screen (the
# Windows test). In real pixels they're sharp, and sized here for the scale and kept inside the screen.

def _user32(user32=None):
    if user32 is None and os.name == "nt":
        user32 = ctypes.windll.user32
    return user32


def ask_for_real_pixels(user32=None) -> bool:
    """Real pixels for this program's windows, as his face has (app.py, through SDL). For the desktop pet, whose
    window is Tk's: programs on SDL set SDL_WINDOWS_DPI_AWARENESS before pygame starts. Before any window opens."""
    user32 = _user32(user32)
    if user32 is None:
        return False
    try:
        return bool(user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(PER_MONITOR_AWARE_V2)))
    except AttributeError:   # a Windows before 10's 2017 update: stretched, as before
        return False


def scale(user32=None) -> float:
    """How much Windows scales the main screen: 1.0 at 100%, 1.5 at 150%; 1.0 off Windows. Once in real pixels."""
    user32 = _user32(user32)
    try:
        dpi = int(user32.GetDpiForSystem()) if user32 is not None else 96
    except AttributeError:
        dpi = 96
    return dpi / 96 if dpi > 0 else 1.0


def work_area(user32=None) -> tuple[int, int] | None:
    """The main screen less the taskbar, (width, height); None off Windows."""
    user32 = _user32(user32)
    if user32 is None:
        return None
    area = wintypes.RECT()
    if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0):
        return None
    return area.right - area.left, area.bottom - area.top


def frame(dpi: int, user32=None) -> tuple[int, int]:
    """What Windows puts around a resizable window's inside at that DPI, its borders and title bar: (width, height)."""
    user32 = _user32(user32)
    if user32 is None:
        return 0, 0
    rect = wintypes.RECT(0, 0, 0, 0)
    try:
        if not user32.AdjustWindowRectExForDpi(ctypes.byref(rect), WS_OVERLAPPEDWINDOW, False, 0, dpi):
            return 0, 0
    except AttributeError:   # Windows 10 before 1607
        return 0, 0
    return rect.right - rect.left, rect.bottom - rect.top


def window_size(size, user32=None) -> tuple[int, int]:
    """A window made for a screen at 100%, sized for Windows' scale and kept inside the screen with its borders and
    title bar (the Windows test, 2026-12-25: at 125% and 150% the Frame Editor's bottom went under the taskbar, those
    left out); as it is elsewhere."""
    factor = scale(user32)
    width, height = round(size[0] * factor), round(size[1] * factor)
    area = work_area(user32)
    if area:
        around = frame(round(96 * factor), user32)
        width, height = min(width, area[0] - around[0]), min(height, area[1] - around[1])
    return width, height


def whole_scale(times: int, user32=None) -> int:
    """Pixel art's scale times Windows' own, a whole number, so each of its pixels stays square and sharp."""
    return max(1, int(times * scale(user32) + 0.5))
