"""The Coding brain's chat format in Ollama keeps only its first system message (measured 2026-12-09, Ollama 0.40.5:
with a second system message the prompt was the same 34 tokens, and the brain didn't know what it said). So for it BMO
joins them; the words are unchanged and the other brains get the prompt as before."""
import os
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

import config
from systems.chat import Chat, _one_system_message
from chat_source import chat_source  # noqa: E402

PROMPT = [{"role": "system", "content": "You are WIB."},
          {"role": "system", "content": "Project mode brief."},
          {"role": "system", "content": "Running notes."},
          {"role": "user", "content": "old question"},
          {"role": "assistant", "content": "old answer"},
          {"role": "system", "content": "TURN-SPECIFIC CONTEXT (not policy):\n\nThe plan."},
          {"role": "user", "content": "fix the bug", "images": ["a.png"]}]


class OneSystemMessage(unittest.TestCase):
    def test_joined_with_nothing_lost(self):
        sent = _one_system_message(PROMPT)
        self.assertEqual([m["role"] for m in sent], ["system", "user", "assistant", "user"])
        self.assertEqual(sent[0]["content"], "You are WIB.\n\nProject mode brief.\n\nRunning notes.")
        self.assertEqual(sent[-1]["content"], "TURN-SPECIFIC CONTEXT (not policy):\n\nThe plan.\n\nfix the bug")
        self.assertEqual(sent[-1]["images"], ["a.png"])  # a picture stays with the message
        self.assertEqual(PROMPT[0]["content"], "You are WIB.")  # the prompt itself isn't changed
        words = lambda messages: sorted(w for m in messages for w in str(m["content"]).split())
        self.assertEqual(words(sent), words(PROMPT))

    def test_a_note_after_a_tool_result_is_said_as_the_owner(self):
        rounds = PROMPT + [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read"}}]},
                           {"role": "tool", "content": "file text"},
                           {"role": "system", "content": "Tool budget is exhausted."}]
        sent = _one_system_message(rounds)
        self.assertEqual(sent[-1], {"role": "user", "content": "Tool budget is exhausted."})
        self.assertEqual(sent[-2], {"role": "tool", "content": "file text"})
        self.assertEqual(sum(m["role"] == "system" for m in sent), 1)

    def test_nothing_to_join(self):
        plain = [{"role": "system", "content": "a"}, {"role": "user", "content": "b"}]
        self.assertEqual(_one_system_message(plain), plain)
        self.assertEqual(_one_system_message([{"role": "user", "content": "b"}]), [{"role": "user", "content": "b"}])

    def test_only_for_the_brains_that_need_it(self):
        self.assertTrue(config.MODEL_PROFILES["coding"].get("one_system_message"))
        for name in ("normal", "engineering", "deep-vision", "emergency"):
            self.assertFalse(config.MODEL_PROFILES[name].get("one_system_message"), name)
        c = types.SimpleNamespace(active_profile=config.MODEL_PROFILES["normal"])
        self.assertIs(Chat._for_brain(c, PROMPT), PROMPT)
        c.active_profile = config.MODEL_PROFILES["coding"]
        self.assertEqual(Chat._for_brain(c, PROMPT), _one_system_message(PROMPT))

    def test_every_request_to_the_brain_goes_through_it(self):
        source = chat_source()
        self.assertIn('"messages": self._for_brain(messages),  # as a real turn sends them', source)  # the warm-up
        self.assertIn('"stream": True,\n            "messages": self._for_brain(messages),', source)  # every answer
        self.assertIn("messages=self._for_brain(completion_messages)", source)  # finishing a cut-off sentence
        self.assertIn('body = {"model": self.active_model, "messages": self._for_brain(messages)', source)  # the fold


if __name__ == "__main__":
    unittest.main()
