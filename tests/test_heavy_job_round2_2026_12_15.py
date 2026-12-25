"""The second deep look at Heavy Coding's jobs (2026-12-15): a plan file that was BMO's own PLAN.md; an app check and a
build that couldn't import an app inside a package; a build never started; tests always run whole, and a timed-out run
that left its servers holding their ports; a rewrite saved as client_2.py; import checks that ran outside the project;
trims that re-read 40,000 tokens; turns ended by a progress note; a job that stopped carrying on without a word; a tool
call inside his thinking; old snippets on carry-on turns; and three small things in the night's own changes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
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


class TheDesignFile(unittest.TestCase):
    def test_not_bmos_own_plan(self):
        rules = (ROOT / "policies" / "coding_files_engine.md").read_text()
        self.assertIn("first save DESIGN.md", rules)
        self.assertNotIn("PLAN.md", rules)


class AppsInsideAPackage(unittest.TestCase):
    def test_a_package_app_starts_as_its_module(self):
        root = Path(tempfile.mkdtemp())
        (root / "draw_chat" / "client").mkdir(parents=True)
        (root / "draw_chat" / "__init__.py").write_text("")
        (root / "draw_chat" / "client" / "__init__.py").write_text("")
        (root / "draw_chat" / "client" / "canvas.py").write_text("SIZE = 3\n")
        (root / "draw_chat" / "client" / "ui.py").write_text(
            "from .canvas import SIZE\nfrom draw_chat.client.canvas import SIZE as SAME\n"
            "if __name__ == '__main__':\n    print('started', SIZE + SAME)\n")
        (root / "plain.py").write_text("if __name__ == '__main__':\n    print('plain started')\n")
        script = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                  "import gui_smoke_qt as g; g.start_app(Path(sys.argv[2]))")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        for app, said in (("draw_chat/client/ui.py", "started 6"), ("plain.py", "plain started")):
            out = subprocess.run([sys.executable, "-c", script, str(ROOT / "systems"), str(root / app)],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertIn(said, out.stdout, out.stderr)

    def test_both_checks_use_it_and_the_project_is_importable(self):
        for name in ("gui_smoke.py", "gui_smoke_qt.py"):
            self.assertIn("start_app(program)", (ROOT / "systems" / name).read_text())
        self.assertIn('"PYTHONPATH": os.pathsep.join(v for v in (str(copy)', (ROOT / "systems" / "projects.py").read_text())


class TheBuild(unittest.TestCase):
    def test_project_root_name_and_time(self):
        source = (ROOT / "systems" / "projects.py").read_text()
        self.assertIn('"--paths", str(root), "--paths", str(source.parent)', source)
        self.assertEqual(config.PROJECT_PACKAGE_TIMEOUT_SECONDS, 600)
        schema = next(t["function"] for t in Chat._project_tool_schemas() if t["function"]["name"] == "run_project_check")
        for option in ("name", "pattern"):
            self.assertIn(option, schema["parameters"]["properties"])
        for kind in ("python-import", "python-libraries"):
            self.assertIn(kind, schema["parameters"]["properties"]["kind"]["enum"])

    def test_the_built_program_is_started(self):
        pm = project_manager()
        folder = Path(tempfile.mkdtemp())
        crash, stays, quits = folder / "crash", folder / "stays", folder / "quits"
        crash.write_text("#!/bin/sh\necho 'ModuleNotFoundError: No module named draw_chat'\nexit 1\n")
        stays.write_text("#!/bin/sh\nsleep 30\n")
        quits.write_text("#!/bin/sh\nexit 0\n")
        for f in (crash, stays, quits):
            f.chmod(0o755)
        self.assertIn("No module named draw_chat", pm._launch_check(crash, seconds=3))
        started = time.monotonic()
        self.assertEqual(pm._launch_check(stays, seconds=2), "")
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(pm._launch_check(quits, seconds=3), "")


class Tests(unittest.TestCase):
    def test_one_test_file(self):
        pm = project_manager()
        write(pm, "tests/test_good.py", """
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): self.assertTrue(True)
            """)
        write(pm, "tests/test_bad.py", """
            import unittest
            class T(unittest.TestCase):
                def test_no(self): self.fail("broken")
            """)
        self.assertTrue(pm.run_project_check("python-unittest", 60).startswith("exit=1"))
        self.assertTrue(pm.run_project_check("python-unittest", 60, pattern="test_good.py").startswith("exit=0"))
        self.assertTrue(pm.run_project_check("python-unittest", 60, pattern="tests/test_good.py").startswith("exit=0"))
        # A pattern that isn't a test file name is ignored: the whole suite runs.
        self.assertTrue(pm.run_project_check("python-unittest", 60, pattern="; rm -rf x").startswith("exit=1"))

    def test_a_timeout_stops_what_it_started_and_says_where(self):
        pm = project_manager()
        marker = Path(tempfile.mkdtemp()) / "server.pid"
        write(pm, "tests/test_hangs.py", f"""
            import subprocess, sys, time, unittest
            class T(unittest.TestCase):
                def test_relay(self):
                    server = subprocess.Popen(["sleep", "300"])
                    open({str(marker)!r}, "w").write(str(server.pid))
                    print("relay started, waiting for the client", flush=True)
                    time.sleep(300)
            """)
        said = pm.run_project_check("python-unittest", 5)
        self.assertIn("timed out after 5 seconds", said)
        self.assertIn("everything it started was stopped", said)
        pid = int(marker.read_text())
        time.sleep(0.5)
        state = Path(f"/proc/{pid}/stat")
        self.assertTrue(not state.exists() or state.read_text().split()[2] == "Z")  # gone, not holding a port


class Imports(unittest.TestCase):
    def test_the_projects_own_modules_import_inside_it(self):
        pm = project_manager()
        write(pm, "draw_chat/__init__.py", "")
        write(pm, "draw_chat/protocol.py", "KINDS = ('join',)\n")
        write(pm, "draw_chat/client.py", "from draw_chat.protocol import KINDS\n")
        write(pm, "draw_chat/broken.py", "import not_a_real_library_xyz\n")
        write(pm, "tests/test_x.py", "raise SystemExit('tests are not imported')\n")
        said = pm.run_project_check("python-import", 60)
        self.assertTrue(said.startswith("exit=1"), said)
        self.assertIn("ok      draw_chat.client", said)
        self.assertIn("FAILED  draw_chat.broken: ModuleNotFoundError", said)
        self.assertNotIn("test_x", said)
        pm._safe_workspace_path("draw_chat/broken.py").unlink()
        self.assertTrue(pm.run_project_check("python-import", 60).startswith("exit=0"))

    def test_the_installed_libraries(self):
        said = project_manager().run_project_check("python-libraries", 60)
        self.assertTrue(said.startswith("exit=0"), said)
        self.assertIn("websockets==", said)

    def test_the_outside_check_says_why_it_failed(self):
        c = job_chat()
        write(c.project_manager, "draw_chat/__init__.py", "")
        result = {"ok": False, "argv": ["/x/.venv/bin/python", "-I", "-c", "import draw_chat.client"],
                  "stderr": "ModuleNotFoundError: No module named 'draw_chat'"}
        self.assertIn("python-import", c._outside_import_note("run", result))
        result["stderr"] = "ModuleNotFoundError: No module named 'flask'"
        self.assertEqual(c._outside_import_note("run", result), "")  # a real missing library: nothing to add


class RewritesInPlace(unittest.TestCase):
    def test_replaced_when_the_turn_has_a_snapshot(self):
        c = job_chat()
        c.project_manager.write_workspace_file("client.py", "v1\n")
        c._turn_drafts, c._job_files, c._turn_snapshot_ok = {}, [], True
        said = c._execute_tool("write_project_file", {"path": "client.py", "content": "v2\n"})
        self.assertIn("replaced; its earlier version is in the project's history", said)
        self.assertEqual(c.project_manager._safe_workspace_path("client.py").read_text(), "v2\n")
        self.assertFalse(c.project_manager._safe_workspace_path("client_2.py").exists())

    def test_kept_beside_it_without_one(self):
        c = job_chat()
        c.project_manager.write_workspace_file("client.py", "v1\n")
        c._turn_drafts, c._job_files, c._turn_snapshot_ok = {}, [], False
        c._execute_tool("write_project_file", {"path": "client.py", "content": "v2\n"})
        self.assertTrue(c.project_manager._safe_workspace_path("client_2.py").exists())


class Trims(unittest.TestCase):
    def test_half_and_where_the_job_stands(self):
        self.assertEqual(config.TOOL_ROUNDS_CUT_TO, 0.5)
        c = job_chat()
        c._effective_context = lambda: 10000
        c._reply_reserve_tokens = lambda: 2000
        c._job_standing = lambda **kw: Chat._STANDING + "\n- Files: a.py (3 lines, compiles)"
        messages = [{"role": "system", "content": "You are BMO."}, {"role": "user", "content": "build it"}]
        for i in range(8):
            messages += [{"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "read_project_file", "arguments": {"path": f"{i}.py"}}}]},
                {"role": "tool", "content": "x" * 3000}]
        self.assertGreater(c._fit_tool_rounds(messages, []), 0)
        self.assertTrue(messages[2]["content"].startswith(Chat._STANDING))
        messages += [{"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "content": "y" * 20000}]
        c._fit_tool_rounds(messages, [])
        self.assertEqual(sum(str(m.get("content", "")).startswith(Chat._STANDING) for m in messages), 1)


class TheTurnCarriesOn(unittest.TestCase):
    def test_a_progress_note_on_unchecked_code_is_asked_about_once(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        save = ("write_project_file", {"path": "relay.py", "content": "x = 1\n"})
        seen = play(c, [[save], "Now I'll write the client.", "Done."])
        self.assertEqual(c._run_model_agent("write the relay in the project and run the tests"), "Done.")
        asked = [m for m in seen["messages"] if "If the job isn't finished" in str(m.get("content", ""))]
        self.assertEqual(len(asked), 1)

    def test_checked_code_ends_the_turn(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._project_check_evidence = []
        c._turn_log = {"project": "job", "brains": [], "tools": [], "checks": [], "files": []}
        play(c, [[("write_project_file", {"path": "relay.py", "content": "x = 1\n"})],
                 [("run_project_check", {"kind": "python-compile"})], "All done."])
        self.assertEqual(c._run_model_agent("write the relay in the project"), "All done.")

    def test_a_tool_call_inside_his_thinking_is_used(self):
        c = job_chat()
        c._fit_tool_rounds = mock.Mock()
        c._tool_schemas_for_active_profile = mock.Mock(return_value=[
            {"type": "function", "function": {"name": "read_project_file", "parameters": {}}}])
        rounds = iter([({"role": "assistant", "content": "",
                         "thinking": "I should look.\n<function=read_project_file>\n<parameter=path>\na.py\n"
                                     "</parameter>\n</function>"}, "", []),
                       ({"role": "assistant", "content": "Listed."}, "Listed.", [])])
        c._stream_chat_round = lambda messages, tools, **kw: next(rounds)
        c._execute_tool = mock.Mock(return_value="a.py")
        self.assertEqual(c._run_model_agent("what's in the project"), "Listed.")
        c._execute_tool.assert_called_once_with("read_project_file", {"path": "a.py"})


class PausedJobs(unittest.TestCase):
    def test_said_and_carried_on_by_keep_going(self):
        c = job_chat()
        c.said = []
        c.speak = c.said.append
        c._project_check_evidence = []
        c._keep_going = {"count": config.KEEP_GOING_TURNS, "progress": 1}
        c.project_manager.written = ["a.py"]
        c._queue_job_continuation("A functional check failed.")
        self.assertEqual(c.said, [Chat.JOB_PAUSED])
        self.assertEqual(c._job_waiting, "A functional check failed.")
        c.respond = mock.Mock()
        c._handle_one_request("Okay, keep going please.")
        request = c.respond.call_args.args[0]
        self.assertTrue(request.startswith(Chat.KEEP_GOING_MARK))
        self.assertIn("A functional check failed.", request)
        self.assertEqual(c._keep_going["count"], 0)
        self.assertIsNone(c._job_waiting)

    def test_the_ways_to_say_it(self):
        c = job_chat()
        for said in ("keep going", "Hey BMO, continue.", "carry on", "finish the job", "keep working on it",
                     "okay go ahead and continue", "resume the job"):
            self.assertTrue(c._owner_continues(said), said)
        for said in ("keep going with the weather", "continue the movie", "what's next", "go on a walk"):
            self.assertFalse(c._owner_continues(said), said)

    def test_a_paused_movie_or_music_comes_first(self):
        c = job_chat()
        c._job_waiting = "Checks still need to run."
        c._game_or_video_open = lambda: True
        self.assertTrue(c._media_holds_keep_going())
        c._game_or_video_open = lambda: False
        c._music_playing = lambda: True
        self.assertTrue(c._media_holds_keep_going())
        c._music_playing = lambda: False
        self.assertFalse(c._media_holds_keep_going())

    def test_only_when_a_job_is_waiting(self):
        c = job_chat()
        c._job_waiting = None
        c.respond = mock.Mock()
        c._handle_local_command = mock.Mock(return_value=True)
        c._handle_one_request("keep going")
        c.respond.assert_not_called()


class OtherPCs(unittest.TestCase):
    """MTP only where the engine build knows it and the brain's file has the draft layer (2026-12-15)."""

    def test_left_out_where_it_cant_be_used(self):
        import struct
        from systems import engine
        folder = Path(tempfile.mkdtemp())
        new, old = folder / "new-server", folder / "old-server"
        new.write_text("#!/bin/sh\necho '  --spec-type SPEC   speculative stage'\n")
        old.write_text("#!/bin/sh\necho '  -t N   threads'\n")
        for f in (new, old):
            f.chmod(0o755)
        with_layer, without = folder / "with.gguf", folder / "without.gguf"
        with_layer.write_bytes(b"GGUF" + b"x" * 64 + b"qwen35moe.nextn_predict_layers" + struct.pack("<II", 4, 1))
        without.write_bytes(b"GGUF" + b"x" * 64 + b"general.architecture")
        flags = ["--reasoning-format", "deepseek", "--spec-type", "mtp:n_max=2,p_min=0.0"]
        e = engine.Engine.__new__(engine.Engine)
        self.assertEqual(e._flags_this_pc_can_use(str(new), flags, with_layer), flags)
        self.assertEqual(e._flags_this_pc_can_use(str(old), flags, with_layer), flags[:2])
        self.assertEqual(e._flags_this_pc_can_use(str(new), flags, without), flags[:2])
        self.assertEqual(e._flags_this_pc_can_use(str(new), ["-x", "--spec-type", "ngram-mod"], without),
                         ["-x", "--spec-type", "ngram-mod"])  # only MTP needs the layer
        self.assertIn("self._flags_this_pc_can_use(command[0]", (ROOT / "systems" / "engine.py").read_text())


