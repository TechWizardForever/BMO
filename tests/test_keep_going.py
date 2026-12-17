"""A coding job keeps going by itself (owner 2026-12-15: "gets the job and completes it all on his own"): a turn that ends
with work still open queues the next turn, at most KEEP_GOING_TURNS in a row and only while each turn makes progress."""
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from systems.chat import Chat


def chat(profile="heavy-coding", project=True):
    c = Chat.__new__(Chat)
    c.active_profile_name = profile if profile in config.MODEL_PROFILES else "coding"
    c.project_manager = types.SimpleNamespace(written=[], active_slug="job")
    c._project_mode = lambda: project
    c._turn_cancelled = lambda: False
    c._turn_abort_reason = None
    c._project_check_evidence = []
    return c


class KeepGoing(unittest.TestCase):
    def test_queued_while_it_makes_progress(self):
        c = chat()
        c._queue_job_continuation("Checks still need to run.")
        queued = list(c._typed_inbox())
        self.assertEqual(len(queued), 1)
        self.assertTrue(queued[0].startswith(Chat.KEEP_GOING_MARK))
        self.assertIn("Checks still need to run.", queued[0])
        c._typed_inbox().clear()
        c._queue_job_continuation("Still open.")  # nothing saved or checked since: stops
        self.assertEqual(len(c._typed_inbox()), 0)

    def test_two_equally_busy_turns_both_count(self):
        # Each turn's own work decides (2026-12-15): one file each time used to look like "no progress".
        c = chat()
        for turn in range(3):
            c.project_manager.written = ["app.py"]  # the work log takes the list at each turn
            c._queue_job_continuation("Still open.")
        self.assertEqual(len(c._typed_inbox()), 3)
        c.project_manager.written = []
        c._queue_job_continuation("Still open.")  # a turn that did nothing: stops
        self.assertEqual(len(c._typed_inbox()), 3)

    def test_at_most_so_many_in_a_row(self):
        c = chat()
        for n in range(int(config.KEEP_GOING_TURNS) + 3):
            c.project_manager.written.append(f"file{n}.py")  # progress every turn
            c._queue_job_continuation("Still open.")
        self.assertEqual(len(c._typed_inbox()), int(config.KEEP_GOING_TURNS))

    def test_only_a_coding_brain_in_a_project_and_not_after_a_stop(self):
        self.assertEqual(len(self.after(chat(profile="normal"))), 0)
        self.assertEqual(len(self.after(chat(project=False))), 0)
        stopped = chat()
        stopped._turn_cancelled = lambda: True
        self.assertEqual(len(self.after(stopped)), 0)

    def after(self, c):
        c._queue_job_continuation("Still open.")
        return list(c._typed_inbox())

    def test_wired_in(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn("self._queue_job_continuation(unfinished_work)", src)
        self.assertIn("if mark and str(request).startswith(mark):", src)  # never a local command
        self.assertIn('self._keep_going = {"count": 0, "progress": None}  # the owner asked something', src)


class TheBuildWaits(unittest.TestCase):
    def test_not_on_a_half_done_job(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn("if package_requested and not unfinished_work:", src)

    def test_the_app_is_picked_without_asking(self):
        import tempfile as tf
        from systems.projects import ProjectManager
        root = Path(tf.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        pm.open_project(pm.create_project("Picker")["slug"])
        pm.write_workspace_file("client/app.py", "import tkinter as tk\nroot = tk.Tk()\nif __name__ == '__main__':\n    root.mainloop()\n")
        pm.write_workspace_file("server/relay.py", "import asyncio\nif __name__ == '__main__':\n    asyncio.run(main())\n")
        pm.write_workspace_file("tests/test_app.py", "import tkinter\nif __name__ == '__main__':\n    tkinter.Tk().mainloop()\n")
        c = Chat.__new__(Chat)
        c.project_manager = pm
        self.assertTrue(c._starts_a_window("client/app.py"))
        self.assertFalse(c._starts_a_window("server/relay.py"))
        self.assertFalse(c._starts_a_window("tests/test_app.py"))
        built = []
        c._build_project_executable = lambda path, data=(): built.append(path) or "exit=0\nBuilt dist/app"
        self.assertEqual(c._finish_requested_package(), "Built dist/app")
        self.assertEqual(built, ["client/app.py"])


if __name__ == "__main__":
    unittest.main()
