"""Saving whole or not at all (systems/safe_files.py, 2026-12-22): one helper for what projects, backup, tasks and the
Supervisor each did their own way, and now also the autostart files, the game launcher's settings, the brain's saved
chat, the gamepad layout, the instruments' settings, a movie's resume point and the hardware report."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import safe_files  # noqa: E402


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class SafeFiles(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def leftovers(self):
        return [p.name for p in self.folder.iterdir() if p.name.startswith(".bemo-write-")]

    def test_text_bytes_and_json_are_written_whole(self):
        safe_files.write_text(self.folder / "a" / "notes.txt", "hello\n")
        safe_files.write_bytes(self.folder / "pic.bin", b"\x00\x01")
        safe_files.write_json(self.folder / "x.json", {"b": 1, "a": 2})
        self.assertEqual((self.folder / "a" / "notes.txt").read_text(), "hello\n")
        self.assertEqual((self.folder / "pic.bin").read_bytes(), b"\x00\x01")
        self.assertEqual((self.folder / "x.json").read_text(), json.dumps({"a": 2, "b": 1}, indent=2) + "\n")
        self.assertEqual(self.leftovers(), [])

    def test_a_save_cut_off_leaves_the_old_file(self):
        path = self.folder / "settings.json"
        path.write_text("old and whole")
        with mock.patch.object(safe_files.os, "fsync", side_effect=OSError("the power went")):
            with self.assertRaises(OSError):
                safe_files.write_text(path, "new and half")
        self.assertEqual(path.read_text(), "old and whole")
        self.assertEqual(self.leftovers(), [])

    @unittest.skipIf(os.name == "nt", "a Windows file's mode is only read-only or not")
    def test_a_file_keeps_its_permissions(self):
        private = self.folder / "private.json"
        private.write_text("{}")
        os.chmod(private, 0o600)
        safe_files.write_text(private, '{"a": 1}')
        self.assertEqual(mode_of(private), 0o600)
        made = self.folder / "made.txt"
        safe_files.write_text(made, "x", mode=0o640)
        self.assertEqual(mode_of(made), 0o640)

    def test_on_windows_no_modes_and_a_busy_file_is_tried_again(self):
        path = self.folder / "settings.json"
        path.write_text("old")
        real_replace, tries = os.replace, []

        def busy_twice(src, dst):
            tries.append(dst)
            if len(tries) < 3:
                raise PermissionError("another program has it open")
            real_replace(src, dst)
        with mock.patch.object(safe_files, "WINDOWS", True), mock.patch.object(safe_files.os, "replace", busy_twice), \
                mock.patch.object(safe_files.os, "fchmod", side_effect=AssertionError("no fchmod on Windows"), create=True), \
                mock.patch.object(safe_files.time, "sleep"):
            safe_files.write_text(path, "new", mode=0o600)
        self.assertEqual((path.read_text(), len(tries)), ("new", 3))
        self.assertEqual(self.leftovers(), [])
        with mock.patch.object(safe_files, "WINDOWS", True), \
                mock.patch.object(safe_files.os, "replace", side_effect=PermissionError("held open")), \
                mock.patch.object(safe_files.time, "sleep"):
            with self.assertRaises(PermissionError):
                safe_files.write_text(path, "newer")
        self.assertEqual((path.read_text(), self.leftovers()), ("new", []))

    def test_odd_bytes_in_a_name_survive_for_the_backup(self):
        odd = "caf\udce9"  # a file name that wasn't valid UTF-8, as os.listdir gives it
        safe_files.write_text(self.folder / "list.txt", odd, errors="surrogateescape")
        self.assertEqual((self.folder / "list.txt").read_bytes(), b"caf\xe9")

    @unittest.skipIf(os.name == "nt", "a Windows file's mode is only read-only or not")
    def test_the_supervisor_files_are_the_owners_only_and_read_the_same(self):
        os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())
        import supervisor
        path = self.folder / "state.json"
        supervisor._atomic_json(path, {"b": 1, "a": 2})
        self.assertEqual(path.read_text(), json.dumps({"a": 2, "b": 1}, indent=2, sort_keys=True))
        self.assertEqual(mode_of(path), 0o600)


if __name__ == "__main__":
    unittest.main()
