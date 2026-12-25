"""How long an answer may be (2026-12-10). On the face BMO speaks, so Main keeps its spoken budgets and a specialist's
chat stays short; the workbench shows every word, so there the brains get their whole answer room. Live that day:
"an in-depth explanation" got 640 tokens, and Vision answered a "super in-depth explanation" in the workbench in 36
words."""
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
from systems.chat import Chat
from test_compaction import chat
from chat_source import chat_source  # noqa: E402
from windows_skips import full_edition  # noqa: E402


class AnswerRoom(unittest.TestCase):
    """How long is the brain's call on ik_llama.cpp; the room only stops a runaway."""

    def test_asking_for_depth_gets_the_detailed_budget(self):
        budget = Chat._main_response_token_budget
        for said in ("can you give me an in-depth explanation on how a car engine works?",
                     "it's a red light therapy mask. Can you give me a super in-depth explanation on how it works",
                     "can you give me a longer explanation on red light therapy?", "give me more details",
                     "elaborate on that", "explain it in depth", "an indepth answer please", "explain it thoroughly"):
            self.assertEqual(budget(said)[1], "detailed", said)
        self.assertNotEqual(budget("how much longer will it take")[1], "detailed")
        self.assertEqual(budget("what time is it")[1], "default")

    @full_edition("project mode's room")
    def test_the_brains_get_their_whole_room(self):
        c = chat()
        room = int(config.MODEL_PROFILES[config.MAIN_MODEL_PROFILE]["num_predict"])
        with mock.patch.object(config, "ENGINE_READY", True):  # ik_llama.cpp: the face too, unless asked brief
            self.assertEqual(c._answer_budget("who invented solar panels?"), (room, "default"))
            self.assertEqual(c._answer_budget("why is the sky blue?"), (room, "careful"))
            self.assertEqual(c._answer_budget("brief answer: why is the sky blue?")[1], "brief")
        with mock.patch.object(config, "ENGINE_READY", False):  # Ollama writes far slower: the old spoken budgets
            self.assertEqual(c._answer_budget("who invented solar panels?"),
                             Chat._main_response_token_budget("who invented solar panels?"))
        c.project_manager.create_project("Shed Solar")
        c._open_project_list("project mode")
        self.assertEqual(c._answer_budget("who invented solar panels?"), (room, "project"))
        self.assertEqual(c._answer_budget("in depth: why did the inverter shut off?"), (room, "project"))
        self.assertEqual(c._answer_budget("brief answer: is 2/0 enough?")[1], "brief")  # asked for brief, still brief
        self.assertGreaterEqual(room, 3072 if config.ENGINE_READY else 1024)

    def test_a_specialists_chat_is_short_only_on_the_face_and_unasked(self):
        source = chat_source()
        block = source[source.index("self._specialist_chat_turn = bool("):][:600]
        self.assertIn("and not self._project_mode()", block)
        self.assertIn('getattr(self, "_runtime_response_class", "") in ("brief", "default")', block)

    def test_only_an_answer_asked_brief_stops_early_on_ik(self):
        source = chat_source()
        block = source[source.index("short_sentence_cap = ("):][:400]
        self.assertIn('response_class == "brief" or (response_class == "default" and not config.ENGINE_READY)', block)


if __name__ == "__main__":
    unittest.main()
