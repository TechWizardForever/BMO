"""Heavy Coding on 2026-12-14: one file save ran 58 minutes, was cut off at his answer limit and dropped without a word,
and he started the same save again until the owner pressed Esc. Now he's told nothing was saved and to save in parts."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from chat_source import chat_source, method_source  # noqa: E402

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
SOURCE = chat_source()


class CutOffSave(unittest.TestCase):
    def block(self):
        start = SOURCE.index('if self._last_done_reason == "length":\n                    logger.warning("TOOLS ignored')
        return SOURCE[start:start + 2200]

    def test_told_and_carries_on(self):
        block = self.block()
        self.assertIn("NOTHING was saved", block)
        self.assertIn("append_text", block)
        self.assertIn("continue", block[:block.index("final_response = content")])

    def test_only_for_saves_by_a_project_brain_and_at_most_twice(self):
        block = self.block()
        self.assertIn('self.active_profile.get("project_tools")', block)
        self.assertIn("cut_saves < 2", block)
        self.assertIn("self._cut_off_saves = 0", method_source('_run_model_agent', source=SOURCE)[:400])

    def test_append_text_is_offered(self):
        self.assertIn("append_text {path,content} (adds to the end: big files in parts)", SOURCE)
        from systems.chat import Chat
        self.assertIn("append_text", Chat._PROJECT_FILE_ACTIONS)


class NoWaitingForAnOK(unittest.TestCase):
    """A coding brain on a job isn't left waiting for an OK when a command needs one (owner 2026-12-15)."""

    def test_sent_to_the_checks_instead(self):
        block = SOURCE[SOURCE.index('if result.get("confirmation_required") and self.active_profile.get("project_tools")'):][:1600]
        self.assertIn("run_project_check", block)
        self.assertIn("self.OWNER_STEP", block)  # a way out when the step is the owner's, not "keep working" (2026-12-16)
        self.assertLess(block.index("return ("), block.index("self._computer_action_pending = True"))


