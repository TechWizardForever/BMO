"""Tidying up when brains switch (the owner, 2026-12-15): with no hand-off, the incoming brain reads the whole chat, so
it's tidied first when it's over that brain's own tidy-up point; in the middle of a job, only when it wouldn't fit the
incoming brain's working space at all, so a quick side task doesn't stop the work."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from systems.chat import Chat
from chat_source import chat_source  # noqa: E402
from windows_skips import full_edition  # noqa: E402


@full_edition('switching brains')
class SwitchTidy(unittest.TestCase):
    def chat(self, tokens, task_open=False, active="heavy-coding"):
        c = Chat.__new__(Chat)
        c.active_profile_name = active if active in config.MODEL_PROFILES else "coding"
        c._project_mode = lambda: True
        c._task_still_open = lambda: task_open
        c._handoff_view = lambda: None
        c._held_tokens = lambda: tokens
        c._estimated_project_tokens = lambda: tokens
        c._brain_menu_name = lambda name: name
        c._record_closed = lambda: None
        c.project_manager = type("PM", (), {"active_slug": "job"})()
        c.tidied = []
        c._compact_locked = lambda notice, **kw: c.tidied.append(notice) or True
        return c

    def test_at_a_natural_break_the_incoming_brains_tidy_point_decides(self):
        main_tidy, main_space = Chat._switch_limits(Chat.__new__(Chat), config.MAIN_MODEL_PROFILE)
        c = self.chat(main_tidy + 500)
        self.assertTrue(c._tidy_for_switch(config.MAIN_MODEL_PROFILE))
        self.assertIn("so normal can read all of it", c.tidied[0])
        self.assertFalse(self.chat(main_tidy - 500)._tidy_for_switch(config.MAIN_MODEL_PROFILE))

    def test_mid_job_only_when_it_would_not_fit(self):
        # Fast Coding: tidy-up point 12,288, working space 32,768. Over the first but fitting the second: left alone.
        tidy, space = Chat._switch_limits(Chat.__new__(Chat), "coding")
        between = (tidy + int(0.95 * space)) // 2
        self.assertFalse(self.chat(between, task_open=True)._tidy_for_switch("coding"))
        self.assertTrue(self.chat(between)._tidy_for_switch("coding"))  # the same chat at a natural break is tidied
        self.assertTrue(self.chat(int(0.95 * space) + 500, task_open=True)._tidy_for_switch("coding"))

    def test_not_outside_a_project_nor_to_itself_nor_from_its_own_tidy_up(self):
        c = self.chat(10 ** 6)
        c._project_mode = lambda: False
        self.assertFalse(c._tidy_for_switch(config.MAIN_MODEL_PROFILE))
        self.assertFalse(self.chat(10 ** 6, active=config.MAIN_MODEL_PROFILE)._tidy_for_switch(config.MAIN_MODEL_PROFILE))
        c = self.chat(10 ** 6)
        c._switch_tidy_running = True  # the tidy-up's own switch to Main
        self.assertFalse(c._tidy_for_switch(config.MAIN_MODEL_PROFILE))

    def test_working_space_is_room_less_answer(self):
        tidy, space = Chat._switch_limits(Chat.__new__(Chat), "coding")
        coding = config.MODEL_PROFILES["coding"]
        room = coding.get("num_ctx") or config.ENGINE_MODELS[coding["model"]]["ctx"]
        self.assertEqual(space, room - coding["reply_reserve"])
        self.assertEqual(tidy, config.compact_tokens_for("coding"))

    def test_wired_in_before_the_switch_and_skipped_with_a_hand_off(self):
        src = chat_source()
        block = src[src.index("handing_off = not chosen and self._handoff_due(profile_name)"):][:900]
        self.assertIn("if not chosen and not handing_off:", block)
        self.assertIn("self._tidy_for_switch(profile_name)", block)
        self.assertLess(block.index("self._tidy_for_switch(profile_name)"), block.index("self._write_handoff(profile_name)"))


if __name__ == "__main__":
    unittest.main()
