"""Regression tests for project editing, indexing, import, and export."""
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems.projects import ProjectManager
from windows_skips import linux_only  # noqa: E402


class ProjectWorkspace(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.drive = self.root / "usb"
        self.drive.mkdir()
        self.manager = ProjectManager(
            data_root=self.root / "data", projects_root=self.root / "projects",
            index_extensions=(".txt",), exclude_dirs=(".git",), max_file_bytes=1000,
            context_char_budget=2000, retrieval_chunks=3, reindex_interval_seconds=0,
            auto_git=False, export_root_override=self.drive, export_create_zip=False,
        )
        self.manager.create_project("Existing")
        self.workspace = self.manager.active_workspace

    @linux_only('file modes')
    def test_replacement_preserves_permissions_and_line_endings(self):
        path = self.workspace / "run.sh"
        path.write_bytes(b"#!/bin/sh\r\necho one\r\necho done\n")
        path.chmod(0o751)
        self.manager.replace_workspace_text("run.sh", "#!/bin/sh\necho one", "#!/bin/sh\necho two")
        self.assertEqual(path.read_bytes(), b"#!/bin/sh\r\necho two\r\necho done\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o751)
        self.manager.write_workspace_file("run.sh", "#!/bin/sh\necho three\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o751)

    def test_oversized_replacement_leaves_original_readable(self):
        path = self.workspace / "note.txt"
        self.manager.write_workspace_file("note.txt", "original")
        with self.assertRaisesRegex(ValueError, "large edited file"):
            self.manager.replace_workspace_text("note.txt", "original", "é" * 1001)
        self.assertEqual(path.read_text(encoding="utf-8"), "original")
        self.assertEqual(self.manager.read_workspace_file("note.txt"), "1: original")

    def test_reindex_removes_stale_text_after_encoding_changes(self):
        path = self.workspace / "notes.txt"
        path.write_text("sapphire widgets", encoding="utf-8")
        self.manager.index_project(force=True)
        self.assertTrue(self.manager.search_project("sapphire"))
        path.write_bytes(b"\xff\xfe")
        self.manager.index_project(force=True)
        self.assertEqual(self.manager.search_project("sapphire"), [])
        self.assertEqual([asset["path"] for asset in self.manager.list_assets()], ["notes.txt"])

    def test_export_preserves_and_verifies_workspace_files_with_reserved_names(self):
        (self.workspace / "index.sqlite3").write_bytes(b"project database")
        (self.workspace / "SHA256SUMS.txt").write_text("project checksums", encoding="utf-8")
        result = self.manager.export_active_project()
        self.assertTrue(result["ok"])
        exported = Path(result["folder"])
        self.assertEqual((exported / "workspace/index.sqlite3").read_bytes(), b"project database")
        self.assertFalse((exported / "index.sqlite3").exists())
        self.assertTrue(self.manager._validate_export_manifest(exported))
        (exported / "workspace/SHA256SUMS.txt").write_text("changed", encoding="utf-8")
        self.assertFalse(self.manager._validate_export_manifest(exported))

    def test_failed_imports_leave_the_name_available(self):
        source = self.root / "source"
        with self.assertRaises(FileNotFoundError):
            self.manager.create_project("Imported", import_from=source)
        source.mkdir()
        (source / "notes.txt").write_text("original", encoding="utf-8")

        def interrupted_copy(source, workspace, **kwargs):
            workspace.mkdir()
            (workspace / "incomplete.txt").touch()
            raise OSError("copy interrupted")

        with mock.patch("systems.projects.shutil.copytree", side_effect=interrupted_copy):
            with self.assertRaisesRegex(OSError, "copy interrupted"):
                self.manager.create_project("Imported", import_from=source)
        self.assertEqual(self.manager.active_slug, "existing")
        self.assertEqual(self.manager.create_project("Imported", import_from=source)["slug"], "imported")
        self.assertEqual((self.manager.active_workspace / "notes.txt").read_text(encoding="utf-8"), "original")

    def test_recalled_note_keeps_literal_text_and_stays_above_history(self):
        self.manager.set_project_memory("# Notes\n## Historical / Superseded\n- retired")
        self.manager.append_project_note("Use max_file_bytes and *.csv")
        self.assertEqual(self.manager.remembered_notes(), ["Use max_file_bytes and *.csv"])
        self.assertIn("- retired", self.manager.project_memory())

    def test_fact_names_keep_distinct_unicode_letters(self):
        self.manager.set_project_fact("rail α", "5 mm")
        self.manager.set_project_fact("rail β", "8 mm")
        self.manager.set_project_fact("RAIL Α", "6 mm")
        facts = {fact["key"]: fact["value"] for fact in self.manager.project_facts()}
        self.assertEqual(facts, {"RAIL Α": "6 mm", "rail β": "8 mm"})

    def test_bundle_import_keeps_facts_when_memory_is_missing(self):
        self.manager.set_project_fact("width", "5 mm")
        export = self.manager.export_active_project()
        bundle = Path(export["folder"])
        (bundle / "SHA256SUMS.txt").unlink()  # Older bundles may lack a manifest.
        (bundle / "memory.md").unlink()
        imported = self.manager.import_project_from_removable([bundle])
        self.assertTrue(imported["ok"], imported)
        self.assertIn("## Current State", self.manager.project_memory())
        self.assertEqual(self.manager.project_facts()[0]["value"], "5 mm")

    def test_failed_usb_import_keeps_previous_project_open_and_allows_retry(self):
        source = self.drive / "Imported"
        source.mkdir()
        (source / "notes.txt").write_text("hello", encoding="utf-8")
        state = self.manager.state_path.read_bytes()
        with mock.patch.object(self.manager, "index_project", side_effect=OSError("index full")):
            failed = self.manager.import_project_from_removable([self.drive])
        self.assertFalse(failed["ok"])
        self.assertEqual(self.manager.active_slug, "existing")
        self.assertEqual(self.manager.state_path.read_bytes(), state)
        self.assertEqual([project["slug"] for project in self.manager.list_projects()], ["existing"])
        self.assertEqual(self.manager.import_project_from_removable([self.drive])["slug"], "imported")

    def test_export_reimports_filename_with_trailing_space(self):
        (self.workspace / "plan.txt ").write_text("keep the space", encoding="utf-8")
        exported = self.manager.export_active_project()
        self.assertTrue(exported["ok"], exported)
        imported = self.manager.import_project_from_removable([Path(exported["folder"])])
        self.assertTrue(imported["ok"], imported)
        self.assertTrue(imported["source_manifest_verified"])
        self.assertEqual((self.manager.active_workspace / "plan.txt ").read_text(encoding="utf-8"), "keep the space")


if __name__ == "__main__":
    unittest.main()
