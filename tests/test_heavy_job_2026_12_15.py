"""Heavy Coding's run 4 (2026-12-15), where about two of his three and a quarter hours went to BMO's side of the job:
a message from BMO mid-job made the engine read the whole job again; a read after a trim, or after a change, got 600
characters of the old answer; failed saves stayed in the chat in full; the trim came at two thirds of his room; a whole
file through computer_control was escaped as one long field and lost; he retyped whole files to replace them; and each
turn he carried on into started without knowing what had failed."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config
from systems import engine
from systems.chat import Chat
from systems.projects import ProjectManager
from test_compaction import chat as base_chat
from windows_skips import every_test_in, full_edition  # noqa: E402


def project_manager():
    root = Path(tempfile.mkdtemp())
    pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                        exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                        retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
    pm.open_project(pm.create_project("Job")["slug"])
    return pm


def job_chat():
    """A coding brain on a job in an open project, its rounds played by the test."""
    c = base_chat()
    c.project_manager.create_project("Job")
    c.project_manager.open_project("job")
    c._open_project_list("project mode")
    c.active_profile_name = "heavy-coding" if "heavy-coding" in config.MODEL_PROFILES else "coding"
    c.supervisor = None
    c._selected_image_paths = []
    c._gui_task = {}
    c._voice_on = lambda: False
    c._turn_cancelled = lambda: False
    c._ollama_messages = lambda q, **kw: [{"role": "system", "content": "You are BMO."}, {"role": "user", "content": q}]
    c._gui_preobserve = mock.Mock(return_value=[])
    c._ensure_selected_images_on_messages = mock.Mock()
    c._tracer = mock.Mock()
    c._tool_schemas_for_active_profile = mock.Mock(return_value=[])
    return c


def play(c, rounds):
    """Each round is a list of tool calls, or the final words; returns the messages of the last request."""
    rounds, seen = iter(rounds), {}

    def stream(messages, tools, **kwargs):
        seen["messages"] = messages
        step = next(rounds)
        if isinstance(step, str):
            return {"role": "assistant", "content": step}, step, []
        calls = [{"function": {"name": name, "arguments": arguments}} for name, arguments in step]
        return {"role": "assistant", "content": "", "tool_calls": calls}, "", calls

    c._stream_chat_round = stream
    return seen


class TheEngine(unittest.TestCase):
    def test_thinking_goes_back_only_when_kept(self):
        messages = [{"role": "user", "content": "go"},
                    {"role": "assistant", "content": "", "thinking": "read a.py first",
                     "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]},
                    {"role": "tool", "content": "x = 1", "tool_name": "read_file"}]
        self.assertNotIn("reasoning_content", engine.to_openai_messages(messages)[1])
        self.assertEqual(engine.to_openai_messages(messages, keep_thinking=True)[1]["reasoning_content"],
                         "read a.py first")
        body = engine.to_openai_body({"messages": messages, "think": True}, {},
                                     {"chat_template_kwargs": {"preserve_thinking": True}}, keep_thinking=True)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": True, "preserve_thinking": True})
        self.assertEqual(body["messages"][1]["reasoning_content"], "read a.py first")
        # Gemma's own setting still wins over the request's, as before.
        self.assertEqual(engine.to_openai_body({"messages": [], "think": True}, {},
                                               {"chat_template_kwargs": {"enable_thinking": False}})
                         ["chat_template_kwargs"], {"enable_thinking": False})

    def test_heavy_keeps_his_thinking(self):
        if "heavy-coding" not in config.MODEL_PROFILES:
            self.skipTest("no Heavy Coding here")
        spec = config.ENGINE_MODELS[config.MODEL_PROFILES["heavy-coding"]["model"]]
        self.assertTrue(spec["keep_thinking"])
        self.assertTrue(spec["request"]["chat_template_kwargs"]["preserve_thinking"])
        # Qwen's own draft layer, two tokens ahead; not with 16 reading threads, which made it slower (measured).
        self.assertIn("mtp:n_max=2,p_min=0.0", spec["flags"])
        self.assertNotIn("-tb", spec["flags"])

    def test_the_log_shows_what_was_read_again(self):
        stats = engine._stats({"prompt_tokens": 8790}, {"prompt_n": 23}, "stop", 0.0, 0.0)
        self.assertEqual(stats["prompt_eval_cached_count"], 8767)
        self.assertNotIn("prompt_eval_cached_count", engine._stats({}, {}, "stop", 0.0, 0.0))

    def test_a_file_with_real_line_breaks_in_a_field_still_reads(self):
        raw = '{"action": "write_text", "args": {"path": "a.py", "content": "x = 1\ny = 2\n"}}'
        calls = engine._tool_calls_out([{"function": {"name": "computer_control", "arguments": raw}}])
        self.assertEqual(calls[0]["function"]["arguments"]["args"]["content"], "x = 1\ny = 2\n")


class RepeatsAndTrims(unittest.TestCase):
    def test_a_read_after_a_trim_runs_again(self):
        c = job_chat()
        c.project_manager.write_workspace_file("a.py", "x = 1\n")
        read = ("read_project_file", {"path": "a.py"})
        play(c, [[read], [read], "done", "done"])  # asked once whether he's finished: a.py was saved this turn

        def trim(messages, tools):
            if any(m.get("role") == "tool" for m in messages):
                c._context_cuts = getattr(c, "_context_cuts", 0) + 1
        c._fit_tool_rounds = trim
        c._execute_tool = mock.Mock(return_value="1: x = 1")
        c._run_model_agent("fix a.py")
        self.assertEqual(c._execute_tool.call_count, 2)

    def test_a_computer_control_read_after_a_change_runs_again(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        read = ("computer_control", {"action": "read_text", "args": {"path": "a.py"}})
        edit = ("replace_project_text", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"})
        c.project_manager.write_workspace_file("a.py", "x = 1\n")
        play(c, [[read], [edit], [read], "done", "done"])  # asked once whether he's finished after the edit
        calls = []

        def execute(name, arguments):
            calls.append(name)
            return c._execute_project_tool(name, arguments) if name != "computer_control" else \
                c._project_file_action("read_text", arguments["args"])
        c._execute_tool = execute
        c._run_model_agent("fix a.py")
        self.assertEqual(calls, ["computer_control", "replace_project_text", "computer_control"])

    def test_an_unchanged_read_is_still_caught(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        read = ("read_project_file", {"path": "a.py"})
        play(c, [[read], [read], "done"])
        c._execute_tool = mock.Mock(return_value="1: x = 1")
        c._run_model_agent("fix a.py")
        self.assertEqual(c._execute_tool.call_count, 1)


class FailedSaves(unittest.TestCase):
    def test_a_failed_edit_keeps_none_of_its_text(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        big = "\n".join(f"line {i}" for i in range(200))
        edit = ("replace_project_text", {"path": "a.py", "old_text": big, "new_text": big + "\nmore"})
        seen = play(c, [[edit], "done"])
        c._execute_tool = mock.Mock(return_value="Tool error: ValueError: Exact old_text was not found.")
        c._run_model_agent("fix a.py")
        step = next(m for m in seen["messages"] if m.get("tool_calls"))
        arguments = step["tool_calls"][0]["function"]["arguments"]
        self.assertEqual(arguments["old_text"], "(BMO removed these 200 lines from this step to save room; this call failed, "
                                                 "so nothing in the file changed. This note is not file content.)")
        self.assertTrue(arguments["new_text"].startswith("(BMO removed these 201 lines"))
        self.assertEqual(len(c._turn_failed_edits), 1)
        self.assertIn("replace_project_text on a.py", c._turn_failed_edits[0])

    def test_a_failed_read_is_not_a_failed_edit(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        play(c, [[("computer_control", {"action": "read_text", "args": {"path": "nope.py"}})], "done"])
        c._execute_tool = mock.Mock(return_value="Not done: no such file")
        c._run_model_agent("fix a.py")
        self.assertEqual(c._turn_failed_edits, [])

    def test_args_as_one_text_are_read_or_refused_plainly(self):
        c = job_chat()
        c._writes_whole_files = lambda: True
        text = '{"path": "game.py", "content": "print(1)\nprint(2)\n"}'  # real line breaks inside the string
        said = c._execute_tool("computer_control", {"action": "write_text", "args": text})
        self.assertIn("wrote game.py", said)
        self.assertEqual(c.project_manager._safe_workspace_path("game.py").read_text(), "print(1)\nprint(2)\n")
        said = c._execute_tool("computer_control", {"action": "write_text", "args": "path: x.py content: oops"})
        self.assertIn("nothing was saved", said)
        self.assertIn("write_project_file", said)


class TheTrim(unittest.TestCase):
    def chat(self):
        c = Chat.__new__(Chat)
        c.active_profile_name = "heavy-coding" if "heavy-coding" in config.MODEL_PROFILES else "coding"
        c._effective_context = lambda: 10000
        c._reply_reserve_tokens = lambda: 2000
        return c

    def test_measured_characters_a_token(self):
        c = self.chat()
        code = "x = compute(alpha, beta)  # a line of code\n" * 200  # 8,800 characters
        messages = [{"role": "user", "content": "go"}, {"role": "assistant", "content": "", "tool_calls": []},
                    {"role": "tool", "content": code}]
        self.assertEqual(c._fit_tool_rounds(messages, []), 0)  # under 8,000 tokens at 2.6 (20,800 characters)
        c._last_prompt_tokens = (2600, 10000)  # the engine counted 8,800+ characters as 2,600 tokens: about 3.4
        messages += [{"role": "assistant", "content": "", "tool_calls": []},
                     {"role": "tool", "content": code + code[:len(code) // 2]}]
        # About 22,000 characters: over the room at 2.6 a token (20,800), under the measured room (about 25,000).
        self.assertEqual(c._fit_tool_rounds(messages, []), 0)
        self.assertGreater(c._fit_ratio[1], 3.0)
        messages.append({"role": "tool", "content": code})  # and well over it, a trim
        self.assertGreater(c._fit_tool_rounds(messages, []), 0)
        self.assertEqual(c._context_cuts, 1)

    def test_never_under_the_cautious_ratio_and_only_this_chat(self):
        c = self.chat()
        messages = [{"role": "user", "content": "go"}, {"role": "tool", "content": "a" * 5000}]
        c._fit_tool_rounds(messages, [])
        c._last_prompt_tokens = (9000, 10000)  # fewer characters a token than 2.6: the 2.6 stays
        c._fit_tool_rounds(messages, [])
        self.assertEqual(c._fit_ratio[1], config.PROMPT_CHAR_PER_TOKEN_BUDGET)
        other = [{"role": "user", "content": "go"}]
        c._fit_tool_rounds(other, [])
        self.assertIsNot(c._fit_ratio[0], other)

    def test_thinking_counts_and_older_thinking_is_shortened(self):
        c = self.chat()
        messages = [{"role": "user", "content": "go"}]
        for i in range(6):
            messages += [{"role": "assistant", "content": "", "thinking": "t" * 3000,
                          "tool_calls": [{"function": {"name": "read_project_file", "arguments": {"path": f"{i}.py"}}}]},
                         {"role": "tool", "content": "r" * 1000}]
        cut = c._fit_tool_rounds(messages, [])
        self.assertGreater(cut, 0)
        self.assertEqual(c._context_cuts, 1)
        self.assertLess(len(messages[1]["thinking"]), 400)


class FilesAndEdits(unittest.TestCase):
    def test_line_edit_checks_its_first_line_and_keeps_line_endings(self):
        pm = project_manager()
        pm.write_workspace_file("a.py", "a = 1\r\nb = 2\r\nc = 3\r\n")
        said = pm.replace_workspace_lines("a.py", 2, 2, "2: b = 2", "b = 20\nb2 = 21\n")
        self.assertIn("replaced lines 2-2 of a.py with 2 lines (now lines 2-3)", said)
        self.assertEqual(pm._safe_workspace_path("a.py").read_bytes(), b"a = 1\r\nb = 20\r\nb2 = 21\r\nc = 3\r\n")
        with self.assertRaises(ValueError) as caught:
            pm.replace_workspace_lines("a.py", 2, 2, "c = 3", "x")
        self.assertIn("That line is at 4 now", str(caught.exception))
        with self.assertRaises(ValueError):
            pm.replace_workspace_lines("a.py", 3, 9, "b2 = 21", "x")
        self.assertIn("deleted", pm.replace_workspace_lines("a.py", 3, 3, "b2 = 21", ""))
        self.assertEqual(pm._safe_workspace_path("a.py").read_bytes(), b"a = 1\r\nb = 20\r\nc = 3\r\n")
        self.assertEqual(pm.written[-1], "a.py")

    def test_copied_line_numbers_are_taken_off_only_when_needed(self):
        pm = project_manager()
        pm.write_workspace_file("a.py", "def f():\n    return 1\n")
        pm.replace_workspace_text("a.py", "1: def f():\n2:     return 1", "1: def f():\n2:     return 2")
        self.assertEqual(pm._safe_workspace_path("a.py").read_text(), "def f():\n    return 2\n")
        pm.write_workspace_file("b.yaml", "1: one\n2: two\n")  # numbers that are the file's own stay
        pm.replace_workspace_text("b.yaml", "1: one", "1: uno")
        self.assertEqual(pm._safe_workspace_path("b.yaml").read_text(), "1: uno\n2: two\n")
        self.assertIsNone(ProjectManager._without_read_numbers("3: a\n5: b"))  # not one after another

    def test_a_miss_says_where_it_parts_from_the_file(self):
        pm = project_manager()
        pm.write_workspace_file("a.py", "def f():\n    x = 1\n    return x\n")
        with self.assertRaises(ValueError) as caught:
            pm.replace_workspace_text("a.py", "def f():\n    x = 2\n    return x", "pass")
        said = str(caught.exception)
        self.assertIn("matches the file from line 1 to line 1, then differs at line 2", said)
        self.assertIn("2:     x = 1", said)
        self.assertIn("Nothing was changed", said)
        with self.assertRaises(ValueError) as caught:
            pm.replace_workspace_text("a.py", "def f():  \n    x = 1   ", "pass")
        self.assertIn("except for spaces at the ends of lines", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            pm.replace_workspace_text("a.py", "  def f():\n    x = 1", "pass")
        self.assertIn("its first line is line 1 of the file, but indented differently", str(caught.exception))

    def test_the_line_edit_is_a_project_tool(self):
        c = job_chat()
        c.project_manager.write_workspace_file("a.py", "x = 1\n")
        said = c._execute_tool("replace_project_lines", {"path": "a.py", "start_line": 1, "end_line": 1,
                                                         "first_line": "x = 1", "new_text": "x = 2"})
        self.assertIn("replaced lines 1-1", said)
        self.assertIn("Tool error", c._execute_tool("replace_project_lines", {
            "path": "a.py", "start_line": 1, "end_line": 1, "first_line": "y", "new_text": "z"}))
        names = {t["function"]["name"] for t in Chat._project_tool_schemas()}
        self.assertIn("replace_project_lines", names)
        self.assertIn("replace_project_lines", Chat._PROJECT_WRITE_TOOLS)
        c.active_profile_name = "normal"  # only brains made for project work change files
        self.assertIn("Not done", c._execute_tool("replace_project_lines", {
            "path": "a.py", "start_line": 1, "end_line": 1, "first_line": "x = 2", "new_text": "z"}))

    def test_a_whole_file_tool_on_the_engine(self):
        c = job_chat()
        c._tool_schemas_for_active_profile = Chat._tool_schemas_for_active_profile.__get__(c)
        c._writes_whole_files = lambda: True
        names = {t["function"]["name"] for t in c._tool_schemas_for_active_profile("write the client in the project")}
        self.assertIn("write_project_file", names)
        self.assertTrue({"gui", "select_image", "select_project_image"}.isdisjoint(names))
        c._writes_whole_files = lambda: False
        c._project_tools_offered = {}
        names = {t["function"]["name"] for t in c._tool_schemas_for_active_profile("write the client in the project")}
        self.assertNotIn("write_project_file", names)

    def test_the_jobs_own_file_is_replaced_in_a_later_turn(self):
        c = job_chat()
        c._turn_drafts = {}
        c._write_project_draft("client.py", "v1\n")
        c._job_files = ["client.py"]
        c._turn_drafts = {}  # the turn the job carried on into
        said = c._execute_tool("write_project_file", {"path": "client.py", "content": "v2\n"})
        self.assertIn("wrote client.py", said)
        self.assertEqual(c.project_manager._safe_workspace_path("client.py").read_text(), "v2\n")
        self.assertFalse(c.project_manager._safe_workspace_path("client_2.py").exists())
        c._job_files, c._turn_drafts = [], {}  # a file that isn't the job's own is still kept beside it
        c._execute_tool("write_project_file", {"path": "client.py", "content": "v3\n"})
        self.assertTrue(c.project_manager._safe_workspace_path("client_2.py").exists())

    def test_append_text_is_an_action_the_tool_lists(self):
        c = job_chat()
        schema = next(s["function"] for s in Chat._shared_tool_schemas(c) if s["function"]["name"] == "computer_control")
        self.assertIn("append_text", schema["parameters"]["properties"]["action"]["enum"])


class TheJobCarriesOn(unittest.TestCase):
    def test_the_next_turn_hears_where_the_job_stands(self):
        c = job_chat()
        c._project_check_evidence = []
        c.project_manager.write_workspace_file("client.py", "def f(:\n")
        c.project_manager.write_workspace_file("server.py", "x = 1\n")
        c._job_files = ["server.py"]
        c._job_checks = {"python-unittest": (False, "AssertionError: welcome != connected"), "python-compile": (True, "")}
        c._turn_failed_edits = ["replace_project_text on client.py: Tool error: ValueError: Exact old_text was not found."]
        c._queue_job_continuation("A functional check failed on the current files.")
        message = c._typed_inbox()[-1]
        self.assertIn("Where the job stands (BMO's own record):", message)
        self.assertIn("server.py (1 lines, compiles)", message)
        self.assertIn("client.py (1 lines, does NOT compile", message)
        self.assertIn("python-unittest FAILED: ...AssertionError: welcome != connected", message)
        self.assertIn("python-compile passed", message)
        self.assertIn("Edits that failed last turn (nothing changed): replace_project_text on client.py", message)

    def test_a_failing_check_isnt_where_a_turn_ends(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        check = ("run_project_check", {"kind": "python-unittest"})
        seen = play(c, [[check], "All done.", "Still done.", "Done, really."])
        c._execute_tool = mock.Mock(return_value="exit=1\nFAILED (failures=1)")
        self.assertEqual(c._run_model_agent("write the relay and run the tests"), "Done, really.")
        told = [m for m in seen["messages"] if m.get("role") == "system" and "check failed" in m.get("content", "")]
        self.assertEqual(len(told), 2)  # twice at most

    def test_a_passing_or_changed_check_ends_the_turn(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        play(c, [[("run_project_check", {"kind": "python-unittest"})], "All done."])
        c._execute_tool = mock.Mock(return_value="exit=0\nOK")
        self.assertEqual(c._run_model_agent("write the relay and run the tests"), "All done.")


every_test_in(globals(), full_edition("Heavy Coding's project jobs"))


if __name__ == "__main__":
    unittest.main()
