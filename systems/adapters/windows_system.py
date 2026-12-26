"""System actions adapter for Windows (Windows Lite step 3, 2026-12-23): the same three things as linux_system.py.

The Recycle Bin and opening a file with its default app go through this file run by BMO's own Python (Windows has no
command that takes a path for either without a shell reading it first), and there are no administrator commands (Lite
on Windows installs nothing for the whole PC). Without this, a file BMO discarded on Windows was deleted for good:
there's no Trash command there, and with none BMO deletes.

    python windows_system.py recycle PATH     to the Recycle Bin, where it can be put back
    python windows_system.py open PATH        with the app Windows opens it with

Run as a file, not as part of BMO, so it imports nothing of his.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = str(Path(__file__).resolve())

FO_DELETE = 3
FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI, FOF_WANTNUKEWARNING = 0x4, 0x10, 0x40, 0x400, 0x4000
DRIVE_FIXED = 3  # GetDriveTypeW: a removable, network or RAM drive has no Recycle Bin, so it would be deleted for good


class WindowsSystem:
    name = "Windows (Recycle Bin, default apps)"

    def __init__(self, python: str = sys.executable):
        self._python = python

    def trash_command(self) -> list[str] | None:
        """argv prefix that moves a path to the Recycle Bin (recoverable)."""
        return [self._python, HERE, "recycle"]

    def open_command(self) -> list[str] | None:
        """argv prefix that opens a path with its default application."""
        return [self._python, HERE, "open"]

    def admin_wrapper(self) -> list[str] | None:
        return None

    @property
    def admin_name(self) -> str | None:
        return None


def recycle(path, shell=None, kernel=None) -> None:
    """`path`, a file or a whole folder, to the Recycle Bin. Refused, with nothing touched, on a drive that has none;
    and Windows is asked to warn before it would ever delete one for good instead (FOF_WANTNUKEWARNING). shell and
    kernel are shell32 and kernel32 (tests pass stand-ins)."""
    import ctypes
    from ctypes import wintypes

    path = os.path.abspath(str(path))
    if not os.path.lexists(path):
        raise OSError(f"There's nothing at {path}")
    if shell is None or kernel is None:
        shell, kernel = ctypes.windll.shell32, ctypes.windll.kernel32
    drive = os.path.splitdrive(path)[0] + "\\"
    if kernel.GetDriveTypeW(drive) != DRIVE_FIXED:
        raise OSError(f"{drive} has no Recycle Bin, so {os.path.basename(path)} was left where it is")

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    operation = SHFILEOPSTRUCTW(wFunc=FO_DELETE, pFrom=path + "\0",  # a list of paths ends with a second \0
                                fFlags=FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
                                | FOF_WANTNUKEWARNING)
    result = shell.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise OSError(f"Windows couldn't move {os.path.basename(path)} to the Recycle Bin (code {result})")


FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"


def documents_folder(shell32=None, ole32=None) -> Path | None:
    """The person's Documents as Windows has it: moved into OneDrive it isn't %USERPROFILE%\\Documents (the Windows
    test, 2026-12-25). None when Windows can't say."""
    import ctypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8)]

    if shell32 is None:
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
    folder = GUID.from_buffer_copy(uuid.UUID(FOLDERID_DOCUMENTS).bytes_le)
    found = ctypes.c_wchar_p()
    if shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(found)) != 0:
        return None
    try:
        return Path(found.value) if found.value else None
    finally:
        ole32.CoTaskMemFree(found)


def open_with_default(path, start=None) -> None:
    (start or os.startfile)(os.path.abspath(str(path)))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] not in ("recycle", "open"):
        print("usage: windows_system.py recycle|open PATH", file=sys.stderr)
        return 2
    try:
        (recycle if argv[0] == "recycle" else open_with_default)(argv[1])
    except (OSError, AttributeError) as error:  # AttributeError: not on Windows (no windll, no startfile)
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