class RepeatedCalls(unittest.TestCase):
    """Live 2026-12-15: Heavy made server/, listed the project ("[no files]"), asked again, and BMO ended his Draw Chat
    job as stalled 4 minutes in."""

    def test_a_coding_brain_gets_three_chances_and_the_answers(self):
        block = SOURCE[SOURCE.index("# A coding brain on a job gets three chances, with the answers"):][:1800]
        self.assertIn('patience = 3 if self.active_profile.get("project_tools") and self._project_mode() else 1', block)
        self.assertIn("so they weren't run again", block)
        self.assertIn("earlier_results[fresh_keys[number]] = output_text", SOURCE)
        self.assertIn("repeat_rounds = 0", SOURCE)

    def test_an_empty_folder_shows(self):
        import tempfile as tf
        from systems.projects import ProjectManager
        root = Path(tf.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        pm.open_project(pm.create_project("Listing")["slug"])
        self.assertEqual(pm.list_workspace_files(), "[no files or folders yet]")
        (pm._workspace(pm.active_slug) / "server").mkdir()
        self.assertEqual(pm.list_workspace_files(), "server/ (empty folder)")
        pm.write_workspace_file("server/relay.py", "x = 1\n")
        self.assertEqual(pm.list_workspace_files(), "server/relay.py")


class MissingLibrary(unittest.TestCase):
    """Checks run on BMO's own Python, which has no websockets or pytest (2026-12-15): a check that fails for that says
    so, so the brain doesn't keep rewriting working code."""

    def test_said_plainly(self):
        from systems.chat import Chat
        note = Chat._missing_module_note("exit=1\nModuleNotFoundError: No module named 'websockets'\n")
        self.assertIn("websockets isn't installed", note)
        self.assertIn("requirements.txt", note)
        self.assertIn("pip install websockets", note)
        self.assertEqual(Chat._missing_module_note("exit=0\nRan 3 tests\nOK"), "")
        self.assertIn("pip install pytest", Chat._missing_module_note("python: No module named pytest"))
        self.assertIn("report + self._missing_module_note(report, pm.active_workspace)", SOURCE)


class ThinkingLoops(unittest.TestCase):
    """The owner, 2026-12-15: no thinking budgets (a 3,072 cap cut Heavy off mid-thought and he stopped without a word);
    a thinking loop is caught as it streams instead, and the brain is told to act."""

    def test_no_budgets(self):
        import config
        for model, spec in config.ENGINE_MODELS.items():
            self.assertNotIn("--reasoning-budget", spec.get("flags", []), model)

    def test_loops_caught_and_real_thinking_left_alone(self):
        from systems.stt_guard import thinking_is_looping
        paragraph = ("Wait, let me reconsider the message format. Each message needs an id, a room, a sender, a "
                     "timestamp and the strokes. Actually, let me reconsider that. ")
        plan = " ".join(f"Step {i}: write module {i} with its tests, then check it compiles and run the tests for "
                        f"module {i}." for i in range(200))
        self.assertTrue(thinking_is_looping(paragraph * 30))
        self.assertTrue(thinking_is_looping("I need to check the file. " * 300))
        self.assertFalse(thinking_is_looping(plan))  # long and regular, but moving on
        self.assertFalse(thinking_is_looping((ROOT / "systems" / "projects.py").read_text()[:60000]))
        self.assertFalse(thinking_is_looping(paragraph * 2))  # too short to judge

    def test_the_round_stops_and_the_job_carries_on(self):
        self.assertIn("if thinking_watch.feed(thinking_piece):", SOURCE)  # piece by piece, not re-read (2026-12-15)
        self.assertIn("thinking_watch = ThinkingWatch()", SOURCE)
        self.assertIn("self._thinking_looped = True", SOURCE)
        block = SOURCE[SOURCE.index("A coding brain on a job gets three chances here too"):][:2200]
        self.assertIn("if repeat_rounds > (3 if on_job else 1):", block)
        self.assertIn("Your thinking was going in circles", block)


class Fixes20261215(unittest.TestCase):
    def test_own_module_is_not_a_missing_library(self):
        import tempfile as tf
        from systems.chat import Chat
        work = Path(tf.mkdtemp())
        (work / "protocol.py").write_text("X = 1\n")
        (work / "client").mkdir()
        note = Chat._missing_module_note("ModuleNotFoundError: No module named 'protocol'", work)
        self.assertIn("your own module", note)
        self.assertNotIn("pip install", note)
        self.assertIn("your own module", Chat._missing_module_note("No module named 'client'", work))
        self.assertIn("pip install flask", Chat._missing_module_note("No module named 'flask'", work))

    def test_the_empty_edit_names_a_tool_he_has(self):
        self.assertIn('to replace all of it, use {self._whole_file_tool()}', SOURCE)
        self.assertNotIn('"Use write_project_file to write a whole file."', SOURCE)
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        c._writes_whole_files = lambda: True
        self.assertEqual(c._whole_file_tool(), "write_project_file")  # offered only where it's offered
        c._writes_whole_files = lambda: False
        self.assertEqual(c._whole_file_tool(), "computer_control write_text")

    def test_a_rebuilt_executable_replaces_the_old_one(self):
        # Run 3 left draw_chat and draw_chat.new side by side in dist/ (2026-12-15).
        source = (ROOT / "systems" / "projects.py").read_text()
        self.assertIn("os.replace(staged, destination)", source)

    def test_the_watch_costs_the_same_however_long(self):
        import time
        from systems.stt_guard import ThinkingWatch
        text = (ROOT / "systems" / "chat.py").read_text()[:200000]
        watch, started = ThinkingWatch(), time.perf_counter()
        for i in range(0, len(text), 4):
            watch.feed(text[i:i + 4])
        self.assertLess(time.perf_counter() - started, 5.0)
        self.assertFalse(watch.looping())


if __name__ == "__main__":
    unittest.main()
