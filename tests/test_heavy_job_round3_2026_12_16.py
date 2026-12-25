"""The final look at Heavy Coding's jobs (2026-12-16): the app check ran ui.py instead of the main.py that starts it; a
passing test run that left its relay running was reported timed out; tests opened windows over BMO's face; Fast Coding's
quick edits got an extra question; builds landed beside the entry file; a command-line build was called crashed; Esc
then "keep going" started a new job; paused music lost its "keep going"; the record at a trim said "last turn"; and
Engineering read its whole run again after a word from BMO."""
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config
from systems.chat import Chat
from test_heavy_job_2026_12_15 import job_chat, play, project_manager
from chat_source import chat_source  # noqa: E402
from windows_skips import every_test_in, full_edition  # noqa: E402


def write(pm, relative, text):
    pm.write_workspace_file(relative, textwrap.dedent(text))


def package_app(pm, guard_in_ui=False):
    write(pm, "draw_chat/__init__.py", "")
    write(pm, "draw_chat/client/__init__.py", "")
    write(pm, "draw_chat/client/ui.py", """
        import tkinter as tk

        class App:
            def __init__(self):
                self.root = tk.Tk()
                tk.Button(self.root, text="Send", command=lambda: None).pack()
            def run(self):
                self.root.mainloop()
        """ + ("\nif __name__ == '__main__':\n    App().run()\n" if guard_in_ui else ""))
    write(pm, "draw_chat/client/main.py", """
        from draw_chat.client.ui import App

        if __name__ == "__main__":
            App().run()
        """)


class TheAppsEntry(unittest.TestCase):
    def test_started_from_the_file_that_starts_it(self):
        pm = project_manager()
        package_app(pm)
        self.assertEqual(pm._app_entry(pm.active_workspace, "draw_chat/client/ui.py"), "draw_chat/client/main.py")
        said = pm.run_project_check("python-gui-smoke", 90)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertIn("draw_chat/client/ui.py:\n(Started from draw_chat/client/main.py, which starts it.)", said)

    def test_an_app_that_starts_itself_runs_itself(self):
        pm = project_manager()
        package_app(pm, guard_in_ui=True)
        self.assertEqual(pm._app_entry(pm.active_workspace, "draw_chat/client/ui.py"), "draw_chat/client/ui.py")

    def test_relative_and_same_folder_imports(self):
        pm = project_manager()
        write(pm, "app/__init__.py", "")
        write(pm, "app/window.py", "import tkinter\n")
        write(pm, "app/run.py", "from .window import X\nif __name__ == '__main__':\n    pass\n")
        self.assertEqual(pm._app_entry(pm.active_workspace, "app/window.py"), "app/run.py")
        write(pm, "flat/game.py", "import tkinter\n")
        write(pm, "flat/start.py", "import game\nif __name__ == '__main__':\n    pass\n")
        write(pm, "tests/test_game.py", "import game\nif __name__ == '__main__':\n    pass\n")  # tests aren't entries
        self.assertEqual(pm._app_entry(pm.active_workspace, "flat/game.py"), "flat/start.py")


class TestRuns(unittest.TestCase):
    def test_a_passing_run_that_leaves_a_server_running(self):
        pm = project_manager()
        write(pm, "tests/test_relay.py", """
            import subprocess, unittest
            class T(unittest.TestCase):
                def test_relay(self):
                    subprocess.Popen(["sleep", "300"])
            """)
        said = pm.run_project_check("python-unittest", 30)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertIn("[It left 1 process running, such as a server a test started; stopped now.]", said)

    def test_on_a_hidden_screen(self):
        pm = project_manager()
        write(pm, "tests/test_screen.py", f"""
            import os, unittest
            class T(unittest.TestCase):
                def test_screen(self):
                    self.assertEqual(os.environ.get("QT_QPA_PLATFORM"), "offscreen")
                    self.assertNotEqual(os.environ.get("DISPLAY"), {os.environ.get('DISPLAY')!r})
            """)
        if not __import__("shutil").which("xvfb-run"):
            self.skipTest("no xvfb here")
        said = pm.run_project_check("python-unittest", 60)
        self.assertTrue(said.startswith("exit=0"), said)


