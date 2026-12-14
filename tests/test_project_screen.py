"""The project list (workbench W5, 2026-12-06): each project's status (active, on hold, done) and when it was last
worked on, newest first; "put the project on hold", "mark it done", "rename the project to ..." by voice."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import library, worklog
from systems.chat import Chat
from systems.projects import ProjectManager

NOW = datetime(2026, 12, 6, 15, 0).astimezone()


def manager(root):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0.0, auto_git=False)


def log(pm, slug, at):
    worklog.WorkLog(pm.project_dir(slug)).add(worklog.entry(at=at, brains=["normal"], asked="x", answer="y", tools=[],
                                                            files=[], checks=[], outcome="done"))


class FitTests(unittest.TestCase):
    def test_long_labels_take_logarithmic_width_checks(self):
        from systems.project_screen import _fitted

        class Font:
            checks = 0

            def size(self, text):
                self.checks += 1
                return len(text), 1

        font = Font()
        self.assertEqual(_fitted(font, "a" * 4000, 30), "a" * 27 + "...")
        self.assertLess(font.checks, 15)


class TheList(unittest.TestCase):
    def test_newest_first_with_status_and_when(self):
        pm = manager(Path(tempfile.mkdtemp()))
        for name in ("Garage Shelf", "Bike Rack", "Robot Arm"):
            pm.create_project(name)
            meta = pm._read_metadata(pm.active_slug)
            meta["created_at"] = meta["last_opened_at"] = (NOW - timedelta(days=20)).isoformat()
            pm._write_metadata(pm.active_slug, meta)
        log(pm, "garage-shelf", NOW.replace(tzinfo=None) - timedelta(days=1))
        log(pm, "robot-arm", NOW.replace(tzinfo=None) - timedelta(hours=2))
        pm.set_project_status("garage-shelf", "on hold")
        items = library.project_items(pm.list_projects(), now=NOW)
        self.assertEqual([(i.title, (i.data or {}).get("note")) for i in items],
                         [("Robot Arm (open)", "today"), ("Garage Shelf", "on hold, yesterday"),
                          ("Bike Rack", "Nov 16")])

    def test_last_worked_on(self):
        pm = manager(Path(tempfile.mkdtemp()))
        pm.create_project("Garage Shelf")
        made = pm.last_worked_on("garage-shelf")
        self.assertLess(abs((made - datetime.now().astimezone()).total_seconds()), 60)  # never worked on: when made
        log(pm, "garage-shelf", datetime(2030, 1, 2, 3, 4))
        self.assertEqual(pm.last_worked_on("garage-shelf").replace(tzinfo=None), datetime(2030, 1, 2, 3, 4))
        with (pm.project_dir("garage-shelf") / "worklog.jsonl").open("a") as handle:
            handle.write("\x00\x00 damaged\n")
        self.assertEqual(pm.last_worked_on("garage-shelf").year, 2030)

    def test_a_rename_keeps_the_folder(self):
        pm = manager(Path(tempfile.mkdtemp()))
        pm.create_project("Garage Shelf")
        pm.rename_project("garage-shelf", "  Bike   Rack. ")
        self.assertEqual(pm.list_projects()[0]["name"], "Bike Rack")
        self.assertEqual(pm.resolve_project("bike rack"), "garage-shelf")
        self.assertTrue(pm.project_dir("garage-shelf").exists())

    def test_blank_and_duplicate_names_leave_metadata_intact(self):
        pm = manager(Path(tempfile.mkdtemp()))
        pm.create_project("Garage Shelf")
        pm.create_project("Bike Rack")
        for name in ("  ... ", "bIkE   RaCk"):
            with self.assertRaises(ValueError):
                pm.rename_project("garage-shelf", name)
        self.assertEqual(pm._read_metadata("garage-shelf")["name"], "Garage Shelf")


class Saying(unittest.TestCase):
    def chat(self):
        c = Chat.__new__(Chat)
        c.project_manager = manager(Path(tempfile.mkdtemp()))
        c.project_manager.create_project("Bike Rack")
        c.project_manager.create_project("Garage Shelf")
        c.library_view = library.LibraryView()
        c.said = []
        c._say_local = lambda command, text: c.said.append(text) or True
        return c

    def status(self, c, slug="garage-shelf"):
        return c.project_manager._read_metadata(slug).get("status", "active")

    def test_rename_from_sidebar_prefills_name_and_retries_duplicate(self):
        from systems.typing_box import ProjectAction
        c = self.chat()
        c.library_view.open("projects", library.project_items(c.project_manager.list_projects()), grid=False)
        c._project_dialog = mock.Mock(side_effect=["Garage Shelf", "", "Cycle Stand"])
        c._follow_project = mock.Mock()
        c._run_project_action(ProjectAction("rename", "bike-rack"))
        self.assertIn("--entry-text=Bike Rack", c._project_dialog.call_args_list[0].args)
        self.assertIn("--error", c._project_dialog.call_args_list[1].args)
        self.assertEqual(c.project_manager.resolve_project("Cycle Stand"), "bike-rack")
        self.assertEqual(c.project_manager.active_slug, "garage-shelf")
        c._follow_project.assert_called_once_with()

    def test_delete_from_sidebar_asks_then_trashes(self):
        # 2026-12-13: a Delete button on the sidebar, with a Delete or Keep box first, Keep picked by default.
        from systems.typing_box import ProjectAction
        c = self.chat()
        pm = c.project_manager
        (pm._workspace("bike-rack") / "rack.py").write_text("print('rack')\n")
        trash, real = Path(tempfile.mkdtemp()), pm.trash_project
        pm.trash_project = lambda slug: real(slug, trash=lambda folder: folder.rename(trash / folder.name) or True)
        c.library_view.open("projects", library.project_items(pm.list_projects()), grid=False)
        c._follow_project, c.speak = mock.Mock(), mock.Mock()
        c._project_dialog = mock.Mock(return_value=None)  # Keep, or the box closed
        c._run_project_action(ProjectAction("delete", "bike-rack"))
        args = c._project_dialog.call_args.args
        self.assertIn("--text=Delete the project Bike Rack? It has 1 file. It goes to the Trash.", args)
        for arg in ("--question", "--ok-label=Delete", "--cancel-label=Keep", "--default-cancel"):
            self.assertIn(arg, args)
        self.assertTrue(pm._metadata_path("bike-rack").is_file())
        c.speak.assert_not_called()
        c._project_dialog = mock.Mock(return_value="")  # Delete
        c._run_project_action(ProjectAction("delete", "garage-shelf"))  # the open one
        self.assertNotIn("garage-shelf", {p["slug"] for p in pm.list_projects()})
        self.assertTrue((trash / "garage-shelf").is_dir())
        self.assertIsNone(pm.active_slug)
        c._follow_project.assert_called_once_with()
        c.speak.assert_called_once_with("Garage Shelf is in the Trash, if you change your mind.")
        pm.trash_project = lambda slug: real(slug, trash=lambda folder: False)  # no Trash: it stays
        c.speak.reset_mock()
        c._run_project_action(ProjectAction("delete", "bike-rack"))
        self.assertTrue(pm._metadata_path("bike-rack").is_file())
        c.speak.assert_called_once_with("I couldn't move Bike Rack to the Trash, so it's still here.")

    def test_hold_done_and_back(self):
        c = self.chat()
        for said, slug, status, reply in (
                ("Put the project on hold.", "garage-shelf", "on hold", "Okay, Garage Shelf is on hold."),
                ("take the project off hold", "garage-shelf", "active", "Okay, Garage Shelf is active again."),
                ("mark the bike rack project as done", "bike-rack", "done", "Okay, Bike Rack is marked done."),
                ("Mark bike rack active again.", "bike-rack", "active", "Okay, Bike Rack is active again."),
                ("we're done with this project", "garage-shelf", "done", "Okay, Garage Shelf is marked done."),
                ("put garage shelf on hole", "garage-shelf", "on hold", "Okay, Garage Shelf is on hold."),
                ("this project is finished", "garage-shelf", "done", "Okay, Garage Shelf is marked done.")):
            c.said.clear()
            self.assertTrue(c._handle_project_status(said), said)
            self.assertEqual((self.status(c, slug), c.said), (status, [reply]), said)

    def test_by_number_with_the_list_up(self):
        c = self.chat()
        c.library_view.open("projects", library.project_items(c.project_manager.list_projects()), grid=False)
        first = c.library_view.item(1)
        c._handle_project_status("put number 1 on hold")
        self.assertEqual(self.status(c, first.key), "on hold")
        self.assertEqual(c.library_view.item(1).key, first.key)  # the list shows it
        self.assertIn("on hold", c.library_view.item(1).data["note"])

    def test_rename(self):
        c = self.chat()
        c._handle_project_status("Rename the project to Shed Shelves.")
        self.assertEqual(c.said, ["Okay, Garage Shelf is called Shed Shelves now."])
        c._handle_project_status("rename shed shelves to big shelf")  # Whisper gave no capitals
        self.assertEqual(c.said[-1], "Okay, Shed Shelves is called Big Shelf now.")
        c._handle_project_status("call this project bike rack")
        self.assertEqual(c.said[-1], "There's already a project called Bike Rack.")

    def test_not_about_a_project(self):
        c = self.chat()
        for said in ("put the movie on hold", "mark step 2 done", "rename the file report to final", "mark it done",
                     "pause", "set the timer as done"):
            self.assertFalse(c._handle_project_status(said), said)
        c.project_manager.close_project()
        self.assertTrue(c._handle_project_status("put the project on hold"))
        self.assertEqual(c.said[-1], "No project is open. Say open project, and its name.")


if __name__ == "__main__":
    unittest.main()
