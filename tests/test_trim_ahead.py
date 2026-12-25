"""A trim makes the brain read the whole chat again (logs since Oct 15: the turn after one waited a median 9.1 s for the
first word, the others 0.9 s). So outside project mode BMO trims after an answer, when the next exchange would
overflow, further down (HISTORY_TRIM_TO), and reads the new prompt while the owner is quiet (2026-12-09)."""
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config
from systems.context_policy import compact_history
import test_compaction
from windows_skips import linux_only  # noqa: E402


class TrimFunction(unittest.TestCase):
    def test_trims_further_once_it_trims(self):
        msgs = [{"role": "user", "content": str(i)} for i in range(33)]
        self.assertEqual(compact_history(msgs, max_messages=32, char_budget=999999, batch=8, to_messages=19), 16)
        self.assertEqual([m["content"] for m in msgs][-1], "32")
        self.assertEqual(len(msgs), 17)

    def test_nothing_until_it_is_over(self):
        msgs = [{"role": "user", "content": "x" * 100} for _ in range(30)]
        self.assertEqual(compact_history(msgs, max_messages=32, char_budget=4800, batch=8, to_messages=19,
                                         to_chars=2880), 0)
        self.assertEqual(len(msgs), 30)

    def test_by_size_too(self):
        msgs = [{"role": "user", "content": "x" * 400} for _ in range(13)]  # 5,200 characters
        compact_history(msgs, max_messages=32, char_budget=4800, batch=2, to_chars=2880)
        self.assertLessEqual(sum(len(m["content"]) for m in msgs), 2880)


class InTheChat(unittest.TestCase):
    """The face's chat on Ollama. On ik_llama.cpp it isn't trimmed ahead: when it's full BMO asks first (OnIk)."""

    def setUp(self):
        for name, value in (("ENGINE_READY", False), ("MAX_RECENT_MESSAGES", 32), ("HISTORY_CONTEXT_CHAR_BUDGET", 4800)):
            patch = mock.patch.object(config, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.c = test_compaction.chat()
        self.c.project_manager.create_project("Garage Shelf")

    def exchange(self, n):
        self.c._record_message("user", f"question {n}")
        self.c._record_message("assistant", f"answer {n}")

    def test_after_an_answer_and_read_while_quiet(self):
        c = self.c
        c.library_view.close()  # the face's chat
        for n in range(15):
            self.exchange(n)
        self.assertEqual((len(c.chat_history), c.warmed), (30, []))
        self.exchange(15)  # the next one would overflow: trimmed now, after the answer
        self.assertLessEqual(len(c.chat_history), int(config.MAX_RECENT_MESSAGES * config.HISTORY_TRIM_TO))
        self.assertEqual(c.chat_history[-1]["content"], "answer 15")
        self.assertEqual(len(c.chat_history), len(c.chat_history_ids))
        self.assertEqual(c.warmed, [True])  # the new prompt is read in the background
        for n in range(16, 20):
            self.exchange(n)
        self.assertEqual(c.warmed, [True])  # and not again for a while

    def test_not_in_project_mode(self):
        c = self.c
        c._open_project_list("project mode")
        for n in range(15):
            self.exchange(n)
        self.assertEqual(c.warmed, [])  # auto-compact keeps that chat
        self.assertEqual(len(c.chat_history), 30)


class OnIk(unittest.TestCase):
    @linux_only('ik_llama.cpp, which has no Windows build')
    def test_chat_mode_isnt_trimmed_ahead(self):
        with mock.patch.object(config, "ENGINE_READY", True):
            c = test_compaction.chat()
            for n in range(40):
                c._record_message("user", f"question {n}")
                c._record_message("assistant", f"answer {n}")
            self.assertEqual((len(c.chat_history), c.warmed), (80, []))  # kept whole until BMO asks (test_chat_mode)


if __name__ == "__main__":
    unittest.main()
