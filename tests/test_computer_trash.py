"""What BMO's computer control deletes or replaces goes to the Trash, folders too (2026-12-09, the owner's rule: never
gone for good when it can be got back). A stand-in Trash here, so nothing lands in the real one."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems.computer import ComputerController


class TrashFirst(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.bin = self.home / "trash"
        self.bin.mkdir()
        mover = self.home / "fake-trash"
        mover.write_text(f'#!/bin/sh\nmv "$1" "{self.bin}/"\n')
        mover.chmod(0o755)
        self.cc = ComputerController(screenshot_dir=tempfile.mkdtemp(), guarded_paths=())
        self.patch = mock.patch.object(ComputerController, "_trash_command", staticmethod(lambda: [str(mover)]))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_a_folder_goes_to_the_trash(self):
        folder = self.home / "old build"
        folder.mkdir()
        (folder / "x.txt").write_text("x")
        self.assertTrue(self.cc.delete({"path": str(folder), "recursive": True}).get("trashed"))
        self.assertFalse(folder.exists())
        self.assertEqual((self.bin / "old build" / "x.txt").read_text(), "x")

    def test_what_a_copy_or_move_replaces_goes_to_the_trash(self):
        (self.home / "new.txt").write_text("new")
        (self.home / "notes.txt").write_text("old notes")
        self.cc.copy({"path": str(self.home / "new.txt"), "destination": str(self.home / "notes.txt")})
        self.assertEqual((self.home / "notes.txt").read_text(), "new")
        self.assertEqual((self.bin / "notes.txt").read_text(), "old notes")
        (self.home / "plan.txt").write_text("plan v2")
        (self.home / "kept").mkdir()
        (self.home / "kept" / "plan.txt").write_text("plan v1")
        self.cc.move({"path": str(self.home / "plan.txt"), "destination": str(self.home / "kept" / "plan.txt")})
        self.assertEqual((self.home / "kept" / "plan.txt").read_text(), "plan v2")
        self.assertEqual((self.bin / "plan.txt").read_text(), "plan v1")

    def test_with_no_trash_it_still_works(self):
        self.patch.stop()
        with mock.patch.object(ComputerController, "_trash_command", staticmethod(lambda: None)):
            folder = self.home / "scratch"
            folder.mkdir()
            self.assertTrue(self.cc.delete({"path": str(folder), "recursive": True}).get("deleted"))
            self.assertFalse(folder.exists())
        self.patch.start()


if __name__ == "__main__":
    unittest.main()
