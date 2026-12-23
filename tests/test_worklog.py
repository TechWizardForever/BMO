"""The project work log (workbench W1, 2026-12-06): BMO writes one entry after every brain turn in an open project, from
what he saw himself. Before it, the brains' own checkpoint tool was the only record, used in 4 of 412 tasks."""
from datetime import datetime
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import worklog
from systems.chat import Chat
from systems.projects import ProjectManager
from chat_source import chat_source, method_source  # noqa: E402

SOURCE = chat_source()
NOW = datetime(2026, 12, 6, 15, 0)


def manager(root):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0.0, auto_git=False)


def item(**over):
    base = dict(at=datetime(2026, 12, 6, 14, 10), brains=["normal", "coding"], asked="Write a test for the parser. Thanks!",
                answer="I wrote test_parser.py and the tests pass. Anything else?",
                tools=[{"name": "run_project_check", "ok": True}], files=["tests/test_parser.py", "parser.py"],
                checks=[{"kind": "pytest", "passed": True}], outcome="done")
    base.update(over)
    return worklog.entry(**base)


class TheLog(unittest.TestCase):
    def test_entries_are_kept_and_read_back(self):
        log = worklog.WorkLog(Path(tempfile.mkdtemp()))
        self.assertEqual(log.recent(), [])
        log.add(item())
        with log.path.open("ab") as handle:
            handle.write(b"\x00\x00not json\n")  # a power cut's damage is skipped
        log.add(item(asked="Second."))
        got = log.recent(5)
        self.assertEqual([e["asked"] for e in got], ["Write a test for the parser.", "Second."])
        self.assertEqual(got[0]["brains"], ["normal", "coding"])
        self.assertEqual(got[0]["files"], ["parser.py", "tests/test_parser.py"])

    def test_tail_read_crosses_blocks_and_skips_corruption(self):
        log = worklog.WorkLog(Path(tempfile.mkdtemp()))
        log.add(item(asked="First."))
        with log.path.open("ab") as handle:
            handle.write(b"\xff broken\n" * 50)
        long_entry = {"asked": "BMO " * 4000 + "done"}
        log.add(long_entry)
        log.add(item(asked="Last."))
        self.assertEqual([row["asked"] for row in log.recent(3)], ["First.", long_entry["asked"], "Last."])
        self.assertEqual(log.recent(0), [])

    def test_it_never_grows_without_end(self):
        log = worklog.WorkLog(Path(tempfile.mkdtemp()))
        old = (worklog.MAX_BYTES, worklog.KEEP)
        worklog.MAX_BYTES, worklog.KEEP = 3000, 5
        try:
            for n in range(30):
                log.add(item(asked=f"Request {n}."))
        finally:
            worklog.MAX_BYTES, worklog.KEEP = old
        self.assertLessEqual(len(log.path.read_text().splitlines()), 30)
        self.assertEqual(log.recent(1)[0]["asked"], "Request 29.")

    def test_reading_what_tools_and_checks_said(self):
        self.assertTrue(worklog.tool_worked("wrote parser.py"))
        for said in ("Tool error: ValueError: x", "Not done: this brain can only list", "Not run: the owner didn't approve",
                     '{"ok": false, "error": "x"}'):
            self.assertFalse(worklog.tool_worked(said), said)
        self.assertTrue(worklog.check_result("exit=0\n2 passed"))
        self.assertFalse(worklog.check_result("exit=1\n1 failed"))
        self.assertFalse(worklog.check_result("Check timed out after 90 seconds."))
        self.assertIsNone(worklog.check_result("Not run: the owner didn't approve running the project's code"))

    def test_said_out_loud(self):
        entries = [item(at=datetime(2026, 12, 5, 9, 30), brains=["normal"], asked="How strong is PLA?", files=[], checks=[],
                        tools=[], answer="PLA is strong enough for a shelf bracket. It softens around 60 C."),
                   item()]
        said = worklog.spoken(entries, "Garage Shelf", NOW)
        self.assertTrue(said.startswith("Here's the latest on Garage Shelf. Today at 2:10 PM"), said)
        self.assertIn("Main then Coding changed parser.py and test_parser.py, and the pytest check passed.", said)
        self.assertIn('Yesterday at 9:30 AM, for "How strong is PLA", Main answered: PLA is strong enough', said)
        self.assertEqual(worklog.spoken([], "Garage Shelf", NOW),
                         "Nothing's logged for Garage Shelf yet. I keep track from now on, whenever a brain works on it.")
        self.assertIn("ran into a problem and stopped", worklog.describe(item(outcome="error"), NOW))

    def test_given_to_a_brain_taking_over(self):
        lines = worklog.for_brain([item()]).splitlines()
        self.assertEqual(lines, ["- [Main+Coding] asked: Write a test for the parser.; files: parser.py, "
                                 "tests/test_parser.py; pytest: passed; answer: I wrote test_parser.py and the tests pass."])