class SmallThings(unittest.TestCase):
    def test_no_snippets_on_carry_on_turns(self):
        source = chat_source()
        block = source[source.index("and self._project_context_wanted(user_input)"):][:400]
        self.assertIn('startswith(getattr(self, "KEEP_GOING_MARK"', block)

    def test_the_clicker_stays_for_a_click_task(self):
        if not getattr(config, "ENABLE_GUI_TASKS", False):
            self.skipTest("no GUI tasks here")
        c = job_chat()
        c._tool_schemas_for_active_profile = Chat._tool_schemas_for_active_profile.__get__(c)
        c._gui_task = {"escalated": True}
        self.assertIn("gui", {t["function"]["name"] for t in c._tool_schemas_for_active_profile("press send")})

    def test_reading_speed_from_what_was_read(self):
        # The client drops the engine's count (2026-12-16): the engine logs what it read fresh, BMO claims no speed.
        self.assertNotIn("cached_tokens", chat_source())
        self.assertIn("read %d new of %d tokens", (ROOT / "systems" / "engine.py").read_text())

    def test_a_short_computer_control_on_a_project_job(self):
        c = job_chat()
        schema = next(s["function"] for s in Chat._shared_tool_schemas(c) if s["function"]["name"] == "computer_control")
        self.assertTrue(schema["description"].startswith("Use the computer through the Supervisor."))
        self.assertNotIn("mouse_click", schema["description"])
        self.assertIn("append_text", schema["parameters"]["properties"]["action"]["enum"])
        c._project_mode = lambda: False
        schema = next(s["function"] for s in Chat._shared_tool_schemas(c) if s["function"]["name"] == "computer_control")
        self.assertIn("mouse_click", schema["description"])


every_test_in(globals(), full_edition("Heavy Coding's project jobs"))


if __name__ == "__main__":
    unittest.main()
