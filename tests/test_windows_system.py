"""Windows' own system actions (systems/adapters/windows_system.py, Windows Lite step 3, 2026-12-23): the Recycle Bin
and default apps through BMO's own Python, no administrator commands, and the adapter picked on Windows. Windows'
own calls are stand-ins here, so nothing is ever recycled for real (in Wine, its Recycle Bin is this PC's Trash)."""
import ctypes
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import adapters  # noqa: E402
from systems.adapters import windows_system as ws  # noqa: E402


class FakeShell:
    def __init__(self, result=0, aborted=False):
        self.result, self.aborted, self.seen = result, aborted, []

    def SHFileOperationW(self, ref):
        operation = ref._obj
        # The list as Windows reads it, from the address in pFrom. Reading the field gives a new copy that ends at its
        # first \0, and reading two past that went beyond the copy: garbage with a longer temporary path (2026-12-24).
        start = ctypes.c_void_p.from_address(ctypes.addressof(operation) + type(operation).pFrom.offset).value
        listed = ctypes.wstring_at(start, len(operation.pFrom) + 2)
        self.seen.append((operation.wFunc, listed, operation.fFlags))
        operation.fAnyOperationsAborted = self.aborted
        return self.result


class FakeKernel:
    def __init__(self, drive_type=ws.DRIVE_FIXED):
        self.drive_type, self.asked = drive_type, []

    def GetDriveTypeW(self, root):
        self.asked.append(root)
        return self.drive_type


class WindowsSystem(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.file = self.folder / "old notes.txt"
        self.file.write_text("x")

    def test_commands_run_this_file_with_bmos_python(self):
        system = ws.WindowsSystem(python="C:/BMO/python.exe")
        self.assertEqual(system.trash_command(), ["C:/BMO/python.exe", ws.HERE, "recycle"])
        self.assertEqual(system.open_command(), ["C:/BMO/python.exe", ws.HERE, "open"])
        self.assertIsNone(system.admin_wrapper())
        self.assertIsNone(system.admin_name)

    def test_to_the_recycle_bin_never_deleted(self):
        shell, kernel = FakeShell(), FakeKernel()
        ws.recycle(self.file, shell=shell, kernel=kernel)
        func, listed, flags = shell.seen[0]
        self.assertEqual(func, ws.FO_DELETE)
        self.assertEqual(listed, os.path.abspath(self.file) + "\0\0")  # a list of one path: two \0 at its end
        for flag in (ws.FOF_ALLOWUNDO, ws.FOF_WANTNUKEWARNING, ws.FOF_NOCONFIRMATION, ws.FOF_SILENT):
            self.assertTrue(flags & flag, hex(flag))
        self.assertTrue(self.file.exists())  # the stand-in moves nothing

    def test_a_drive_without_a_recycle_bin_is_refused_before_anything_happens(self):
        shell = FakeShell()
        for kind in (2, 4, 6):  # removable, network, RAM disk
            with self.assertRaises(OSError):
                ws.recycle(self.file, shell=shell, kernel=FakeKernel(kind))
        self.assertEqual(shell.seen, [])

    def test_a_failure_or_a_cancel_is_an_error(self):
        for shell in (FakeShell(result=5), FakeShell(aborted=True)):
            with self.assertRaises(OSError):
                ws.recycle(self.file, shell=shell, kernel=FakeKernel())
        with self.assertRaises(OSError):
            ws.recycle(self.folder / "gone.txt", shell=FakeShell(), kernel=FakeKernel())

    def test_open_and_the_command_line(self):
        opened = []
        ws.open_with_default(self.file, start=opened.append)
        self.assertEqual(opened, [os.path.abspath(self.file)])
        self.assertEqual(ws.main(["delete", str(self.file)]), 2)
        with mock.patch.object(ws, "open_with_default", side_effect=OSError("no app for .xyz")):
            self.assertEqual(ws.main(["open", str(self.file)]), 1)
        # run as a file with nothing of BMO's to import: on Linux it says why and leaves the file
        done = subprocess.run([sys.executable, ws.HERE, "recycle", str(self.file)], capture_output=True, text=True,
                              cwd=self.folder, timeout=60)
        if os.name != "nt":
            self.assertEqual(done.returncode, 1)
            self.assertTrue(self.file.exists())

    def test_picked_on_windows_only(self):
        saved = adapters._SYSTEM
        try:
            for name, kind in (("nt", ws.WindowsSystem), ("posix", None)):
                adapters._SYSTEM = None
                with mock.patch.object(adapters.os, "name", name):
                    picked = adapters.system()
                if kind:
                    self.assertIsInstance(picked, kind)
                else:
                    self.assertEqual(type(picked).__name__, "LinuxSystem")
        finally:
            adapters._SYSTEM = saved


if __name__ == "__main__":
    unittest.main()
