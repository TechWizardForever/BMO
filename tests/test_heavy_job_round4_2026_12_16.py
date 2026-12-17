"""The overnight run of 2026-12-16 and the looks after it: Heavy saved BMO's own "[N lines, saved in the file...]" note as
files' content 71 times and BMO called the job done; and 35 more things found around it."""
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config
from systems.chat import Chat
from systems.projects import ProjectManager
from test_heavy_job_2026_12_15 import job_chat, play, project_manager


class BmosNotesAreNeverContent(unittest.TestCase):
    def test_every_kind_of_save_refuses_them(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        c.project_manager.write_workspace_file("a.py", "x = 1\n")
        for note in ("[36 lines, saved in the file: read it back if you need them]",
                     Chat._removed_note(36, "saved"), Chat._removed_note(5, "failed"),
                     "x = 1\n[... shortened to fit; this was used in an earlier step ...]"):
            for name, arguments in (
                    ("write_project_file", {"path": "b.py", "content": note}),
                    ("computer_control", {"action": "write_text", "args": {"path": "b.py", "content": note}}),
                    ("replace_project_text", {"path": "a.py", "old_text": "x = 1", "new_text": note}),
                    ("replace_project_lines", {"path": "a.py", "start_line": 1, "end_line": 1, "first_line": "x = 1",
                                               "new_text": note})):
                self.assertEqual(c._execute_tool(name, arguments), Chat.NOT_SAVED_NOTE, (name, note))
        self.assertFalse(c.project_manager._safe_workspace_path("b.py").exists())
        self.assertEqual(c.project_manager._safe_workspace_path("a.py").read_text(), "x = 1\n")

    def test_the_note_says_it_isnt_content(self):
        note = Chat._removed_note(36, "saved")
        self.assertIn("This note is not file content", note)
        self.assertNotIn("read it back", note)

    def test_real_code_that_mentions_lines_is_fine(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        said = c._execute_tool("write_project_file", {"path": "n.py", "content": 'NOTE = "[3 lines, saved]"\n'})
        self.assertIn("wrote n.py", said)


class SavesAndFiles(unittest.TestCase):
    def test_a_save_of_the_same_text_says_the_file_is_up_to_date(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        c._execute_tool("write_project_file", {"path": "a.py", "content": "x = 1\ny = 2\n"})
        said = c._execute_tool("write_project_file", {"path": "a.py", "content": "x = 1\ny = 2\n"})
        self.assertEqual(said, "a.py already has exactly this content (2 lines), so the file is up to date.")

    def test_a_third_identical_save_is_a_loop(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        c._turn_saves = {}
        for k in range(2):
            self.assertNotIn("Not saved", c._execute_tool("write_project_file", {"path": "a.py", "content": "x = 2\n"}))
            c._count_save()  # as the job loop does for a save that went through
        self.assertIn("Not saved again", c._execute_tool("write_project_file", {"path": "a.py", "content": "x = 2\n"}))

    def test_copied_line_numbers_come_off_a_whole_file(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        c._execute_tool("write_project_file", {"path": "a.py", "content": "1: def f():\n2:     return 1\n"})
        self.assertEqual(c.project_manager._safe_workspace_path("a.py").read_text(), "def f():\n    return 1\n")

    def test_moves_and_copies_inside_the_project(self):
        c = job_chat()
        pm = c.project_manager
        pm.write_workspace_file("client.py", "x = 1\n")
        said = c._execute_tool("computer_control", {"action": "move", "args": {"path": "client.py",
                                                                              "destination": "draw_chat/client.py"}})
        self.assertEqual(said, "moved client.py to draw_chat/client.py")
        self.assertTrue(pm._safe_workspace_path("draw_chat/client.py").is_file())
        self.assertFalse(pm._safe_workspace_path("client.py").exists())
        said = c._execute_tool("computer_control", {"action": "copy", "args": {"path": "draw_chat/client.py",
                                                                              "destination": "backup.py"}})
        self.assertEqual(said, "copied draw_chat/client.py to backup.py")

    def test_the_file_list_leaves_out_caches_and_builds(self):
        pm = project_manager()
        w = pm.active_workspace
        pm.write_workspace_file("draw_chat/ui.py", "x = 1\n")
        (w / "draw_chat/__pycache__").mkdir()
        (w / "draw_chat/__pycache__/ui.cpython-312.pyc").write_bytes(b"\0")
        (w / "dist").mkdir()
        (w / "dist/app").write_bytes(b"\0")
        self.assertEqual(pm.list_workspace_files(), "draw_chat/ui.py")

    def test_a_line_edit_shows_the_lines_after_it(self):
        pm = project_manager()
        pm.write_workspace_file("a.py", "a = 1\nb = 2\nc = 3\n")
        said = pm.replace_workspace_lines("a.py", 2, 2, "b = 2", "b = 20\nb2 = 21")
        self.assertIn("Now:\n1: a = 1\n2: b = 20\n3: b2 = 21\n4: c = 3", said)

    def test_the_saved_file_note_doesnt_send_him_back(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('return f"\\n[{relative}: {lines} lines; compiles.]"', source)
        self.assertNotIn("don't rewrite the whole file.]", source)


class Checks(unittest.TestCase):
    def test_esc_stops_a_running_check(self):
        pm = project_manager()
        pm.write_workspace_file("tests/test_slow.py", textwrap.dedent("""
            import time, unittest
            class T(unittest.TestCase):
                def test_slow(self):
                    time.sleep(60)
            """))
        stop = threading.Event()
        pm.cancel_check = stop.is_set
        threading.Timer(1.0, stop.set).start()
        started = time.monotonic()
        said = pm.run_project_check("python-unittest", 120)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(said, "Stopped: the owner stopped the turn, so the check was stopped too.")

    def test_esc_stops_the_built_programs_launch(self):
        pm = project_manager()
        stop = threading.Event()
        pm.cancel_check = stop.is_set
        threading.Timer(0.5, stop.set).start()
        script = Path(tempfile.mkdtemp()) / "app"
        script.write_text("#!/bin/sh\nsleep 60\n")
        script.chmod(0o755)
        started = time.monotonic()
        said = pm._launch_check(script, seconds=30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(said, "Stopped: the owner stopped the turn, so the check was stopped too.")

    def test_tests_get_five_minutes(self):
        self.assertEqual(config.PROJECT_TEST_TIMEOUT_SECONDS, 300)
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('in {"python-unittest", "pytest"}:\n                    timeout = int(getattr(config, '
                      '"PROJECT_TEST_TIMEOUT_SECONDS"', source)

    def test_a_crash_report_shows_only_the_app(self):
        pm = project_manager()
        pm.write_workspace_file("app.py", "import tkinter as tk\nroot = tk.Tk()\nraise ValueError('boom')\nroot.mainloop()\n")
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertIn("Traceback (most recent call last):", said)
        self.assertIn("ValueError: boom", said)
        self.assertNotIn("gui_smoke.py", said)
        self.assertNotIn("<frozen runpy>", said)


class TheJobsGaps(unittest.TestCase):
    def chat(self):
        c = job_chat()
        c._job_files = []
        c._job_checks = {}
        c._last_test_output = ""
        return c

    def test_what_keeps_a_job_from_done(self):
        c = self.chat()
        pm = c.project_manager
        pm.write_workspace_file("main.py", "[50 lines, saved in the file: read it back if you need them]")
        pm.write_workspace_file("ui.py", "def f(:\n")
        c._job_checks = {"python-gui-smoke": (False, "crash")}
        gaps = c._job_gaps("build it, run the tests, and write a README", "Let me try a different approach.",
                           "Ran 51 tests\nOK (skipped=2)")
        for part in ("main.py holds BMO's note instead of real content.", "ui.py doesn't compile.",
                     "2 tests were skipped", "The README isn't written yet.", "The app check found a crash.",
                     "The last answer said there was more to do."):
            self.assertIn(part, gaps)

    def test_a_finished_job_has_none(self):
        c = self.chat()
        c.project_manager.write_workspace_file("main.py", "x = 1\n")
        c.project_manager.write_workspace_file("README.md", "# x\n")
        self.assertEqual(c._job_gaps("build it, run the tests, and write a README",
                                     "All done. Let me know if you need anything else.", "Ran 3 tests\nOK"), "")

    def test_a_question_isnt_a_job(self):
        c = self.chat()
        c.project_manager.written = []
        self.assertEqual(c._job_gaps("Does this project have a README?", "Let's look at what it has.", ""), "")

    def test_files_the_request_names(self):
        c = self.chat()
        pm = c.project_manager
        pm.write_workspace_file("habit_tracker/__init__.py", "")
        pm.write_workspace_file("habit_tracker/store.py", "x = 1\n")
        pm.write_workspace_file("client.py", "x = 1\n")
        pm.write_workspace_file("README.md", "# x\n")
        pm.write_workspace_file("habit_tracker/ui.py", "x = 1\n")
        pm._safe_workspace_path("habit_tracker/ui.py").unlink()  # deleted along the way, as overnight
        c._execute_tool("computer_control", {"action": "move", "args": {"path": "client.py", "destination": "pkg/client.py"}})
        request = ("Write habit_tracker/store.py, habit_tracker/ui.py and store.py's tests in tests/test_store.py, keeping "
                   "data in habits.json. Move client.py into pkg, delete old_main.py, write requirements.txt and a README.")
        gaps = c._job_gaps(request, "All done.", "Ran 3 tests\nOK")
        self.assertIn("habit_tracker/ui.py, tests/test_store.py, requirements.txt aren't written yet.", gaps)
        for fine in ("habits.json", "client.py,", "old_main.py", "store.py,", "README"):
            self.assertNotIn(fine, gaps.replace("habit_tracker/ui.py", "").replace("tests/test_store.py", ""))

    def test_no_readme_wanted(self):
        c = self.chat()
        c.project_manager.write_workspace_file("main.py", "x = 1\n")
        self.assertEqual(c._job_gaps("Write main.py. No README needed.", "Done.", ""), "")

    def test_the_app_check_comes_before_done(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        block = source[source.index("answer_text = full_response"):]
        self.assertLess(block.index("_try_new_app"), block.index("gaps = getattr(self, \"_job_gaps\""))
        self.assertLess(block.index("gaps = getattr(self, \"_job_gaps\""), block.index("self.speak("))
        self.assertIn('summary = (answer_text if "```" not in answer_text', block)  # the report isn't read aloud
        self.assertIn('unfinished_work = "The requested executable isn\'t built yet."', block)


class TheExecutable(unittest.TestCase):
    def test_asked_for_in_more_ways(self):
        for said in ("Then the executable with python-package (path main.py, name app).",
                     "Explain building the executable from source.", "Package it as an executable."):
            self.assertTrue(Chat._wants_project_executable(said), said)
        self.assertFalse(Chat._wants_project_executable("Don't make an executable."))

    def test_the_app_started_by_main_is_built(self):
        c = job_chat()
        pm = c.project_manager
        pm.write_workspace_file("draw_chat/__init__.py", "")
        pm.write_workspace_file("draw_chat/client/__init__.py", "")
        pm.write_workspace_file("draw_chat/client/ui.py", "import tkinter as tk\nclass App:\n    def run(self):\n"
                                                           "        tk.Tk().mainloop()\n")
        pm.write_workspace_file("draw_chat/client/main.py", "from draw_chat.client.ui import App\n"
                                                             "if __name__ == '__main__':\n    App().run()\n")
        pm.write_workspace_file("draw_chat/protocol.py", "KINDS = ()\n")
        c._job_files = []
        c._build_project_executable = mock.Mock(return_value="exit=0\nExecutable built at dist/app")
        c._finish_requested_package()
        self.assertEqual(c._build_project_executable.call_args.args[0], "draw_chat/client/main.py")


class TheJobCarriesOn(unittest.TestCase):
    def test_fix_it_continues_a_paused_job(self):
        c = job_chat()
        c._job_waiting = "The app check found a crash."
        c.respond = mock.Mock()
        c._handle_one_request("Fix it")
        self.assertTrue(c.respond.call_args.args[0].startswith(Chat.KEEP_GOING_MARK))

    def test_keep_going_while_it_already_is(self):
        c = job_chat()
        c.said = []
        c.speak = c.said.append
        c._typed_inbox().append(Chat.KEEP_GOING_MARK + "Keep going on the job...")
        c.respond = mock.Mock()
        c._handle_one_request("keep going")
        self.assertEqual(c.said, [Chat.JOB_STILL_WORKING])
        c.respond.assert_not_called()

    def test_old_job_records_arent_kept_in_the_chat(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('recorded_input = str(user_input).split("\\n\\n" + self._STANDING, 1)[0]', source)

    def test_the_task_records_request_is_short_on_a_carried_on_turn(self):
        from systems.tasks import TaskLedger
        ledger = TaskLedger(Path(tempfile.mkdtemp()))
        task = {"id": "t", "status": "in_progress", "original_request": "x" * 3000, "checkpoints": [{"summary": "s"}]}
        self.assertIn("x" * 400 + " [...]", ledger.context(task, request_limit=400))
        self.assertIn("x" * 3000, ledger.context(task))


class Reminders(unittest.TestCase):
    def test_asked_again_once_the_code_has_changed(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        seen = play(c, [[("write_project_file", {"path": "a.py", "content": "x = 1\n"})], "Writing the next file.",
                        [("write_project_file", {"path": "b.py", "content": "y = 1\n"})], "Now the tests.", "Done."])
        c._run_model_agent("write the modules in the project and run the tests")
        asked = [m for m in seen["messages"] if "If the job isn't finished" in str(m.get("content", ""))]
        self.assertEqual(len(asked), 2)  # once for each new state of the code

    def test_no_invitation_to_stop_mid_job(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('nudge = "The previous response was empty. Take the next step of the job now with the tools."', source)
        self.assertNotIn("If it can't be fixed here, say exactly why.", source)
        self.assertGreaterEqual(source.count('logger.info("JOB nudge:'), 5)


class Wording(unittest.TestCase):
    def test_the_prompt_and_tools(self):
        prompt = config.MODEL_PROFILES["coding"]["system_prompt"]
        self.assertNotIn("after approval", prompt)
        self.assertIn("Run checks and tests freely", prompt)
        self.assertIn("Tkinter or Qt app", prompt)
        c = job_chat()
        desc = Chat._computer_control_description(c)
        self.assertNotIn("launch/run", desc)
        self.assertIn("Programs don't run during a project job", desc)

    def test_the_app_check_doesnt_read_a_path_aloud(self):
        self.assertNotIn("{name}", Chat.TRIED_APP_CRASHED + Chat.TRIED_APP_WORKS)
        self.assertNotIn("Say fix it", Chat.TRIED_APP_CRASHED)


class TheEngine(unittest.TestCase):
    def test_it_logs_what_it_read_fresh(self):
        from systems import engine
        with self.assertLogs("bemo-engine", level="INFO") as logs:
            engine._log_reading("heavy", {"prompt_eval_count": 8790}, {"prompt_n": 23, "draft_n": 10,
                                                                        "draft_n_accepted": 9})
        self.assertIn("heavy read 23 new of 8790 tokens; MTP kept 9 of 10 guesses", logs.output[0])



class TheAuditAfterThem(unittest.TestCase):
    """What the look back over the Dec 15-16 fixes found (2026-12-16)."""

    def test_the_import_check_never_starts_the_app(self):
        pm = project_manager()
        pm.write_workspace_file("pkg/__init__.py", "")
        pm.write_workspace_file("pkg/app.py", "def main():\n    import time\n    time.sleep(60)\n")
        pm.write_workspace_file("pkg/__main__.py", "from pkg.app import main\nmain()\n")
        started = time.monotonic()
        said = pm.run_project_check("python-import", 30)
        self.assertLess(time.monotonic() - started, 25)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertIn("ok      pkg.app", said)
        self.assertNotIn("__main__", said)

    def test_a_silent_hung_test_is_named(self):
        pm = project_manager()
        pm.write_workspace_file("tests/test_hangs.py", textwrap.dedent("""
            import time, unittest
            class T(unittest.TestCase):
                def test_silent(self):
                    time.sleep(60)
            """))
        said = pm.run_project_check("python-unittest", 6)
        self.assertIn("timed out after 6 seconds", said)
        self.assertIn("test_hangs.py", said)
        self.assertIn("test_silent", said)

    def test_a_passing_run_reads_as_before(self):
        pm = project_manager()
        pm.write_workspace_file("tests/test_ok.py", "import unittest\nclass T(unittest.TestCase):\n"
                                                    "    def test_ok(self):\n        pass\n")
        self.assertEqual(pm.run_project_check("python-unittest", 60, pattern="test_ok.py").splitlines()[-1], "OK")
        self.assertEqual(pm.run_project_check("python-unittest", 60, pattern="test_none.py"),
                         "Not run: unittest discovery found no tests.")

    def test_no_emoji_where_the_stream_isnt(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('extra = strip_emoji(str(self._response_content(response) or "")).strip()', source)
        self.assertIn('steps = plan.parse_draft(strip_emoji(str(self._response_content(response) or "")))', source)

    def test_bmos_log_line_claims_no_count_it_never_gets(self):
        self.assertNotIn("cached_tokens", (ROOT / "systems" / "chat.py").read_text())

    def test_only_the_calls_his_thinking_ends_with(self):
        from systems.tool_text import trailing_calls, recover_tool_calls
        call = "<function=read_project_file>\n<parameter=path>\na.py\n</parameter>\n</function>"
        drafted = f"I could do {call} but no, the tests first. Let me think more."
        self.assertEqual(trailing_calls(drafted), (drafted, ""))
        before, closing = trailing_calls(f"Draft: {call} no.\nSo:\n<tool_call>\n{call}\n</tool_call>\n{call}\n")
        self.assertEqual(before, f"Draft: {call} no.\nSo:\n")
        self.assertEqual(len(recover_tool_calls(closing, {"read_project_file"})[0]), 2)


class TheBenchmarksLessons(unittest.TestCase):
    """What the habit tracker benchmark showed (2026-12-16)."""

    BUGGY_APP = textwrap.dedent("""
        import tkinter as tk
        class App:
            def __init__(self):
                self.root = tk.Tk()
                self.entry = tk.Entry(self.root)
                self.entry.pack()
                tk.Button(self.root, text="Add", command=self.add).pack()
                tk.Button(self.root, text="Remove", command=self.remove).pack()
                self.items = tk.Listbox(self.root)
                self.items.pack()
                self.names = []
            def refresh(self):
                self.items.delete(0, "end")
                for name in self.names:
                    self.items.insert("end", f"{name} ({self.streak})")  # never set, as in the benchmark
            def add(self):
                if self.entry.get():
                    self.names.append(self.entry.get())
                    self.refresh()
            def remove(self):
                picked = self.items.curselection()
                if picked:
                    del self.names[picked[0]]
                    self.refresh()
        if __name__ == "__main__":
            App()
            tk.mainloop()
        """)

    def test_the_app_check_types_into_the_boxes(self):
        pm = project_manager()
        pm.write_workspace_file("app.py", self.BUGGY_APP)
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertIn("Pressing 'Add' with 1 typed in each box and each list's first item picked crashed:", said)
        self.assertIn("AttributeError", said)
        self.assertIn("with the boxes empty, then again with 1 typed in each box", said)
        pm.write_workspace_file("app.py", self.BUGGY_APP.replace("({self.streak})", "(0)"))
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertIn("; 0 crash(es).", said)

    def test_an_app_without_boxes_is_pressed_once(self):
        pm = project_manager()
        pm.write_workspace_file("app.py", "import tkinter as tk\nroot = tk.Tk()\ntk.Button(root, text='Hi').pack()\n"
                                          "root.mainloop()\n")
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertIn("Pressed 1 button(s) and menu command(s); 0 crash(es).", said)

    def test_the_qt_app_check_types_into_the_boxes(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("no PySide6 here")
        pm = project_manager()
        pm.write_workspace_file("qt_app.py", textwrap.dedent("""
            from PySide6 import QtWidgets
            app = QtWidgets.QApplication([])
            window = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(window)
            box, items = QtWidgets.QLineEdit(), QtWidgets.QListWidget()
            button = QtWidgets.QPushButton("Add")
            def add():
                if box.text():
                    items.addItem(box.text() + undefined_name)
            button.clicked.connect(add)
            for w in (box, button, items):
                layout.addWidget(w)
            window.show()
            app.exec()
            """))
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertIn("Pressing 'Add' with 1 typed in each box and each list's first item picked crashed:", said)
        self.assertIn("NameError", said)

    def test_heavys_saves_keep_their_text(self):
        long_text = "x = 1\n" * 120
        for keeps in (True, False):
            c = job_chat()
            c._fit_tool_rounds = mock.Mock()
            c._writes_whole_files = lambda: True
            c._keeps_saved_text = lambda keeps=keeps: keeps
            c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
            seen = play(c, [[("write_project_file", {"path": "a.py", "content": long_text})], "Done."])
            c._run_model_agent("write a.py")
            sent = [m for m in seen["messages"] if m.get("tool_calls")][0]["tool_calls"][0]["function"]["arguments"]
            if keeps:
                self.assertEqual(sent["content"], long_text)  # nothing for him to copy
            else:
                self.assertIn("(BMO removed these 121 lines", sent["content"])  # Fast Coding's small room, as before

    def test_only_heavy_keeps_them(self):
        c = job_chat()
        for name, profile in config.MODEL_PROFILES.items():
            c.active_profile_name = name
            kept = bool((config.ENGINE_MODELS.get(profile.get("model")) or {}).get("keep_thinking"))
            self.assertEqual(Chat._keeps_saved_text(c), kept, name)

    def test_the_same_new_line_at_other_lines_isnt_a_loop(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        c.project_manager.write_workspace_file("ui.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
        line = "    self.today = date.today()"
        said = []
        c._execute_tool = (lambda original: lambda name, arguments: said.append(original(name, arguments)) or said[-1])(
            c._execute_tool)
        play(c, [[("replace_project_lines", {"path": "ui.py", "start_line": 1, "end_line": 1, "first_line": "zz",
                                             "new_text": line})],
                 [("replace_project_lines", {"path": "ui.py", "start_line": 2, "end_line": 2, "first_line": "b = 2",
                                             "new_text": line})],
                 [("replace_project_lines", {"path": "ui.py", "start_line": 3, "end_line": 3, "first_line": "c = 3",
                                             "new_text": line})], "Done."])
        c._run_model_agent("fix ui.py")
        self.assertFalse(any("Not saved again" in s for s in said), said)
        self.assertEqual(c.project_manager._safe_workspace_path("ui.py").read_text().count(line), 2)

    def test_an_unchanged_save_isnt_a_failed_edit(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._writes_whole_files = lambda: True
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        play(c, [[("write_project_file", {"path": "a.py", "content": "x = 1\n"})],
                 [("write_project_file", {"path": "a.py", "content": "x = 1\n"})], "Done."])
        c._run_model_agent("write a.py")
        self.assertEqual(getattr(c, "_turn_failed_edits", []), [])

    def test_the_warm_up_offers_the_jobs_tools(self):
        c = job_chat()
        c._tool_schemas_for_active_profile = Chat._tool_schemas_for_active_profile.__get__(c)
        names = lambda text: sorted(t["function"]["name"] for t in c._tool_schemas_for_active_profile(text))
        warm_up = names("Startup readiness probe. Reply with exactly READY. Do not call tools.")
        job = names("Build a small Tkinter habit tracker in Python, as the package habit_tracker, run the tests, write "
                    "README.md and build the executable with python-package.")
        self.assertEqual(warm_up, job)
        self.assertIn("request_local_tools", job)


class TheDesktopDetour(unittest.TestCase):
    """The expense report's "it doesn't open" turn (2026-12-16): 27 minutes of refused ways to install a launcher."""

    def chat(self):
        c = job_chat()
        c._job_files, c._job_checks, c._last_test_output = [], {}, ""
        c._project_check_evidence = []
        c.project_manager.write_workspace_file("expense_report/expense_report.desktop", "[Desktop Entry]\n")
        return c

    def test_a_step_only_the_owner_can_do_asks_once_for_the_steps(self):
        c = self.chat()
        c._turn_owner_walls = 2
        said = "I need to write the desktop file to the correct system location."
        self.assertEqual(c._job_gaps("it doesn't open, fix that", said, ""), Chat.OWNER_GAP)
        self.assertEqual(c._job_gaps("it doesn't open, fix that", said, ""), "")  # once a job, never a loop
        c = self.chat()
        c._turn_owner_walls = 0
        self.assertEqual(c._job_gaps("it doesn't open, fix that", "Let me try running a simple command to install the "
                                     "desktop file — even though it needs approval, it may prompt you:", ""),
                         Chat.OWNER_GAP)
        self.assertEqual(c._job_gaps("write the client", "Now I'll write the client module.", ""),
                         "The last answer said there was more to do.")
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn("            self._owner_steps_asked = False\n", source)  # a new request asks again

    def test_a_job_runs_no_programs_and_says_so_plainly(self):
        c = job_chat()
        c._active_task_id = None
        c._turn_owner_walls = 0
        c.supervisor = mock.Mock()
        for action in ("run", "admin_run", "launch", "hotkey", "terminate"):
            said = c._execute_tool("computer_control", {"action": action, "args": {"argv": ["/usr/bin/true"]}})
            self.assertEqual(said, "Not done: during a project job, computer control only lists, reads and writes "
                                   "files; programs don't run and the desktop isn't used. Test with run_project_check. "
                                   + Chat.OWNER_STEP, action)
        c.supervisor.computer_action.assert_not_called()
        self.assertEqual(c._turn_owner_walls, 5)

    def test_a_turn_that_checked_something_still_carries_on(self):
        c = self.chat()
        c._turn_owner_walls = 1
        c._project_check_evidence = [("python-unittest", True, "r1")]
        self.assertEqual(c._job_gaps("write the client", "Now I'll write the client module.", ""),
                         "The last answer said there was more to do.")

    def test_the_owners_new_request_drops_bmos_queued_keep_going(self):
        from systems.typing_box import Typed
        c = job_chat()
        inbox = c._typed_inbox()
        inbox.extend([Typed("turn it into a desktop app"), Typed(Chat.KEEP_GOING_MARK + "Keep going on the job...")])
        c._drop_queued_keep_going()
        self.assertEqual(list(inbox), ["turn it into a desktop app"])
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('getattr(self, "_drop_queued_keep_going", lambda: None)()', source)  # respond's reset, new request

    def test_a_save_outside_the_project_says_where_it_went(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        c._turn_owner_walls = 0
        said = c._execute_tool("write_project_file", {"path": "/home/someone/.local/share/applications/app.desktop",
                                                      "content": "[Desktop Entry]\n"})
        self.assertIn("The path you gave is outside the project, so it's in the project as app.desktop.", said)
        self.assertIn(Chat.OWNER_STEP, said)
        said = c._execute_tool("computer_control", {"action": "write_text", "args": {
            "path": "/home/someone/.local/share/applications/b.desktop", "content": "[Desktop Entry]\n"}})
        self.assertIn("so it's in the project as b.desktop", said)
        self.assertEqual(c._turn_owner_walls, 2)

    def test_a_copy_out_of_the_project_is_refused_plainly(self):
        c = job_chat()
        c.project_manager.write_workspace_file("app.desktop", "x\n")
        said = c._execute_tool("computer_control", {"action": "copy", "args": {
            "path": "app.desktop", "destination": "/home/someone/.local/share/applications/app.desktop"}})
        self.assertEqual(said, "Not done: /home/someone/.local/share/applications/app.desktop is outside the project, "
                               "so nothing was copied. " + Chat.OWNER_STEP)
        self.assertNotIn("subpath", said)

    def test_a_write_without_its_path_or_text(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        self.assertEqual(c._execute_tool("computer_control", {"action": "write_text"}),
                         "Not done: that write_text arrived without its path or its content, so nothing was saved. "
                         "Send it again with both, or save the file with write_project_file.")

    def test_the_ok_refusal_gives_a_way_out(self):
        c = job_chat()
        c._active_task_id = None
        c._turn_owner_walls = 0
        c.supervisor = mock.Mock()
        c.supervisor.computer_action = mock.Mock(return_value={"ok": False, "confirmation_required": True})
        outside = tempfile.NamedTemporaryFile(delete=False, suffix=".txt").name  # a real file outside the project
        said = c._execute_tool("computer_control", {"action": "delete", "args": {"path": outside}})
        self.assertTrue(said.endswith("They need no OK. " + Chat.OWNER_STEP), said)
        self.assertEqual(c._turn_owner_walls, 1)

    def test_the_nudges_give_a_way_out(self):
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertEqual(source.count('then carry on step by step. " + self.OWNER_STEP)'), 1)  # the thinking loop's
        self.assertEqual(source.count('or run run_project_check. "\n' + " " * 37 + "+ self.OWNER_STEP)"), 1)  # repeats

    def test_a_carried_on_turn_reads_the_owners_own_words(self):
        c = job_chat()
        c._job_request = "build it and open it on my desktop"
        c._agent_request = Chat.KEEP_GOING_MARK + "Keep going on the job you were given..."
        self.assertEqual(c._owners_words(), "build it and open it on my desktop")
        c._agent_request = "write the client"
        self.assertEqual(c._owners_words(), "write the client")

    def test_a_call_with_unreadable_arguments_is_said_not_dropped(self):
        from systems import engine
        broken = '{"path": "a.py", "content": "x\\q"'
        out = engine._tool_calls_out([{"function": {"name": "write_project_file", "arguments": broken}}])
        self.assertEqual(out, [{"function": {"name": "write_project_file", "arguments": {"__unreadable__": len(broken)}}}])
        c = job_chat()
        self.assertTrue(c._execute_tool("write_project_file", {"__unreadable__": 35}).startswith(
            "Not done: that call's arguments arrived broken"))

    def test_a_stop_while_writing_keeps_what_was_read(self):
        import threading
        from types import SimpleNamespace
        from systems import engine
        e = engine.Engine.__new__(engine.Engine)
        e.lock = threading.Lock()
        e.idle, e.busy, e.default_keep_alive = threading.Condition(e.lock), 2, 300  # one lock, as the engine has
        body = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]}
        loaded = SimpleNamespace(chain=["old"], tokens=9000, fresh=False, expires_at=None, saveable=True)
        e.end(loaded, body, completed=False, read_all=True)
        self.assertEqual((loaded.chain, loaded.fresh, loaded.saveable), (engine.chain_of(body), False, False))
        e.end(loaded, body, completed=False)  # stopped while still reading: unknown, as before
        self.assertEqual((loaded.chain, loaded.fresh), ([], True))

    def test_the_relay_notes_when_writing_began(self):
        import io
        from systems import engine
        h = engine._Handler.__new__(engine._Handler)
        h.send_response = h.send_header = lambda *a: None
        h.end_headers = lambda: None
        h.wfile = io.BytesIO()
        progress = {"writing": False}
        lines = [b'data: {"choices": [{"delta": {"reasoning_content": "hm"}}]}\n']  # cut off: no [DONE]
        self.assertEqual(h._relay_stream("heavy", lines, 0.0, 0.0, False, progress), (False, 0))
        self.assertTrue(progress["writing"])

    def test_the_loop_watch_logs_its_numbers(self):
        from systems.stt_guard import ThinkingWatch
        watch = ThinkingWatch()
        watch.feed("A first thought about the parser. A second about the tests.")
        self.assertRegex(watch.numbers(), r"^\d\.\d\d distinct words, \d+ of \d+ sentences repeated$")


class TheTestRuns(unittest.TestCase):
    """What running the four test prompts in BMO showed (2026-12-16)."""

    def test_a_big_file_that_broke_is_fixed_where_it_broke(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        big = "".join(f"x{i} = {i}\n" for i in range(150)) + "def f(:\n"
        arguments = {"path": "big.py", "content": big}
        said = c._saved_python_note("write_project_file", arguments, c._execute_tool("write_project_file", arguments))
        self.assertIn("It does NOT compile", said)
        self.assertIn("Fix it there with replace_project_lines; the rest of the file is saved, so there's no need to "
                      "write it all again.]", said)
        arguments = {"path": "small.py", "content": "def f(:\n"}
        small = c._saved_python_note("write_project_file", arguments, c._execute_tool("write_project_file", arguments))
        self.assertIn("It does NOT compile", small)
        self.assertNotIn("Fix it there", small)  # a small one may as well be written again


class TheClosingTest(unittest.TestCase):
    """The 30-minute closing test (2026-12-16): a PySide6 app with the usual main()."""

    def test_a_qt_app_that_exits_through_main_still_has_its_window(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("no PySide6 here")
        pm = project_manager()
        pm.write_workspace_file("app/__init__.py", "")
        pm.write_workspace_file("app/main.py", textwrap.dedent("""
            import sys
            from PySide6 import QtWidgets
            def main():
                app = QtWidgets.QApplication(sys.argv)
                window = QtWidgets.QMainWindow()
                window.setCentralWidget(QtWidgets.QPushButton("Go"))
                window.show()
                sys.exit(app.exec())
            if __name__ == "__main__":
                main()
            """))
        said = pm.run_project_check("python-gui-smoke", 60)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertNotIn("opened no window", said)


class TheClosingTestsStops(unittest.TestCase):
    def test_keep_going_after_a_stop_carries_on_the_same_task(self):
        from systems.tasks import TaskLedger
        ledger = TaskLedger(Path(tempfile.mkdtemp()))
        task = ledger.begin_task("Build a PySide6 unit converter...", project_slug="uc", current_role="heavy")
        ledger.interrupt("Turn stopped: cancelled")
        again = ledger.begin_task(Chat.KEEP_GOING_MARK + "Keep going...", project_slug="uc", current_role="heavy",
                                  resume_task_id=task["id"])
        self.assertEqual((again["id"], again["original_request"]), (task["id"], "Build a PySide6 unit converter..."))
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('getattr(self.task_ledger, "interrupt", self.task_ledger.cancel)(f"Turn stopped: {reason}")', source)


class TheVoiceTest(unittest.TestCase):
    def test_hey_bmo_good_night_puts_him_to_sleep(self):
        for said in ("good night", "Good night!", "good night.", "hey bmo, good night"):
            self.assertTrue(Chat._is_good_night(said), said)
        for said in ("good night everyone", "goodnight moon", "have a good night"):
            self.assertFalse(Chat._is_good_night(said), said)
        source = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('if getattr(self, "_current_turn_explicit_wake", False) and self._is_good_night(normalized):\n'
                      "            normalized = config.CANONICAL_SLEEP_PHRASE", source)  # only after an explicit Hey BMO


class TheSecondVoiceTest(unittest.TestCase):
    """Movies, reminders, the alarm and the radio, said aloud (2026-12-16)."""

    def test_go_to_a_time_time_left_and_subtitles_while_watching(self):
        c = Chat.__new__(Chat)
        for said in ("go to 10 minutes.", "how much time is left?", "turn on subtitles", "skip 10 minutes.",
                     "back 15 seconds."):
            self.assertTrue(c._watching_command(said), said)
        self.assertFalse(c._watching_command("what's the capital of France"))

    def test_what_whisper_leaves_at_the_start(self):
        for heard, meant in (("'s set an alarm.", "set an alarm."), ("Kemo sent an alarm for 730 AM.", "set an alarm for 730 AM."),
                             ("Memo opened the file manager.", "open the file manager."),
                             ("So, play the radio.", "play the radio."), ("Sentimental songs please", "Sentimental songs please")):
            self.assertEqual(Chat._as_said(heard), meant)

    def test_times_as_whisper_writes_them(self):
        from systems import reminders
        seven_thirty = reminders.parse("set an alarm for 7:30 am")["due"]
        for said in ("set an alarm for 7.30.", "set an alarm for 7.30 am", "set an alarm for 730 AM."):
            self.assertEqual(reminders.parse(said)["due"], seven_thirty, said)
        self.assertEqual(reminders.parse("set a timer for 1.25 hours")["seconds"], 4500)  # durations as before
        self.assertEqual(reminders.parse("set a timer for 100 minutes")["seconds"], 6000)

    def chat(self):
        c = Chat.__new__(Chat)
        c.said = []
        c._say_local = lambda command, text: c.said.append(text) or True
        c.voice_gate = mock.Mock()
        c.supervisor = mock.Mock()
        c.supervisor.request = mock.Mock(return_value={"ok": True, "say": "Done."})
        c._movie_running = lambda: False
        return c

    def test_the_answer_to_what_to_remind_you_about(self):
        c = self.chat()
        self.assertTrue(c._handle_reminder_command("remind me in two hours"))
        self.assertIn("What should I remind you about?", c.said[-1])
        self.assertTrue(c._handle_reminder_command("to stretch"))
        kwargs = c.supervisor.request.call_args.kwargs
        self.assertEqual((kwargs["op"], kwargs["task"], kwargs["seconds"]), ("add", "stretch", 7200))

    def test_the_answer_to_what_time(self):
        c = self.chat()
        self.assertTrue(c._handle_reminder_command("set an alarm"))
        self.assertIn("For what time?", c.said[-1])
        c._handle_reminder_command("seven thirty")
        from systems import reminders
        self.assertEqual(c.supervisor.request.call_args.kwargs["due"], reminders.parse("set an alarm for 7:30")["due"])

    def test_an_old_question_isnt_answered_by_something_else(self):
        c = self.chat()
        c._handle_reminder_command("remind me in two hours")
        c._reminder_waiting["until"] = 0  # long ago
        self.assertFalse(c._handle_reminder_command("to stretch"))

    def test_the_radio_says_what_it_played(self):
        self.assertIn('logger.info("RADIO play {} ({} stations): {}"', (ROOT / "systems" / "chat.py").read_text())

if __name__ == "__main__":
    unittest.main()
