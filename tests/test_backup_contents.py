"""What a full backup carries (untouched-systems check, 2026-10-19)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems.backup import FullBackupManager
from chat_source import chat_source  # noqa: E402


class FakeMemory:
    def backup_to(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"sqlite")


class BackupContentsTests(unittest.TestCase):
    def test_manifest_line_and_file_cannot_disappear_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "usb").mkdir()
            (root / "app").mkdir()
            (root / "app" / "code.py").write_text("print(1)")
            manager = FullBackupManager(data_root=root / "data", app_root=root / "app",
                                        removable_provider=lambda: [root / "usb"])
            backup = Path(manager.create(memory_store=FakeMemory(), create_zip=False)["folder"])
            manifest = backup / manager.MANIFEST
            manifest.write_text("".join(line for line in manifest.read_text().splitlines(keepends=True)
                                        if not line.endswith("app/code.py\n")))
            (backup / "app" / "code.py").unlink()
            self.assertFalse(manager.verify_folder(backup)["ok"])

    def test_restore_failure_leaves_an_empty_destination_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "usb").mkdir()
            manager = FullBackupManager(data_root=root / "data", app_root=root / "app",
                                        removable_provider=lambda: [root / "usb"])
            backup = manager.create(memory_store=FakeMemory(), create_zip=False)["folder"]
            destination = root / "restore"
            destination.mkdir()

            def failed_copy(source, target, **kwargs):
                target.mkdir()
                (target / "partial").write_text("partial")
                raise OSError("disk full")

            with mock.patch("systems.backup.shutil.copytree", side_effect=failed_copy):
                self.assertEqual(manager.restore_data_to(backup, destination)["reason"], "restore-failed")
            self.assertEqual(list(destination.iterdir()), [])
            self.assertTrue(manager.restore_data_to(backup, destination)["ok"])

    def test_downloaded_and_rebuilt_things_stay_out_and_everything_else_goes_in(self):
        base = Path(tempfile.mkdtemp())
        data, app, usb = base / ".bemo", base / "app", base / "usb"
        for rel in ("models/gui/MAI-UI-2B.gguf", "install-cache/savers.zip", "voice/piper/bemo.onnx",
                    "voice/models/keep.bin", "projects/demo/main.py", "games/dolphin/User/save.gci",
                    # 2026-10-23: the Wine layer and other rebuilt things made a USB backup take an hour.
                    "wine-screensavers/drive_c/windows/system32/msvcrtd.dll", "cache/part_gallery/cone/00.png",
                    "source-upgrade-backups/v1.28/config.py", "screensavers/windows/legacy-pack/Space.scr",
                    "models/wakeword/hey_bmo.onnx", "wake-samples/1.wav"):
            (data / rel).parent.mkdir(parents=True, exist_ok=True)
            (data / rel).write_text("x")
        (app / "config.py").parent.mkdir(parents=True)
        (app / "config.py").write_text("APP = 1\n")
        usb.mkdir()
        result = FullBackupManager(data_root=data, app_root=app, removable_provider=lambda: [usb]).create(
            memory_store=FakeMemory(), create_zip=False)
        self.assertTrue(result.get("ok"), result)
        saved = Path(result["folder"]) / "data"
        for rel in ("models/gui", "install-cache", "wine-screensavers", "cache", "source-upgrade-backups"):
            self.assertFalse((saved / rel).exists(), rel)
        for rel in ("voice/piper/bemo.onnx", "voice/models/keep.bin", "projects/demo/main.py",
                    "games/dolphin/User/save.gci", "memory/conversation.sqlite3",
                    "screensavers/windows/legacy-pack/Space.scr", "models/wakeword/hey_bmo.onnx",
                    "wake-samples/1.wav"):
            self.assertTrue((saved / rel).is_file(), rel)
        self.assertTrue(FullBackupManager.verify_folder(result["folder"]).get("ok"))

    def test_bmos_own_python_and_the_folders_of_its_move_stay_out(self):
        # 2026-12-23: BMO's own Python (164 MB) went into every backup, and for a week the old .venv.system (4 GB).
        base = Path(tempfile.mkdtemp())
        data, app, usb = base / ".bemo", base / "app", base / "usb"
        for rel in ("python/versions/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12", "python/uv-0.13.13/uv",
                    "memory/notes.txt"):
            (data / rel).parent.mkdir(parents=True, exist_ok=True)
            (data / rel).write_text("x")
        for rel in (".venv/bin/python", ".venv.system/bin/python", ".venv.next/bin/python",
                    ".venv.own-python/bin/python", "config.py"):
            (app / rel).parent.mkdir(parents=True, exist_ok=True)
            (app / rel).write_text("x")
        usb.mkdir()
        result = FullBackupManager(data_root=data, app_root=app, removable_provider=lambda: [usb]).create(
            memory_store=FakeMemory(), create_zip=False)
        self.assertTrue(result.get("ok"), result)
        saved = Path(result["folder"])
        self.assertFalse((saved / "data" / "python").exists())
        self.assertTrue((saved / "data" / "memory" / "notes.txt").is_file())
        for name in (".venv", ".venv.system", ".venv.next", ".venv.own-python"):
            self.assertFalse((saved / "app" / name).exists(), name)
        self.assertTrue((saved / "app" / "config.py").is_file())

    @unittest.skipIf(os.name == "nt", "a name with a line break in it can't be made on Windows")
    def test_in_workspace_reserved_names_are_preserved_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data, usb = base / "data", base / "usb"
            usb.mkdir()
            paths = (
                "projects/demo/project.json",
                "projects/demo/index.sqlite3",
                "projects/demo/workspace/runtime/settings.txt",
                "projects/demo/workspace/games/bin/play",
                "projects/demo/workspace/index.sqlite3.notes",
                "projects/demo/workspace/memory/conversation.sqlite3",
                "projects/demo/workspace/SHA256SUMS.txt",
                "projects/demo/workspace/one\ntwo\rthree\\four.txt",
                "runtime/ignore",
                "games/bin/ignore",
            )
            for rel in paths:
                file = data / rel
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("original", encoding="utf-8")
            manager = FullBackupManager(data_root=data, app_root=base / "app", removable_provider=lambda: [usb])
            result = manager.create(memory_store=FakeMemory(), create_zip=False)
            folder = Path(result["folder"])
            restored = base / "restored"
            self.assertTrue(manager.restore_data_to(folder, restored)["ok"])
            for rel in paths:
                with self.subTest(rel=rel):
                    if "/workspace/" in rel:
                        self.assertEqual((restored / rel).read_text(encoding="utf-8"), "original")
                    elif not rel.endswith("/project.json"):
                        self.assertFalse((restored / rel).exists())

            (folder / "data" / paths[6]).write_text("changed", encoding="utf-8")
            self.assertFalse(manager.verify_folder(folder)["ok"])
            (folder / "SHA256SUMS.txt").write_text("", encoding="utf-8")
            self.assertFalse(manager.restore_data_to(folder, base / "unverified")["ok"])
            check = subprocess.run(
                [sys.executable, str(ROOT / "restore_backup.py"), str(folder), "--verify-only"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(check.returncode, 2, check.stdout)

    def test_two_backups_with_the_same_timestamp_keep_both_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            manager = FullBackupManager(
                data_root=base / "data", app_root=base / "app", removable_provider=lambda: [base],
            )
            with mock.patch("systems.backup.datetime") as clock:
                clock.now.return_value.strftime.return_value = "2026-12-13_120000"
                first = manager.create(memory_store=FakeMemory(), create_zip=True)
                second = manager.create(memory_store=FakeMemory(), create_zip=True)
            self.assertNotEqual(first["folder"], second["folder"])
            for result in (first, second):
                self.assertTrue(result["ok"])
                self.assertTrue(manager.verify_folder(result["folder"])["ok"])
                self.assertTrue(Path(result["zip"]).is_file())



class DriveOverrideTests(unittest.TestCase):
    def test_the_test_drive_replaces_real_usb_sticks(self):
        # 2026-10-23: with the owner's stick plugged in, self_test imported its 96 files as well.
        from unittest import mock
        from systems.games import discover_removable_drives
        fake = Path(tempfile.mkdtemp())
        with mock.patch.dict(os.environ, {"BEMO_REMOVABLE_ROOTS": str(fake)}):
            self.assertEqual(discover_removable_drives(), [fake.resolve()])



class ImportNamesTests(unittest.TestCase):
    """USB test, 2026-10-23: "imported 2 files", then the brain named a file that wasn't imported."""
    def test_the_import_reports_its_files(self):
        sys.path.insert(0, str(ROOT))
        import config
        from systems.projects import ProjectManager
        root = Path(tempfile.mkdtemp())
        pm = ProjectManager(
            data_root=root, projects_root=root / "projects", index_extensions=config.PROJECT_INDEX_EXTENSIONS,
            exclude_dirs=config.PROJECT_EXCLUDE_DIRS, max_file_bytes=config.PROJECT_FILE_MAX_BYTES,
            context_char_budget=config.PROJECT_CONTEXT_CHAR_BUDGET, retrieval_chunks=config.PROJECT_RETRIEVAL_CHUNKS,
            reindex_interval_seconds=0, auto_git=False)
        pm.create_project("Garden")
        usb = root / "usb"
        (usb / "Bemo Backups").mkdir(parents=True)
        (usb / "Bemo Backups" / "old.zip").write_text("skip")
        (usb / "36d7b50f132ad926b168933cb306de3209bedcec.JPG").write_text("a")
        (usb / "plan.pdf").write_text("b")
        result = pm.import_files_from_removable([usb])
        self.assertEqual(sorted(result["imported_files"]), ["36d7b50f132ad926b168933cb306de3209bedcec.JPG", "plan.pdf"])

    def test_what_bmo_says(self):
        from systems.chat import Chat
        self.assertEqual(Chat._describe_files(["36d7b50f132ad926b168933cb306de3209bedcec.JPG",
                                               "67e852d838df60d881c569d1acd4a6af.jpg"]), "2 pictures")
        self.assertEqual(Chat._describe_files(["cup.stl", "notes.txt"]), "cup.stl and notes.txt")
        self.assertEqual(Chat._describe_files(["a.jpg", "b.jpg", "c.pdf", "d.stl"]), "2 pictures, a PDF and a 3D model")
        self.assertEqual(Chat._describe_files(["x.stl", "y.stl", "z.stl", "w.txt", "q.zzz"]),
                         "3 3D models, a text file and another file")
        source = chat_source()
        self.assertIn('listed = (f"{response} The files: {\', \'.join(names[:40])}"', source)


if __name__ == "__main__":
    unittest.main()
