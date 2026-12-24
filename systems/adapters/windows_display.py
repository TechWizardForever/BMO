"""BMO's screen on Windows (2026-12-23), in place of xrandr: the main screen's size in real pixels, so his face fills
it the way it does on Linux. No resolution changes or desktop-wide shrinking on Windows (its own Settings do those);
a shrink inside BMO's own window ("app" fit) works as everywhere. The face asks Windows for real pixels too
(per-monitor DPI awareness, app.py), or a screen at 150% would make his face blurry and too big."""
from __future__ import annotations

import ctypes

ENUM_CURRENT_SETTINGS = -1
IDENTITY = "1,0,0,0,1,0,0,0,1"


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