class Builds(unittest.TestCase):
    def test_in_the_projects_own_dist(self):
        source = (ROOT / "systems" / "projects.py").read_text()
        self.assertIn('dist = self._safe_workspace_path("dist", writing=True)', source)
        self.assertIn('"dist", "build"))', source)  # left out of the app check's copy

    def test_a_command_line_program_is_asked_for_help(self):
        pm = project_manager()
        folder = Path(tempfile.mkdtemp())
        needs_args, broken = folder / "scout", folder / "broken"
        needs_args.write_text("#!/bin/sh\necho 'usage: scout [-h] folder'\nexit 2\n")
        broken.write_text("#!/bin/sh\necho 'Traceback (most recent call last):'\necho \"ModuleNotFoundError: x\"\nexit 1\n")
        for f in (needs_args, broken):
            f.chmod(0o755)
        self.assertEqual(pm._launch_check(needs_args, seconds=5, window=False), "")
        self.assertIn("ModuleNotFoundError", pm._launch_check(broken, seconds=5, window=False))


class TheJob(unittest.TestCase):
    def test_no_extra_question_when_no_tests_were_asked_for(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        play(c, [[("write_project_file", {"path": "relay.py", "content": "x = 1\n"})], "Added the relay."])
        self.assertEqual(c._run_model_agent("add a relay to the project"), "Added the relay.")

    def test_judged_on_the_owners_request_in_a_carried_on_turn(self):
        c = job_chat()
        c._job_request = "build it and run the tests"
        self.assertTrue(c._job_wants_tests(Chat.KEEP_GOING_MARK + "Keep going... run the checks"))
        c._job_request = "build it"
        self.assertFalse(c._job_wants_tests(Chat.KEEP_GOING_MARK + "Keep going... run the checks"))

    def test_stopped_with_esc_then_keep_going(self):
        source = chat_source()
        block = source[source.index('logger.warning("TURN ended without an answer: {}", reason)'):][:600]
        self.assertIn('reason == "cancelled" and self.active_profile.get("project_tools") and self._project_mode()', block)
        self.assertIn("self._job_waiting =", block)

    def test_paused_music_keeps_its_keep_going(self):
        c = job_chat()
        c._game_or_video_open = lambda: False
        c._music_playing = lambda: False
        c._music = lambda op, **kw: {"ok": True, "playing": False, "paused": True, "song": "A Song"}
        self.assertTrue(c._media_holds_keep_going())
        c._music = lambda op, **kw: {"ok": True, "playing": False, "paused": False, "song": None}
        self.assertFalse(c._media_holds_keep_going())

    def test_the_record_at_a_trim_says_this_turn(self):
        c = job_chat()
        c._turn_failed_edits = ["replace_project_text on a.py: not found"]
        self.assertIn("Edits that failed so far this turn", c._job_standing(at_trim=True))
        self.assertIn("Edits that failed last turn", c._job_standing())


class Engineering(unittest.TestCase):
    def test_a_word_from_bmo_goes_inside_the_last_tool_result(self):
        c = job_chat()
        model = config.MODEL_PROFILES["engineering"]["model"]
        if "--reasoning-format" not in config.ENGINE_MODELS.get(model, {}).get("flags", []):
            self.skipTest("Engineering isn't on the engine here")
        c.active_profile_name = "engineering"
        messages = [{"role": "user", "content": "go"}, {"role": "tool", "content": "42"}]
        c._nudge(messages, "Take the next step.")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[-1]["content"], "42\n\n[BMO: Take the next step.]")

    def test_heavy_still_gets_its_own_message(self):
        c = job_chat()
        messages = [{"role": "user", "content": "go"}, {"role": "tool", "content": "42"}]
        c._nudge(messages, "Take the next step.")
        self.assertEqual(messages[-1], {"role": "system", "content": "Take the next step."})


every_test_in(globals(), full_edition("Heavy Coding's project jobs"))


if __name__ == "__main__":
    unittest.main()