class FilesWritten(unittest.TestCase):
    def test_the_project_notes_what_bmo_wrote(self):
        pm = manager(Path(tempfile.mkdtemp()))
        pm.create_project("Garage Shelf")
        pm.take_written()
        pm.write_workspace_file("notes/plan.txt", "hello")
        pm.replace_workspace_text("notes/plan.txt", "hello", "hi")
        self.assertEqual(pm.take_written(), ["notes/plan.txt", "notes/plan.txt"])
        self.assertEqual(pm.take_written(), [])
        self.assertEqual(pm.project_dir().name, pm.active_slug)


class DuringATurn(unittest.TestCase):
    def chat(self, open_project=True):
        c = Chat.__new__(Chat)
        c.project_manager = manager(Path(tempfile.mkdtemp()))
        if open_project:
            c.project_manager.create_project("Garage Shelf")
        c.active_profile_name = "normal"
        c._turn_cancelled = lambda: False
        c.said = []
        c._say_local = lambda command, text: c.said.append(text) or True
        return c

    def finish(self, c, *a, **k):
        c._finish_work_log(*a, **k)
        for thread in threading.enumerate():
            if thread.name == "bemo-worklog":
                thread.join(5)

    def test_a_turn_is_logged_after_it_ends(self):
        c = self.chat()
        c._start_work_log()
        c.project_manager.write_workspace_file("shelf.scad", "cube(10);")
        c._turn_log["brains"].append("coding")
        c._note_tool_for_work_log("run_project_check", {"kind": "pytest"}, "exit=0\nok")
        c._note_tool_for_work_log("read_project_file", {}, "Tool error: missing")
        self.finish(c, "Make the shelf model.", "Done, I made shelf.scad.")
        got = worklog.WorkLog(c.project_manager.project_dir()).recent()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["brains"], ["normal", "coding"])
        self.assertEqual(got[0]["files"], ["shelf.scad"])
        self.assertEqual(got[0]["checks"], [{"kind": "pytest", "passed": True}])
        self.assertEqual([t["ok"] for t in got[0]["tools"]], [True, False])
        self.assertEqual(got[0]["outcome"], "done")

    def test_no_project_no_log(self):
        c = self.chat(open_project=False)
        c._start_work_log()
        self.assertIsNone(c._turn_log)
        self.finish(c, "Hi.", "Hello!")  # nothing to write, nothing breaks

    def test_a_failed_turn_says_so(self):
        c = self.chat()
        c._start_work_log()
        self.finish(c, "Make the shelf model.", "", failed=True)
        self.assertEqual(worklog.WorkLog(c.project_manager.project_dir()).recent()[0]["outcome"], "error")

    def test_written_after_the_answer_and_not_in_its_way(self):
        respond = method_source('respond', source=SOURCE)
        self.assertLess(respond.index("self._start_work_log()"), respond.index("route_hops = 0"))
        finally_block = respond[respond.index("        finally:\n            self._finish_work_log("):]
        self.assertTrue(finally_block.startswith("        finally:\n            self._finish_work_log(user_input, full_response, failed=turn_failed,"))
        self.assertIn('threading.Thread(target=write, name="bemo-worklog", daemon=True).start()', SOURCE)
        c = self.chat()
        c._start_work_log()
        started = time.monotonic()
        c._finish_work_log("Make the shelf model.", "Done.")
        self.assertLess(time.monotonic() - started, 0.2)  # the answer's thread doesn't wait for the disk

    def test_only_a_brain_taking_over_gets_the_log(self):
        messages = SOURCE[SOURCE.index("            task_context = self.task_ledger.prompt_context("):]
        messages = messages[:messages.index("        # A plan's step (workbench W3)")]
        self.assertIn("recent = self._work_log_for_brain()", messages)
        self.assertLess(messages.index("if task_context:"), messages.index("recent = self._work_log_for_brain()"))


class Asking(unittest.TestCase):
    def chat(self):
        c = DuringATurn.chat(DuringATurn(), open_project=True)
        log = worklog.WorkLog(c.project_manager.project_dir())
        log.add(item())
        return c

    def test_ways_to_ask_with_a_project_open(self):
        for said in ("what did we do on this project", "What have we done on this project so far?", "what did we do last time",
                     "where did we leave off", "catch me up", "read the project log", "project blog", "work log",
                     "what have we done on the garage shelf project", "Where were we?"):
            c = self.chat()
            self.assertTrue(c._handle_work_log_question(said), said)
            self.assertTrue(c.said[0].startswith("Here's the latest on Garage Shelf."), said)

    def test_left_to_the_brain(self):
        c = self.chat()
        for said in ("what did you do today", "what have we done on the moon landing", "what's the weather",
                     "what did we do in history class"):
            if said == "what did you do today":
                c.project_manager.close_project()
            self.assertFalse(c._handle_work_log_question(said), said)


if __name__ == "__main__":
    unittest.main()
