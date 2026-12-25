"""A long coding task (2026-12-12): Coding's room, written files kept short in his chat, and project files done with
the project's own tools instead of a computer action that waits for a spoken OK."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from systems.chat import Chat  # noqa: E402
from systems.projects import ProjectManager  # noqa: E402
from chat_source import chat_source  # noqa: E402
from windows_skips import every_test_in, full_edition  # noqa: E402


class CodingRoom(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py", ".md"),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.slug = self.pm.create_project("Coding Test")["slug"]
        self.pm.open_project(self.slug)
        self.ws = self.pm._workspace(self.slug)
        self.c = Chat.__new__(Chat)
        self.c.project_manager = self.pm

    def test_the_room_on_the_engine(self):
        if not config.ENGINE_READY:
            self.skipTest("no engine on this computer")
        self.assertEqual(config.MODEL_PROFILES["coding"]["num_ctx"], 49152)
        self.assertEqual(config.ENGINE_MODELS[config.MODEL_PROFILES["coding"]["model"]]["ctx"], 49152)
        self.assertEqual(config.MODEL_PROFILES["coding"]["num_predict"], 16384)  # a third of its room (2026-12-15)

    def test_executable_request_builds_saved_source_and_reports_actual_path(self):
        self.pm.write_workspace_file("scout/folder_size_scout.py", "print('hello')\n")
        self.c._confirm_by_voice = mock.Mock(return_value=True)
        build_report = f"exit=0\nExecutable built at {self.ws / 'scout/dist/folder-size-scout'}"
        with mock.patch.object(self.pm, "run_project_check", return_value=build_report) as run:
            self.assertTrue(self.c._wants_project_executable("Turn scout.py into a standalone Linux executable."))
            self.assertFalse(self.c._wants_project_executable("Don't build an executable."))
            self.assertEqual(self.c._finish_requested_package(), build_report.split("\n", 1)[1])
            self.assertEqual(self.c._finish_requested_package(), build_report.split("\n", 1)[1])
        run.assert_called_once_with("python-package", config.PROJECT_PACKAGE_TIMEOUT_SECONDS,
                                    path=str(self.ws / "scout/folder_size_scout.py"))
        self.assertIn("Type yes", self.c._confirm_by_voice.call_args.args[0])

    def test_cancelled_executable_request_does_not_ask_again(self):
        self.pm.write_workspace_file("app.py", "print('hello')\n")
        self.c._confirm_by_voice = mock.Mock(return_value=False)
        with mock.patch.object(self.pm, "run_project_check") as run:
            self.assertIn("not approved", self.c._execute_project_tool(
                "run_project_check", {"kind": "python-package", "path": "app.py"}))
            self.assertIn("not approved", self.c._finish_requested_package())
        run.assert_not_called()
        self.c._confirm_by_voice.assert_called_once()

    def test_edit_after_packaging_rebuilds_before_reporting_completion(self):
        self.pm.write_workspace_file("app.py", "print('first')\n")
        self.c._confirm_by_voice = mock.Mock(return_value=True)
        with mock.patch.object(self.pm, "run_project_check", side_effect=[
            "exit=0\nExecutable built at dist/app",
            "exit=0\nExecutable built at dist/app_2",
        ]) as run:
            self.c._build_project_executable("app.py")
            self.pm.replace_workspace_text("app.py", "first", "second")
            self.assertEqual(self.c._finish_requested_package(), "Executable built at dist/app_2")
        self.assertEqual(run.call_count, 2)
        self.c._confirm_by_voice.assert_called_once()

    def test_python_packager_includes_literal_and_explicit_resources(self):
        self.pm.write_workspace_file("scripts/app.py", "from pathlib import Path\n"
                                     "message = Path(__file__).with_name('message.txt')\n"
                                     "icon = Path(__file__).parent / 'assets' / 'icon.txt'\n")
        for name in ("message.txt", "assets/icon.txt", "assets/extra.txt", "unrelated.txt"):
            self.pm.write_workspace_file(f"scripts/{name}", "hello\n")
        src = self.ws / "scripts"
        resources = self.pm._python_package_data(src / "app.py", ["assets/extra.txt"])
        self.assertEqual(resources, [src / "assets/extra.txt", src / "assets/icon.txt", src / "message.txt"])
        with self.assertRaises(ValueError):
            self.pm._python_package_data(src / "app.py", ["../outside.txt"])

    def test_project_files_use_the_projects_tools(self):
        c, ws = self.c, self.ws
        path = str(ws / "task_manager.py")
        self.assertEqual(c._project_file_action("write_text", {"path": path, "content": "print('v1')\n"}),
                         "wrote task_manager.py")
        self.assertIn("print('v1')", c._project_file_action("read_text", {"path": path, "start_line": 1, "max_lines": 5}))
        self.assertEqual(c._project_file_action("mkdir", {"path": str(ws / "tests")}), "made the folder tests")
        said = c._project_file_action("delete", {"path": path})  # no spoken OK: it's kept in the history
        self.assertTrue(said.startswith("deleted task_manager.py"), said)
        self.assertFalse((ws / "task_manager.py").exists())
        self.assertTrue(self.pm.undo_last_bemo_change()["ok"])  # and it comes back
        self.assertEqual((ws / "task_manager.py").read_text(), "print('v1')\n")
        self.assertIsNone(c._project_file_action("delete", {"path": str(Path.home() / "elsewhere.py")}))  # the computer's
        self.assertIsNone(c._project_file_action("run", {"path": path}))
        # A bare name is the project's, never the folder BMO runs from (his own code).
        self.assertEqual(c._project_file_action("write_text", {"path": "notes.txt", "content": "n\n"}), "wrote notes.txt")
        self.assertEqual((ws / "notes.txt").read_text(), "n\n")
        self.assertIsNone(c._project_file_action("write_text", {"path": "../escape.txt", "content": "x"}))

    def test_full_paths_inside_the_project_are_fine(self):
        # Coding benchmark 2026-12-12: Qwen3.6's 23,281-character rewrite was refused for naming the file by its full
        # path, and today's Coding brain's whole program was dropped for the same reason.
        pm, ws = self.pm, self.ws
        self.assertEqual(pm._safe_workspace_path(str(ws / "app.py")), (ws / "app.py").resolve())
        pm.write_workspace_file(str(ws / "src" / "app.py"), "x = 1\n")
        self.assertEqual((ws / "src" / "app.py").read_text(), "x = 1\n")
        for away in (str(Path.home() / "task_manager.py"), "/etc/passwd", "~/task_manager.py", str(ws / ".." / "x.py")):
            with self.assertRaises(ValueError, msg=away):
                pm._safe_workspace_path(away, writing=True)

    def _saving_chat(self):
        c = self.c
        c._confirm_by_voice = lambda *a, **k: False
        c._details_hint = lambda: ""
        return c

    def test_a_code_block_named_by_its_full_path(self):
        from systems.code_blocks import extract_files
        ask = "Create a desktop task manager app in a single Python file."
        inside = f"File: {self.ws / 'task_manager.py'}\n```python\nprint('tasks')\n```\n"
        self.assertEqual([f.path for f in extract_files(inside, ask)], [str(self.ws / "task_manager.py")])
        c = self._saving_chat()
        self.assertEqual(c._save_code_blocks(ask, inside), "I saved task_manager.py in the project.")
        self.assertEqual((self.ws / "task_manager.py").read_text(), "print('tasks')\n")

    def test_a_code_block_aimed_outside_the_project_lands_in_it(self):
        # Benchmark 2026-12-12: "File: /home/bemo/task_manager.py" lost the whole program. Now it's kept in the
        # project under its own name (where undo covers it), and nothing outside is touched.
        ask = "Create a desktop task manager app in a single Python file."
        away = Path.home() / "bmo_test_never_written.py"
        c = self._saving_chat()
        note = c._save_code_blocks(ask, f"File: {away}\n```python\nprint('tasks')\n```\n")
        self.assertEqual(note, "bmo_test_never_written.py was meant for outside the project, so I saved it in the "
                               "project instead.")
        self.assertEqual((self.ws / "bmo_test_never_written.py").read_text(), "print('tasks')\n")
        self.assertFalse(away.exists())
        both = ("File: app.py\n```python\nprint('a')\n```\n\nFile: /etc/other.py\n```python\nprint('b')\n```\n")
        self.assertEqual(c._save_code_blocks(ask, both), "I saved app.py and other.py in the project. other.py was "
                                                         "meant for outside the project, so I saved it in the project "
                                                         "instead.")
        self.assertEqual((self.ws / "other.py").read_text(), "print('b')\n")

    def test_the_brains_tools_aimed_outside_the_project_land_in_it(self):
        c = self.c
        c._moved_into_project = []
        away = Path.home() / "bmo_test_never_written.py"
        said = c._execute_project_tool("write_project_file", {"path": str(away), "content": "v1\n"})
        self.assertIn("it's in the project as bmo_test_never_written.py", said)
        self.assertEqual((self.ws / "bmo_test_never_written.py").read_text(), "v1\n")
        said = c._execute_project_tool("replace_project_text", {"path": str(away), "old_text": "v1", "new_text": "v2"})
        self.assertNotIn("Tool error", said)
        self.assertEqual((self.ws / "bmo_test_never_written.py").read_text(), "v2\n")
        self.assertFalse(away.exists())
        self.assertEqual(c._moved_into_project, ["bmo_test_never_written.py"])
        inside = c._execute_project_tool("write_project_file", {"path": str(self.ws / "ok.py"), "content": "x\n"})
        self.assertNotIn("outside", inside)  # a full path inside the project is just used

    def test_outside_edit_only_follows_its_own_successful_save(self):
        path = "/elsewhere/config.py"
        self.pm.write_workspace_file("config.py", "enabled = False\n")
        edit = {"path": path, "old_text": "False", "new_text": "True"}
        self.assertIn("Tool error", self.c._execute_project_tool("replace_project_text", edit))
        self.assertFalse(getattr(self.c, "_moved_into_project", []))
        self.c._execute_project_tool("write_project_file", {"path": path, "content": "other = False\n"})
        self.assertIn("other = False", self.c._execute_project_tool("read_project_file", {"path": path}))
        self.assertIn("config_2.py", self.c._execute_project_tool("replace_project_text", edit))
        self.assertEqual((self.ws / "config.py").read_text(), "enabled = False\n")
        self.assertEqual((self.ws / "config_2.py").read_text(), "other = True\n")

    def test_failed_delete_snapshot_puts_file_back(self):
        self.pm.write_workspace_file("draft.py", "print(1)\n")
        snapshot = self.pm.snapshot
        with mock.patch.object(self.pm, "snapshot", side_effect=lambda msg: (
                snapshot(msg) if msg.startswith("Bemo: before") else {"ok": False})):
            with self.assertRaises(RuntimeError):
                self.pm.delete_workspace_file("draft.py")
        self.assertEqual((self.ws / "draft.py").read_text(), "print(1)\n")

    def test_long_file_read_reports_exact_continuation(self):
        self.pm.write_workspace_file("long.py", "\n".join("x" * 100 for _ in range(150)))
        args = {"path": "long.py"}
        result = self.c._execute_project_tool("read_project_file", args)
        import re
        line = int(re.search(r"start_line=(\d+)", result)[1])
        self.assertLessEqual(len(result), config.MODEL_TOOL_RESULT_CHAR_BUDGET)
        self.assertTrue(self.c._execute_project_tool("read_project_file", {**args, "start_line": line})
                        .startswith(f"{line}: "))

    def test_reads_entire_oversized_line_of_a_file_coding_can_save(self):
        import re
        content = "α" * (self.pm.max_file_bytes // 2 + 100) + "END"
        self.pm.write_workspace_file("long.json", content)
        args = {"path": "long.json", "start_line": 1}
        chunks = []
        while True:
            result = self.c._execute_project_tool("read_project_file", args)
            self.assertLessEqual(len(result), config.MODEL_TOOL_RESULT_CHAR_BUDGET)
            chunks.append(result.splitlines()[0].partition(" ")[2])
            continuation = re.search(r"start_column=(\d+)", result)
            if not continuation:
                break
            args["start_column"] = int(continuation[1])
        self.assertEqual("".join(chunks), content)

    def test_project_file_count_excludes_git_internals(self):
        internals = self.ws / ".git" / "objects"
        internals.mkdir(parents=True, exist_ok=True)
        (internals / "example").write_text("git metadata")
        self.assertEqual(self.pm.file_count(self.slug), 0)
        self.pm.write_workspace_file("notes.txt", "one")
        self.assertEqual(self.pm.file_count(self.slug), 1)

    def test_a_written_file_becomes_a_note_in_the_chat(self):
        code = "x = 1\n" * 3000
        message = {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "write_project_file", "arguments": {"path": "a.py", "content": code}}},
            {"function": {"name": "computer_control", "arguments": {"action": "write_text",
                                                                    "args": {"path": "/x/b.py", "content": code}}}},
            {"function": {"name": "write_project_file", "arguments": {"path": "c.py", "content": "short"}}}]}
        self.c._shorten_written(message, [0, 1, 2])
        calls = message["tool_calls"]
        self.assertEqual(calls[0]["function"]["arguments"]["content"],
                         "(BMO removed these 3001 lines from this step to save room; the file has them. This note is not "
                         "file content.)")
        self.assertEqual(calls[1]["function"]["arguments"]["args"]["content"],
                         "(BMO removed these 3001 lines from this step to save room; the file has them. This note is not "
                         "file content.)")
        self.assertEqual(calls[1]["function"]["arguments"]["action"], "write_text")
        self.assertEqual(calls[2]["function"]["arguments"]["content"], "short")  # small ones stay


class NothingLostAtTheEdges(unittest.TestCase):
    """Follow-up 2026-12-13: answers never cut off, nothing left out, files named oddly still found."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py", ".md"),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.slug = self.pm.create_project("Edge Test")["slug"]
        self.pm.open_project(self.slug)
        self.ws = self.pm._workspace(self.slug)
        self.c = Chat.__new__(Chat)
        self.c.project_manager = self.pm
        self.c._moved_into_project = []
        self.c._confirm_by_voice = lambda *a, **k: False
        self.c._details_hint = lambda: ""

    def test_every_brain_keeps_room_for_its_whole_answer(self):
        for name, profile in config.MODEL_PROFILES.items():
            self.assertEqual(profile["reply_reserve"], profile["num_predict"], name)
            room = int(profile.get("num_ctx") or config.ENGINE_MODELS.get(profile["model"], {}).get("ctx")
                       or config.OLLAMA_NUM_CTX)
            # Its tidy point still fits beside its whole answer, so the reserve never squeezes a normal chat.
            self.assertLessEqual(config.compact_tokens_for(name), room - profile["reply_reserve"], name)
        if "heavy-coding" in config.MODEL_PROFILES:
            self.assertFalse(config.MODEL_PROFILES["heavy-coding"]["chat_cap"])  # thinking would eat 320 tokens

    def test_a_file_written_outside_is_read_back_and_an_empty_edit_creates_it(self):
        c, away = self.c, str(Path.home() / "bmo_edge_never_written.py")
        said = c._execute_project_tool("replace_project_text", {"path": away, "old_text": "", "new_text": "x = 1\n"})
        self.assertNotIn("Tool error", said)
        self.assertEqual((self.ws / "bmo_edge_never_written.py").read_text(), "x = 1\n")
        self.assertIn("x = 1", c._execute_project_tool("read_project_file", {"path": away}))
        self.assertFalse(Path(away).exists())
        # The project's own .git folder stays refused: never turned into a file of that name at the top.
        said = c._execute_project_tool("replace_project_text", {"path": str(self.ws / ".git" / "config"),
                                                                "old_text": "", "new_text": "[core]\n"})
        self.assertIn("Tool error", said)
        self.assertFalse((self.ws / "config").exists())
        note = c._save_code_blocks("Create the app in a single Python file.",
                                   f"File: {self.ws / '.git' / 'hooks.py'}\n```python\nprint(1)\n```\n")
        self.assertFalse((self.ws / "hooks.py").exists(), note)
        # A file nobody moved here is still refused by its outside path.
        self.assertIn("Tool error", c._execute_project_tool("read_project_file", {"path": "/etc/hostname"}))

    def test_a_moved_file_beside_an_older_one_is_still_said(self):
        (self.ws / "task_manager.py").write_text("old = True\n")
        ask = "Create a desktop task manager app in a single Python file."
        note = self.c._save_code_blocks(ask, "File: /opt/elsewhere/task_manager.py\n```python\nprint('new')\n```\n")
        self.assertEqual(note, "task_manager_2.py was meant for outside the project, so I saved it in the project "
                               "instead.")
        self.assertEqual((self.ws / "task_manager.py").read_text(), "old = True\n")
        self.assertEqual((self.ws / "task_manager_2.py").read_text(), "print('new')\n")

    def test_a_long_message_keeps_its_end(self):
        c = self.c
        c.memory_store = mock.Mock(add_message=mock.Mock(return_value=7))
        c.session_id, c.active_profile_name, c.chat_history, c.chat_history_ids = "s", "coding", [], []
        c._project_mode = lambda: True
        c._history_guard = lambda: __import__("contextlib").nullcontext()
        long = "START " + "middle " * 5000 + " CONCLUSION: all tests pass."
        with mock.patch.object(Chat, "_record_message", Chat._record_message):
            try:
                c._record_message("assistant", long)
            except Exception:
                pass  # what comes after the append needs more of BMO; the message is what's checked
        kept = c.chat_history[0]["content"]
        self.assertTrue(kept.startswith("START"))
        self.assertTrue(kept.endswith("CONCLUSION: all tests pass."))
        self.assertIn("characters from the middle were left out here", kept)
        self.assertLessEqual(len(kept), config.PROJECT_MESSAGE_CHAR_LIMIT + 80)

    def test_a_chat_that_outgrows_its_room_is_tidied_before_the_next_turn(self):
        c = self.c
        c.active_profile_name = "coding"
        c.chat_history = [{"role": "user", "content": "x" * 1000}, {"role": "assistant", "content": "y" * 1000}]
        c._handoff_view = lambda: None
        c._history_budgets = {"coding": 5000}
        self.assertFalse(c._chat_outgrows_its_room())
        c.chat_history.append({"role": "user", "content": "z" * 3000})
        self.assertTrue(c._chat_outgrows_its_room())
        c._project_mode = lambda: True
        c._last_prompt_tokens = (0, 0)
        self.assertTrue(c._compaction_required())  # no heads-up turn first
        c._compact_required_after = __import__("time").monotonic() + 600
        self.assertFalse(c._compaction_required())  # a tidy-up that couldn't help waits, as before

    def test_cut_off_inside_a_code_block_is_said(self):
        self.assertEqual(Chat.CODE_CUT_OFF,
                         "My answer hit its length limit, so the last file wasn't finished, and it isn't saved.")
        source = chat_source()
        self.assertIn('== "length"\n                                    and authored_response.count("```") % 2', source)


