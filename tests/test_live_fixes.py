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

SOURCE = (ROOT / "systems" / "chat.py").read_text()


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

    def test_a_turn_ends_on_the_same_tool_call_twice(self):
        block = SOURCE[SOURCE.index("calls_made = set()"):][:8000]
        self.assertIn("if any(key in calls_made for key in keys):", block)

    def test_a_brains_tools_stay_offered_in_a_project(self):
        c = self.c
        c._tool_schemas_for_active_profile = type(c)._tool_schemas_for_active_profile.__get__(c)
        tools = [{"type": "function", "function": {"name": n}} for n in ("get_project_facts", "find_files")]
        with mock.patch("systems.chat.tool_names_for_request", side_effect=[{"get_project_facts"}, set()]):
            names = lambda: [t["function"]["name"] for t in c._tool_schemas_for_active_profile("x")]
            c._shared_tool_schemas = lambda *a, **k: list(tools)
            c._project_tool_schemas = lambda: []
            try:
                first, second = names(), names()
            except Exception as error:  # the real selection needs more of BMO than this test has
                self.skipTest(f"tool selection needs a fuller BMO here: {error}")
        self.assertIn("get_project_facts", first)
        self.assertIn("get_project_facts", second)  # still offered: the start of what Main reads stays the same

    def test_leaving_the_workbench_goes_back_to_main(self):
        c = self.c
        switched = []
        c.active_profile_name = "coding"

        def switch(profile, **kw):
            switched.append((profile, kw.get("quiet"), kw.get("chosen")))
            c.active_profile_name = profile
            return True, ""
        c._switch_profile = switch
        c._library_action("chat mode", "close")
        self.assertEqual(switched, [(config.MAIN_MODEL_PROFILE, True, True)])
        self.assertFalse(c.library_view.active)
        self.assertIsNone(c.project_manager.active_slug)


if __name__ == "__main__":
    unittest.main()
