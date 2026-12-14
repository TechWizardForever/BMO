"""The 15 open project bugs found 2026-12-13 (BMO-dev-notes/HANDOFF_OPEN_BUGS_2026-12-13.md), one test each."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import project_information as info
from systems.projects import ProjectManager


class OpenBugs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.drive = self.root / "usb"
        self.drive.mkdir()
        self.pm = ProjectManager(
            data_root=self.root / "data", projects_root=self.root / "projects",
            index_extensions=(".txt", ".md", ".csv"), exclude_dirs=(".git",), max_file_bytes=100000,
            context_char_budget=2000, retrieval_chunks=3, reindex_interval_seconds=0,
            auto_git=False, export_root_override=self.drive, export_create_zip=False,
        )
        self.pm.create_project("Existing")
        self.ws = self.pm.active_workspace

    def usb(self, files):
        stick = self.root / "stick"
        shutil.rmtree(stick, ignore_errors=True)
        for name, text in files.items():
            (stick / name).parent.mkdir(parents=True, exist_ok=True)
            (stick / name).write_text(text, encoding="utf-8")
        return stick

    # USB file transfers

    def test_1_a_missing_path_with_a_folder_exports_nothing(self):
        (self.ws / "draft").mkdir()
        (self.ws / "draft/report.txt").write_text("draft", encoding="utf-8")
        result = self.pm.export_project_items_to_removable(["final/report.txt"])
        self.assertEqual(result["reason"], "selection-error")
        self.assertFalse((self.drive / "Bemo Files" / "report.txt").exists())
        self.assertTrue(self.pm.export_project_items_to_removable(["report.txt"])["ok"])  # a bare name still finds it
        (self.ws / "final").mkdir()
        (self.ws / "final/report.txt").write_text("final", encoding="utf-8")
        self.assertEqual(self.pm.export_project_items_to_removable(["report.txt"])["reason"], "selection-error")

    def test_2_an_unreadable_drive_is_not_an_empty_one(self):
        stick = self.usb({"a.txt": "a"})
        real = Path.iterdir

        def refuse(path):
            if path == stick.resolve():
                raise PermissionError("no")
            return real(path)

        with mock.patch.object(Path, "iterdir", refuse):
            result = self.pm.import_files_from_removable([stick])
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_count"], 1)
        wrapper = self.usb({"only/a.txt": "a"})

        def refuse_wrapper(path):
            if path == (wrapper / "only").resolve():
                raise PermissionError("no")
            return real(path)

        with mock.patch.object(Path, "iterdir", refuse_wrapper):
            self.assertEqual(self.pm.import_files_from_removable([wrapper])["error_count"], 1)
        empty = self.root / "empty"
        empty.mkdir()
        result = self.pm.import_files_from_removable([empty])
        self.assertEqual((result["ok"], result["imported_count"]), (True, 0))

    def test_3_a_copy_that_fails_part_way_leaves_nothing(self):
        stick = self.usb({"big.txt": "x" * 1000, "keep.txt": "new"})
        (self.ws / "keep.txt").write_text("old", encoding="utf-8")

        def disk_full(source, destination, **kwargs):
            Path(destination).write_text("x" * 10, encoding="utf-8")
            raise OSError(28, "No space left on device")

        with mock.patch("systems.projects.shutil.copy2", disk_full):
            result = self.pm.import_files_from_removable([stick])
        self.assertEqual(result["error_count"], 2)
        self.assertEqual(sorted(p.name for p in self.ws.iterdir()), ["keep.txt"])
        self.assertEqual((self.ws / "keep.txt").read_text(encoding="utf-8"), "old")

    def test_4_the_same_file_imported_again_is_a_duplicate(self):
        (self.ws / "settings.txt").write_text("mine", encoding="utf-8")
        stick = self.usb({"settings.txt": "the stick's"})
        self.assertEqual(self.pm.import_files_from_removable([stick])["collision_count"], 1)
        again = self.pm.import_files_from_removable([stick])
        self.assertEqual((again["duplicate_count"], again["imported_count"]), (1, 0))
        self.assertFalse((self.ws / "settings (imported 3).txt").exists())
        changed = self.usb({"settings.txt": "changed again"})
        self.assertEqual(self.pm.import_files_from_removable([changed])["imported_count"], 1)
        self.assertTrue((self.ws / "settings (imported 3).txt").exists())

    def test_5_an_empty_folder_makes_a_folder_different(self):
        (self.ws / "kit").mkdir()
        (self.ws / "kit/part.txt").write_text("p", encoding="utf-8")
        self.assertTrue(self.pm.export_project_items_to_removable(["kit"])["ok"])
        self.assertEqual(self.pm.export_project_items_to_removable(["kit"])["duplicate_count"], 1)  # identical
        (self.ws / "kit/mounts").mkdir()
        result = self.pm.export_project_items_to_removable(["kit"])
        self.assertEqual(result["duplicate_count"], 0)
        copy = Path(result["exported"][0]["destination"])
        self.assertTrue((copy / "mounts").is_dir())

    # References and Markdown

    def test_6_a_heading_inside_an_example_is_not_the_section(self):
        (self.ws / "cal.md").write_text("# Notes\n\n```markdown\n## Calibration\nSet 99 V\n```\n\n## Calibration\n"
                                        "Set 5 V\n\n## Next\nOther\n", encoding="utf-8")
        other = self.pm.create_project("Other")["slug"]
        pinned = info.link_file(self.pm, other, "existing", "cal.md", heading="Calibration", pin=True)
        self.assertIn("5 V", pinned["excerpt"])
        self.assertNotIn("99 V", pinned["excerpt"])
        self.assertNotIn("Other", pinned["excerpt"])

    def test_7_an_imported_projects_links_to_itself_read_the_copy(self):
        (self.ws / "notes.txt").write_text("original note", encoding="utf-8")
        self.pm.create_project("Elsewhere")
        (self.pm._workspace("elsewhere") / "far.txt").write_text("far away", encoding="utf-8")
        self.pm.open_project("existing")
        info.link_file(self.pm, "existing", "existing", "notes.txt")
        info.link_file(self.pm, "existing", "elsewhere", "far.txt")
        bundle = Path(self.pm.export_active_project()["folder"])
        for keep_original in (True, False):
            if not keep_original:
                self.pm.trash_project("existing", trash=lambda folder: shutil.rmtree(folder) or True)
            imported = self.pm.import_project_from_removable([bundle])
            self.assertTrue(imported["ok"], imported)
            slug = imported["slug"]
            (self.pm._workspace(slug) / "notes.txt").write_text("copy's note", encoding="utf-8")
            links = info.project_links(self.pm, slug)
            mine = next(link for link in links if link["path"] == "notes.txt")
            self.assertEqual(info.reference_content(self.pm, mine), "copy's note", keep_original)
            far = next(link for link in links if link["path"] == "far.txt")
            self.assertEqual(info.reference_content(self.pm, far), "far away")  # pinned on export
        ids = [self.pm._read_metadata(row["slug"]).get("project_id") for row in self.pm.list_projects()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_8_suggested_mentions_match_unicode_letters(self):
        (self.ws / "alpha.txt").write_text("check the rail α today", encoding="utf-8")
        (self.ws / "beta.txt").write_text("check the rail β today", encoding="utf-8")
        self.pm.index_project(force=True)
        self.assertEqual(info.suggested_mentions(self.pm, "existing", "rail α"), ["alpha.txt"])

    def test_9_a_handoff_reference_saved_again_is_the_same_one(self):
        (self.ws / "spec.md").write_text("## Test\n5 V\n", encoding="utf-8")
        other = self.pm.create_project("Other")["slug"]
        first = info.link_file(self.pm, other, "existing", "spec.md", heading="Test", pin=True)
        info.set_handoff_bookmark(self.pm, other, first["id"], True)
        again = info.link_file(self.pm, other, "existing", "spec.md", heading="Test", pin=True)
        self.assertEqual(again["id"], first["id"])
        self.assertTrue(again.get("handoff"))
        (self.ws / "spec.md").write_text("## Test\n6 V\n", encoding="utf-8")
        self.assertNotEqual(info.link_file(self.pm, other, "existing", "spec.md", heading="Test", pin=True)["id"],
                            first["id"])

    def test_10_the_markdown_export_labels_the_real_id(self):
        project_id = self.pm._read_metadata("existing")["project_id"]
        text = info.export_markdown(self.pm, None, "existing", self.root / "out.md").read_text(encoding="utf-8")
        self.assertIn(f"Project ID: `{project_id}`", text)
        metadata = self.pm._read_metadata("existing")
        del metadata["project_id"]
        self.pm._write_metadata("existing", metadata)
        text = info.export_markdown(self.pm, None, "existing", self.root / "old.md").read_text(encoding="utf-8")
        self.assertNotIn("Project ID", text)
        self.assertIn("Project folder: `existing`", text)

    # Project selection, listing and search

    def test_11_an_exact_name_opens_that_project(self):
        self.assertEqual(self.pm.create_project("Sensor A+B")["slug"], "sensor-a-b")
        self.assertEqual(self.pm.create_project("Sensor A B")["slug"], "sensor-a-b-2")
        self.assertEqual(self.pm.resolve_project("Sensor A B"), "sensor-a-b-2")
        self.assertEqual(self.pm.resolve_project("Sensor A+B"), "sensor-a-b")
        self.assertEqual(self.pm.resolve_project("sensor-a-b"), "sensor-a-b")  # its folder name
        self.assertEqual(self.pm.resolve_project("sensor a  b"), "sensor-a-b-2")  # spacing forgiven
        self.assertEqual(self.pm.resolve_project("existing!"), "existing")  # punctuation forgiven

    def test_12_a_late_status_doesnt_bring_back_a_trashed_project(self):
        self.pm.create_project("Gone")
        self.pm.trash_project("gone", trash=lambda folder: shutil.rmtree(folder) or True)
        with self.assertRaises(FileNotFoundError):
            self.pm.set_project_status("gone", "done")
        self.assertFalse(self.pm.project_dir("gone").exists())
        self.assertEqual(self.pm.set_project_status("existing", "done")["status"], "done")
        self.assertEqual(self.pm._read_metadata("existing")["status"], "done")

    def test_13_one_bad_project_json_doesnt_stop_the_list(self):
        for name in ("Array", "Null", "Broken"):
            self.pm.create_project(name)
        self.pm._metadata_path("array").write_text("[]", encoding="utf-8")
        self.pm._metadata_path("null").write_text("null", encoding="utf-8")
        self.pm._metadata_path("broken").write_text("{", encoding="utf-8")
        listed = {row["slug"]: row["name"] for row in self.pm.list_projects()}
        self.assertEqual(listed, {"array": "array", "broken": "broken", "existing": "Existing", "null": "null"})

    def test_14_a_long_work_log_entry_still_dates_the_project(self):
        metadata = self.pm._read_metadata("existing")
        metadata.update(last_opened_at="2025-01-02T12:00:00+00:00", created_at="2025-01-01T00:00:00+00:00")
        self.pm._write_metadata("existing", metadata)
        entry = {"at": "2026-12-12T10:00:00", "files": [f"folder/a_rather_long_file_name_{n:03d}.py" * 5
                                                       for n in range(24)]}
        line = json.dumps(entry) + "\n"
        self.assertGreater(len(line), 4096)
        (self.pm.project_dir("existing") / "worklog.jsonl").write_text(line, encoding="utf-8")
        listed = self.pm.list_projects()[0]
        self.assertTrue(listed["last_worked_at"].startswith("2026-12-12T10:00"), listed["last_worked_at"])
        (self.pm.project_dir("existing") / "worklog.jsonl").unlink()
        self.assertTrue(self.pm.list_projects()[0]["last_worked_at"].startswith("2025-01-02"))  # metadata fallback

    def test_15_an_underscore_in_a_search_is_an_underscore(self):
        (self.ws / "logX2026.csv").write_text("a,b\n", encoding="utf-8")
        self.pm.index_project(force=True)
        self.assertEqual(self.pm.search_assets("log_2026.csv"), [])
        (self.ws / "log_2026.csv").write_text("a,b\n", encoding="utf-8")
        self.pm.index_project(force=True)
        self.assertEqual([row["path"] for row in self.pm.search_assets("log_2026.csv")], ["log_2026.csv"])
        self.assertEqual(len(self.pm.search_assets("2026")), 2)  # a plain part of a name still finds them


if __name__ == "__main__":
    unittest.main()
