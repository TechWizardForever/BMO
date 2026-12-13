"""Fixes from the owner's live test of 2026-12-10: a phone in the room taken as a request in the workbench; Coding saving
the same script 11 times under new names; Main reading the whole chat again whenever its tools came and went; and the
brain picked in a project staying on, slowly, on the face."""
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.chdir(ROOT)

import config
from test_compaction import chat

class InTheWorkbench(unittest.TestCase):
    def setUp(self):
        self.c = chat()
        self.c.project_manager.create_project("Heat Pump")
        self.c.project_manager.create_project("Bike Rack")
        self.c.project_manager.open_project("heat-pump")
        self.c._open_project_list("project mode")

    def test_engineering_can_read_relative_project_paths(self):
        import json
        from systems.engineering import EngineeringToolkit

        c = self.c
        c.active_profile_name = "engineering"
        c.engineering_toolkit = EngineeringToolkit(c.project_manager.active_workspace / "output")
        c.project_manager.write_workspace_file("readings.tsv", "time\tvalue\n10\t24")
        self.assertIn("inspect_engineering_file", {
            tool["function"]["name"] for tool in c._tool_schemas_for_active_profile("Read readings.tsv")})
        result = json.loads(c._execute_tool("inspect_engineering_file", {"path": "readings.tsv"}))
        self.assertEqual(result["rows"][-1], ["10", "24"])
        self.assertIn("Tool error", c._execute_tool("inspect_engineering_file", {"path": "../readings.tsv"}))

    def test_speech_always_needs_hey_bmo(self):
        c = self.c
        self.assertFalse(c._bare_library_command("switch to bike rack"))
        self.assertFalse(c._bare_library_command("go back"))
        c.voice_gate = mock.Mock(followup_armed_until=0.0)
        c._game_or_video_open = lambda: False
        c._answer_followup_open = False
        c._open_answer_followup()
        self.assertFalse(c._answer_followup_open)  # no follow-up without "Hey BMO" after an answer
        c.voice_gate.wake.assert_not_called()

    def test_the_same_file_again_writes_nothing(self):
        c = self.c
        first = c._write_into_project("heat_pump_sizing.py", "print('sized')\n")
        self.assertNotIn("already saved", first)
        again = c._write_into_project("heat_pump_sizing.py", "print('sized')\n")
        self.assertIn("already saved in the project with exactly this content", again)
        workspace = c.project_manager._safe_workspace_path(".", must_exist=False)
        self.assertEqual(sorted(p.name for p in workspace.glob("heat_pump_sizing*")), ["heat_pump_sizing.py"])
        changed = c._write_into_project("heat_pump_sizing.py", "print('resized')\n")
        self.assertIn("heat_pump_sizing_2.py", changed)  # different content is still kept beside it

    def test_saving_code_does_not_replace_a_user_temp_file(self):
        c = self.c
        c._write_into_project("weather.ino.tmp", "Owner's temporary file")
        c._write_into_project("weather.ino", "// Arduino sketch")
        workspace = c.project_manager.active_workspace
        self.assertEqual((workspace / "weather.ino.tmp").read_text(), "Owner's temporary file")
        self.assertEqual((workspace / "weather.ino").read_text(), "// Arduino sketch")

    def test_new_platformio_revision_keeps_its_source_and_manifest_together(self):
        c = self.c
        c._write_into_project("platformio.ini", "[env:existing]\n")
        c._write_into_project("src/main.cpp", "// existing")
        answer = ("File: platformio.ini\n```ini\n[env:new]\n```\n"
                  "File: src/main.cpp\n```cpp\n// new program\n```")
        request = "Write a PlatformIO program for an ESP32"
        self.assertIn("firmware_2/platformio.ini", c._save_code_blocks(request, answer))
        self.assertIn("firmware_2/src/main.cpp", c._save_code_blocks(request, answer))
        workspace = c.project_manager.active_workspace
        self.assertEqual((workspace / "platformio.ini").read_text(), "[env:existing]\n")
        self.assertEqual((workspace / "firmware_2/platformio.ini").read_text(), "[env:new]\n")
        self.assertEqual((workspace / "firmware_2/src/main.cpp").read_text(), "// new program\n")
        self.assertFalse((workspace / "firmware_3").exists())

    def test_platformio_bundles_reuse_a_revision_past_a_gap(self):
        c = self.c
        c._write_into_project("src/main.cpp", "// unrelated source")
        c._write_into_project("firmware_3/platformio.ini", "[env:new]\n")
        c._write_into_project("firmware_3/src/main.cpp", "// new firmware\n")
        answer = ("File: platformio.ini\n```ini\n[env:new]\n```\n"
                  "File: src/main.cpp\n```cpp\n// new firmware\n```")
        request = "Write a PlatformIO program for an ESP32"
        self.assertIn("firmware_3/platformio.ini", c._save_code_blocks(request, answer))
        workspace = c.project_manager.active_workspace
        self.assertFalse((workspace / "firmware_2").exists())
        self.assertFalse((workspace / "platformio.ini").exists())
        self.assertIn("firmware_2/platformio.ini", c._save_code_blocks(request, answer.replace("[env:new]", "[env:next]")))
        self.assertFalse((workspace / "src/main_2.cpp").exists())

    def test_numbered_file_is_reused_after_the_original_is_deleted(self):
        c = self.c
        c._write_into_project("weather_2.ino", "// same firmware")
        self.assertIn("weather_2.ino is already saved", c._write_into_project("weather.ino", "// same firmware"))
        self.assertFalse((c.project_manager.active_workspace / "weather.ino").exists())

    def test_an_identical_edit_does_not_ask_to_overwrite(self):
        c = self.c
        c._write_into_project("weather.ino", "// same firmware\n")
        c._confirm_by_voice = mock.Mock()
        answer = "File: weather.ino\n```arduino\n// same firmware\n```"
        c._save_code_blocks("fix the existing program", answer)
        c._confirm_by_voice.assert_not_called()

    def test_a_retry_finds_the_previous_revision(self):
        c = self.c
        for content in ("first", "second", "third"):
            c._write_into_project("a.b/file", content)
        workspace = c.project_manager._safe_workspace_path("a.b")
        (workspace / "file_2").unlink()
        reply = c._write_into_project("a.b/file", "third")
        self.assertIn("a.b/file_3 is already saved", reply)
        self.assertEqual(sorted(p.name for p in workspace.iterdir()), ["file", "file_3"])

    def test_duplicate_calls_within_and_between_rounds(self):
        c = self.c
        def call(query):
            return {"function": {"name": "search_project_assets", "arguments": {"query": query}}}

        a, b = call("a"), call("b")
        rounds = iter([[a, a], [a, b], [b], []])
        history = []
        def stream(messages, tools, **kwargs):
            calls = next(rounds)
            history[:] = messages
            return {"role": "assistant", "content": "", "tool_calls": calls}, "" if calls else "done", calls

        c._stream_chat_round = stream
        c._ollama_messages = lambda *a, **kw: [{"role": "user", "content": "summary"}]
        c._turn_cancelled = lambda: False
        c._fit_tool_rounds = mock.Mock()
        c._gui_preobserve = mock.Mock(return_value=[])
        c._ensure_selected_images_on_messages = mock.Mock()
        c._note_tool_for_work_log = mock.Mock()
        c._tracer = mock.Mock()
        c._execute_tool = mock.Mock(return_value="found")
        self.assertEqual(c._run_model_agent("summary"), "done")
        self.assertEqual(c._execute_tool.call_args_list, [
            mock.call("search_project_assets", {"query": "a"}), mock.call("search_project_assets", {"query": "b"})])
        self.assertEqual([m["tool_calls"] for m in history if m.get("tool_calls")], [[a], [b]])

    def test_a_truncated_round_cannot_execute_a_tool_call(self):
        c = self.c
        c._ollama_messages = lambda q, **kw: [{"role": "user", "content": q}]
        c._gui_preobserve = mock.Mock(return_value=[])
        c._fit_tool_rounds = mock.Mock()
        c._execute_tool = mock.Mock()

        def stream(*args, **kwargs):
            c._last_done_reason = "length"
            call = {"function": {"name": "computer_control", "arguments": {}}}
            reply = "Text received before the incomplete call."
            return {"role": "assistant", "content": reply, "tool_calls": [call]}, reply, [call]

        c._stream_chat_round = stream
        self.assertEqual(c._run_model_agent("summarize"), "Text received before the incomplete call.")
        c._execute_tool.assert_not_called()

    def test_coding_does_not_recommend_itself(self):
        from systems.context_policy import authorize_route

        c = self.c
        c.active_profile_name = "coding"
        self.assertNotIn("The Coding brain would do this better.", c._project_mode_brief("manual"))
        self.assertFalse(authorize_route("Write a Python program", "HEAVY_CODING",
                                         current_profile="coding", project_auto=True)[0])
        for ending in ("The Coding brain would do this better.", "The Coding brain would be best at this."):
            self.assertEqual(c._strip_coding_self_recommendation(f"Here's the program.\n\n{ending}"),
                             "Here's the program.")
        legitimate = "The Engineering brain would do this better."
        self.assertEqual(c._strip_coding_self_recommendation(legitimate), legitimate)
        code = '```text\nThe Coding brain would do this better.\n```'
        self.assertEqual(c._strip_coding_self_recommendation(code), code)

    def test_firmware_authoring_excludes_desktop_tools_even_after_use(self):
        from systems.context_policy import requires_verified_computer_action

        c = self.c
        c.active_profile_name = "coding"
        question = "Can you code a weather monitoring program for an ESP32"
        self.assertFalse(requires_verified_computer_action("Write a program to run on an ESP32"))
        self.assertTrue(requires_verified_computer_action("Can you run the program on an ESP32"))

        def names(request):
            return {schema["function"]["name"] for schema in c._tool_schemas_for_active_profile(request)}

        self.assertIn("computer_control", names("Compile the ESP32 program"))
        self.assertNotIn("list_project_files", names(question))
        self.assertNotIn("search_project_assets", names(question))
        self.assertNotIn("computer_control", names(question))
        c.project_manager.write_workspace_file("weather.ino", "// Existing sketch")
        self.assertIn("list_project_files", names(question))
        self.assertIn("search_project_assets", names(question))
        self.assertIn("computer_control", names(question + " and test it"))
        self.assertIn("computer_control", names("Can you run the program on an ESP32"))

    def test_unoffered_host_probe_for_firmware_never_runs(self):
        c = self.c
        c.active_profile_name = "coding"
        c._selected_image_paths = []
        c._ollama_messages = lambda q, **kw: [{"role": "user", "content": q}]
        c._gui_preobserve = mock.Mock(return_value=[])
        c._ensure_selected_images_on_messages = mock.Mock()
        c._note_tool_for_work_log = mock.Mock()
        c._fit_tool_rounds = mock.Mock()
        c._tracer = mock.Mock()
        c._execute_tool = mock.Mock()
        call = {"function": {"name": "computer_control", "arguments": {"action": "run"}}}
        c._stream_chat_round = mock.Mock(side_effect=[
            ({"role": "assistant", "content": "", "tool_calls": [call]}, "", [call]),
            ({"role": "assistant", "content": "Firmware ready."}, "Firmware ready.", []),
        ])
        result = c._run_model_agent("Code a weather program for my ESP32")
        self.assertEqual(result, "Firmware ready.")
        c._execute_tool.assert_not_called()

    def test_code_blocks_reuse_the_revision_created_by_a_tool(self):
        c = self.c
        c._write_into_project("sizing.py", "original")
        c._write_into_project("sizing.py", "print('done')\n")
        with mock.patch.object(c.project_manager, "snapshot") as snapshot:
            message = c._save_code_blocks("write a Python sizing script",
                                          "File: sizing.py\n```python\nprint('done')\n```")
        self.assertIn("sizing_2.py", message)
        workspace = c.project_manager._safe_workspace_path(".")
        self.assertEqual(sorted(p.name for p in workspace.glob("sizing*.py")), ["sizing.py", "sizing_2.py"])
        snapshot.assert_not_called()

    def test_controller_back_queues_a_close_on_the_chat_thread(self):
        c = self.c
        c._compact_before_closing = mock.Mock()
        self.assertTrue(c.library_pad("back"))
        self.assertTrue(c.library_pad("back"))
        c._compact_before_closing.assert_not_called()
        self.assertEqual(list(c._typed_inbox()), ["chat mode"])
        self.assertTrue(c.library_view.active)

    def test_an_alert_cannot_replace_the_workbench(self):
        c = self.c
        c.managed_display_active = lambda: False
        generation = c.library_view.generation
        c._show_alert_cards([{"event": "Watch"}])
        self.assertEqual(c.library_view.kind, "projects")
        self.assertEqual(c.library_view.generation, generation)
        c._library_action("chat mode", "close")
        c._show_alert_cards([{"event": "Watch"}])
        self.assertEqual(c.library_view.kind, "weather")

    def test_opening_another_library_closes_the_project(self):
        c = self.c
        with mock.patch("systems.library.music_items", return_value=[]):
            c._open_library("show my music", "music")
        self.assertEqual(c.library_view.kind, "music")
        self.assertIsNone(c.project_manager.active_slug)

    def test_failed_switch_does_not_replace_the_workbench_with_music(self):
        c = self.c
        c.active_profile_name = "coding"
        c._switch_profile = mock.Mock(return_value=(False, "load failed"))
        with mock.patch("systems.library.music_items", return_value=[]):
            c._open_library("show my music", "music")
        self.assertEqual(c.library_view.kind, "projects")
        self.assertIn("load failed", c.said)

    def test_failed_switch_keeps_workbench_open(self):
        c = self.c
        c.active_profile_name = "coding"
        c._switch_profile = mock.Mock(return_value=(False, "load failed"))
        c._library_action("chat mode", "close")
        self.assertTrue(c.library_view.active)
        self.assertEqual(c.project_manager.active_slug, "heat-pump")
        self.assertIn("load failed", c.said)

    def test_resume_command_keeps_the_old_project_open_until_history_can_follow(self):
        c = self.c
        c.task_ledger = mock.Mock()
        c.task_ledger.active_task.return_value = {
            "id": "t1", "project_slug": "bike-rack", "original_request": "Continue the bracket",
        }

        def respond(request, *, resume_task_id):
            self.assertEqual((request, resume_task_id), ("Continue the bracket", "t1"))
            self.assertEqual(c.project_manager.active_slug, "heat-pump")
            c._restore_task_project("bike-rack")

        c.respond = respond
        self.assertTrue(c._handle_maintenance_command("resume task"))
        self.assertEqual(c.project_manager.active_slug, "bike-rack")
        self.assertEqual(c.library_view.extra["slug"], "bike-rack")

    def test_resuming_a_task_reloads_the_correct_project_conversation(self):
        c = self.c
        c._record_message("user", "Heat Pump reference.")
        c._restore_task_project("bike-rack")
        c._record_message("user", "Bike Rack reference.")
        c._restore_task_project("heat-pump")
        self.assertEqual(c.project_manager.active_slug, "heat-pump")
        self.assertEqual(c.library_view.extra["slug"], "heat-pump")
        self.assertEqual([m["content"] for m in c.chat_history], ["Heat Pump reference."])

    def test_a_brains_tools_stay_offered_in_a_project(self):
        c = self.c
        c._tool_schemas_for_active_profile = type(c)._tool_schemas_for_active_profile.__get__(c)
        tools = [{"type": "function", "function": {"name": n}} for n in ("get_project_facts", "find_files")]
        with mock.patch("systems.chat.tool_names_for_request", side_effect=[{"get_project_facts"}, set()]):
            names = lambda: [t["function"]["name"] for t in c._tool_schemas_for_active_profile("x")]
            c._shared_tool_schemas = lambda *a, **k: list(tools)
            c._project_tool_schemas = lambda: []
            first, second = names(), names()
        self.assertIn("get_project_facts", first)
        self.assertIn("get_project_facts", second)  # still offered: the start of what Main reads stays the same

    def test_leaving_the_workbench_goes_back_to_main(self):
        c = self.c
        switched = []
        c.active_profile_name = "coding"

        def switch(profile, **kw):
            switched.append((profile, kw.get("quiet"), kw.get("chosen"), kw.get("warm")))
            c.active_profile_name = profile
            return True, ""
        c._switch_profile = switch
        c._library_action("chat mode", "close")
        self.assertEqual(switched, [(config.MAIN_MODEL_PROFILE, True, True, False)])
        self.assertFalse(c.library_view.active)
        self.assertIsNone(c.project_manager.active_slug)


if __name__ == "__main__":
    unittest.main()
