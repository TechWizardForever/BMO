"""Deep Vision gets no tools (checklist B3, measured 2026-10-19).

Ollama answered HTTP 400 "internvl3.5-deep:30b does not support tools" whenever a tool was offered,
so every Deep Vision turn with tools failed; without tools it read a test image correctly in 47 s.
"""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from chat_source import chat_source, methods_text  # noqa: E402


class DeepVisionToolsTests(unittest.TestCase):
    def test_profile_says_no_tools(self):
        self.assertIs(config.MODEL_PROFILES["deep-vision"].get("tools_supported"), False)
        others = [name for name, p in config.MODEL_PROFILES.items() if p.get("tools_supported") is False]
        self.assertEqual(others, ["deep-vision"])

    def test_tool_selection_honours_it(self):
        src = chat_source()
        body = methods_text('_tool_schemas_for_active_profile', '_project_write_path', '_write_into_project', '_already_saved', '_write_project_draft', '_project_file_action', '_shorten_written', '_count_save', '_keeps_saved_text', '_removed_note', '_save_target', '_writes_whole_files', '_outside_import_note', '_computer_control_description', '_whole_file_tool', '_note_failed_edit', source=src)
        guard = body.index('if not self.active_profile.get("tools_supported", True):')
        self.assertLess(guard, body.rindex("return selected"))
        self.assertIn("selected = []", body[guard:guard + 200])


if __name__ == "__main__":
    unittest.main()
