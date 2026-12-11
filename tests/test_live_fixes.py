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