class DeletesStayUndoable(unittest.TestCase):
    def test_an_ignored_file_is_never_deleted_without_a_way_back(self):
        root = Path(tempfile.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        slug = pm.create_project("Ignore Test")["slug"]
        pm.open_project(slug)
        ws = pm._workspace(slug)
        (ws / ".gitignore").write_text("*.log\n")
        (ws / "run.log").write_text("precious\n")
        (ws / "app.py").write_text("x = 1\n")
        with self.assertRaises(RuntimeError):
            pm.delete_workspace_file("run.log")
        self.assertEqual((ws / "run.log").read_text(), "precious\n")
        self.assertTrue(pm.delete_workspace_file("app.py").startswith("deleted app.py"))
        self.assertTrue(pm.undo_last_bemo_change()["ok"])
        self.assertEqual((ws / "app.py").read_text(), "x = 1\n")


class OneRuleForOutsidePaths(unittest.TestCase):
    """2026-12-13: a file goes outside the project only where the owner asked; anywhere else it lands in the project,
    keeping its folders when the project has them."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.slug = self.pm.create_project("Garden Tool")["slug"]
        self.pm.open_project(self.slug)
        self.ws = self.pm._workspace(self.slug)
        (self.ws / "src").mkdir()
        self.c = Chat.__new__(Chat)
        self.c.project_manager = self.pm
        self.c._moved_into_project = []
        self.c._confirm_by_voice = lambda *a, **k: False
        self.c._details_hint = lambda: ""
        self.c._agent_request = "Write the watering app."

    def test_where_a_slip_lands(self):
        c = self.c
        self.assertEqual(c._place_in_project(Path("/elsewhere/src/app.py")), "src/app.py")  # the project has src/
        self.assertEqual(c._place_in_project(Path("/old/garden-tool/notes/a.txt")), "notes/a.txt")
        self.assertEqual(c._place_in_project(Path("/opt/thing/lib/x.py")), "x.py")  # no lib/ here: just its name
        self.assertEqual(c._project_write_path("/home/someone/src/app.py"), "src/app.py")
        self.assertEqual(c._project_write_path(str(Path.home() / "tool.py")), "tool.py")

    def test_a_place_the_owner_named_is_left_to_a_computer_action(self):
        c = self.c
        c._agent_request = "Write the app and save a copy to my Desktop."
        desk = Path.home() / "Desktop" / "app.py"
        self.assertTrue(c._owner_named_place(desk))
        self.assertIsNone(c._project_write_path(str(desk)))  # the computer's, with its own checks and OK
        self.assertEqual(c._into_project(str(desk)), (str(desk), ""))
        self.assertFalse(c._owner_named_place(Path("/opt/src/app.py")))  # "src" alone names nothing
        c._agent_request = "Put it in /opt/tools/run.py please."
        self.assertTrue(c._owner_named_place(Path("/opt/tools/run.py")))
        c._agent_request = "Make a garden planner and save the result."
        self.assertFalse(c._owner_named_place(Path.home() / "Garden" / "planner.py"))
        c._agent_request = "Save the file to /opt/tools/other.py."
        self.assertFalse(c._owner_named_place(Path("/opt/tools/run.py")))

    def test_a_code_block_for_a_named_place_goes_there_or_into_the_project(self):
        c = self.c
        c._agent_request = "Create the app in a single Python file and save it to my Desktop."
        desk = Path.home() / "Desktop" / "bmo_never_written.py"
        block = f"File: {desk}\n```python\nprint('x')\n```\n"
        wrote = []
        c._write_outside = lambda path, content: wrote.append(path) or True
        self.assertEqual(c._save_code_blocks(c._agent_request, block),
                         "I saved bmo_never_written.py in ~/Desktop, where you asked.")
        self.assertEqual(wrote, [desk])
        c._write_outside = lambda path, content: False  # refused or failed: it lands in the project, said
        self.assertEqual(c._save_code_blocks(c._agent_request, block),
                         "bmo_never_written.py was meant for outside the project, so I saved it in the project instead.")
        self.assertTrue((self.ws / "bmo_never_written.py").exists())

    def test_a_moved_file_keeps_its_folder_and_reads_back(self):
        c = self.c
        away = "/somewhere/else/src/tool.py"
        said = c._execute_project_tool("replace_project_text", {"path": away, "old_text": "", "new_text": "t = 1\n"})
        self.assertIn("it's in the project as src/tool.py", said)
        self.assertEqual((self.ws / "src" / "tool.py").read_text(), "t = 1\n")
        self.assertIn("t = 1", c._execute_project_tool("read_project_file", {"path": away}))


class SharedNamesAndBrains(unittest.TestCase):
    def test_a_name_every_qwen_brain_shares_picks_none(self):
        c = Chat.__new__(Chat)
        for heard in ("qwen", "qwen 3", "Qwen three", "queen 3"):
            self.assertIsNone(c._match_profile_name(heard), heard)
        if "heavy-coding" in config.MODEL_PROFILES:
            self.assertEqual(c._match_profile_name("qwen 3.6"), "heavy-coding")
        self.assertEqual(c._match_profile_name("qwen coder"), "coding")


class AppCheck(unittest.TestCase):
    """python-gui-smoke (2026-12-13): starts the project's Tkinter apps on a hidden screen and presses each button."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        self.pm.open_project(self.pm.create_project("Smoke")["slug"])

    def test_says_what_to_install_when_it_cant_run(self):
        with mock.patch("systems.projects.shutil.which", return_value=None):
            said = self.pm.run_project_check("python-gui-smoke")
        self.assertEqual(said, "Not run: the hidden screen needs xvfb and Python's Tkinter. "
                               "Install them with: sudo apt install xvfb python3-tk")

    def test_offered_to_the_brains(self):
        self.assertIn("python-gui-smoke", (Path(__file__).resolve().parents[1] / "policies" / "heavy_coding.md")
                      .read_text())
        schema = next(tool["function"] for tool in Chat._project_tool_schemas()
                      if tool["function"]["name"] == "run_project_check")
        kinds = schema["parameters"]["properties"]["kind"]["enum"]
        self.assertTrue({"python-compile", "python-gui-smoke", "python-package", "pytest"} <= set(kinds))


class VoiceTestFixes(unittest.TestCase):
    """From the voice test of 2026-12-13."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.pm.open_project(self.pm.create_project("Counter")["slug"])
        self.ws = self.pm._workspace(self.pm.active_slug)
        self.c = Chat.__new__(Chat)
        self.c.project_manager = self.pm
        self.c._moved_into_project = []
        self.c._confirm_by_voice = lambda *a, **k: False
        self.c._details_hint = lambda: ""
        self.c._agent_request = "write a tkinter counter app with a plus and minus button"

    def test_a_file_label_inside_the_block_names_it_and_isnt_code(self):
        from systems.code_blocks import extract_files
        answer = "Here it is:\n```python\nFile: counter_app.py\nimport tkinter as tk\n```\n"
        files = extract_files(answer, self.c._agent_request)
        self.assertEqual([(f.path, f.content) for f in files], [("counter_app.py", "import tkinter as tk\n")])

    def test_a_file_a_tool_wrote_this_turn_isnt_saved_again(self):
        self.pm.take_written()  # a turn begins
        self.pm.write_workspace_file("counter_app.py", "print('tool version')\n")
        answer = "```python\nFile: counter_app.py\nprint('shown again')\n```\n"
        self.assertEqual(self.c._save_code_blocks(self.c._agent_request, answer),
                         "I saved counter_app.py in the project.")
        self.assertEqual((self.ws / "counter_app.py").read_text(), "print('tool version')\n")
        self.assertEqual(sorted(p.name for p in self.ws.glob("*.py")), ["counter_app.py"])  # no second copy

    def test_names_heard_in_the_voice_test(self):
        from systems.sound_alikes import put_right
        for heard in ("quen 3", "Quen 3.", "kwen three"):
            self.assertIsNone(self.c._match_profile_name(heard), heard)
        if "heavy-coding" in config.MODEL_PROFILES:
            self.assertEqual(self.c._match_profile_name("switched to heavy coating".split(" to ")[1]), "heavy-coding")
        self.assertEqual(put_right("switch to heavy coating"), "switch to heavy coding")
        self.assertEqual(put_right("switched to coating"), "switched to coding")
        self.assertEqual(put_right("the powder coating on the bracket"), "the powder coating on the bracket")


class BmoTriesNewApps(unittest.TestCase):
    """2026-12-13: after a coding turn saves a Tkinter app it didn't try, BMO tries it himself, with the owner's OK."""

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        self.pm.open_project(self.pm.create_project("Counter")["slug"])
        self.c = Chat.__new__(Chat)
        self.c.project_manager = self.pm
        self.c._project_mode = lambda: True
        self.c.said = []
        self.c.speak = lambda text, **k: self.c.said.append(text)
        self.c._gui_checked = {}
        self.pm.take_written()
        self.pm.write_workspace_file("counter_app.py", "import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n")

    def test_asks_tries_and_says_what_happened(self):
        c = self.c
        c._project_check_approved = mock.Mock(return_value=True)
        with mock.patch.object(self.pm, "run_project_check", return_value="exit=0\ncounter_app.py:\nStarted.") as run:
            kept = c._try_new_app()
        run.assert_called_once()
        self.assertEqual(list(run.call_args.kwargs["apps"]), ["counter_app.py"])
        self.assertEqual(run.call_args.args[0], "python-gui-smoke")
        self.assertEqual(c.said, ["I tried the app on a hidden screen: it started, and every button worked."])  # no path aloud
        self.assertIn("[The app check, python-gui-smoke]", kept)
        self.assertEqual(c._try_new_app(), "")  # once a turn

    def test_a_crash_is_said_and_kept_for_fix_it(self):
        c = self.c
        c._project_check_approved = mock.Mock(return_value=True)
        with mock.patch.object(self.pm, "run_project_check", return_value="exit=1\nPressing 'Add' crashed:\nTypeError"):
            kept = c._try_new_app()
        self.assertEqual(c.said, ["I tried the app on a hidden screen, and it crashed."])
        self.assertIn("TypeError", kept)

    def test_not_without_an_ok_an_app_or_when_the_brain_already_tried_it(self):
        c = self.c
        c._project_check_approved = mock.Mock(return_value=False)
        with mock.patch.object(self.pm, "run_project_check") as run:
            self.assertEqual(c._try_new_app(), "")
            c._project_check_approved = mock.Mock(return_value=True)
            c._gui_checked = c._new_apps()  # the brain ran it this turn, after the app was written
            self.assertEqual(c._try_new_app(), "")
            c._gui_checked = {}
            self.pm.take_written()
            self.pm.write_workspace_file("notes.py", "print('no window')\n")
            self.assertEqual(c._try_new_app(), "")
        run.assert_not_called()


    def test_an_app_written_after_the_brains_own_check_is_tried(self):
        # Voice test 2026-12-13: Heavy ran the check, then wrote simple_task_list.py, and it was never tried.
        c = self.c
        c._project_check_approved = mock.Mock(return_value=True)
        self.pm.take_written()
        c._gui_checked = c._new_apps()  # the check ran with nothing new written yet
        self.pm.write_workspace_file("simple_task_list.py", "import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n")
        with mock.patch.object(self.pm, "run_project_check", return_value="exit=0\nsimple_task_list.py:\nStarted."):
            c._try_new_app()
        self.assertEqual(c.said, ["I tried the app on a hidden screen: it started, and every button worked."])
        c.said.clear()
        self.pm.write_workspace_file("simple_task_list.py", "import tkinter as tk\nroot = tk.Tk()\nroot.title('x')\nroot.mainloop()\n")
        with mock.patch.object(self.pm, "run_project_check", return_value="exit=0\nsimple_task_list.py:\nStarted."):
            c._try_new_app()  # changed again after that: tried again
        self.assertEqual(len(c.said), 1)

    def test_the_check_tries_the_newest_apps(self):
        import os
        for n, name in enumerate(("a_old.py", "b_old.py", "c_old.py", "z_new.py")):
            path = self.pm._workspace(self.pm.active_slug) / name
            path.write_text("import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n")
            os.utime(path, ns=(10**18 + n * 10**9, 10**18 + n * 10**9))
        os.utime(self.pm._workspace(self.pm.active_slug) / "counter_app.py", ns=(10**17, 10**17))
        ran = []
        fake = mock.Mock(side_effect=lambda cmd, *args, **kw: (ran.append(Path(cmd[-1]).name), ("Started.", 0))[1])
        with mock.patch("systems.projects.shutil.which", return_value="/usr/bin/xvfb-run"), \
                mock.patch("systems.projects.subprocess.run", return_value=mock.Mock(returncode=0)), \
                mock.patch.object(self.pm, "_run_gui_smoke_program", fake):
            self.pm.run_project_check("python-gui-smoke", 30)
        self.assertEqual(ran, ["z_new.py", "c_old.py", "b_old.py"])


every_test_in(globals(), full_edition("the Coding brain's project room"))


if __name__ == "__main__":
    unittest.main()
