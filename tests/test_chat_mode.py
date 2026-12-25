"""Chat mode and project mode (2026-12-10, the owner's call). Project mode (the workbench screen) keeps everything, with
running notes and auto-compact. Chat mode (the face) is for one-off questions: nothing said there goes in the long-term
history, and when it's as full as a project chat gets, BMO offers to move it into a project or to compact it where it
is (kept only until he sleeps or shuts down)."""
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
from systems import compaction
from systems.chat import Chat
from test_compaction import chat
from chat_source import chat_source  # noqa: E402
from windows_skips import full_edition  # noqa: E402


class ChatMode(unittest.TestCase):
    def setUp(self):
        for name, value in (("ENGINE_READY", True), ("CHAT_MODE_KEEPS", False)):
            patch = mock.patch.object(config, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.c = chat()
        self.c.voice_gate = None
        self.answers = []
        self.c._hear_answer = lambda source, seconds=20.0: self.answers.pop(0) if self.answers else ""

    def talk(self, exchanges, size=300):
        for n in range(exchanges):
            self.c._record_message("user", f"question {n} " + "q" * size)
            self.c._record_message("assistant", f"answer {n} " + "a" * size)

    def stored(self):
        with self.c.memory_store._lock:
            return self.c.memory_store._conn.execute("SELECT project_slug, content FROM messages").fetchall()

    def full(self):
        self.talk(12)
        self.c._last_prompt_tokens = (config.COMPACT_TOKENS, 16384)  # the brain held as much as the limit

    def test_chat_mode_keeps_nothing_long_term(self):
        self.talk(2)
        self.assertEqual(len(self.c.chat_history), 4)
        self.assertTrue(all(i < 0 for i in self.c.chat_history_ids))  # ids of its own
        self.assertEqual(self.stored(), [])
        self.c.project_manager.create_project("Garage Shelf")
        self.c._open_project_list("project mode")
        self.c._record_message("user", "cut list please")
        self.assertEqual([r[0] for r in self.stored()], ["garage-shelf"])  # project mode keeps everything

    @full_edition('chat mode beside project mode')
    def test_full_chat_mode_asks_first(self):
        self.assertFalse(self.c._chat_mode_full())
        self.full()
        self.assertTrue(self.c._chat_mode_full())
        with mock.patch.object(config, "ENGINE_READY", False):
            self.assertFalse(self.c._chat_mode_full())  # on Ollama chat mode trims as before
        self.c.active_profile_name = "engineering"
        self.assertTrue(self.c._chat_mode_full())  # Engineering too, at its own point; Main tidies up for it (2026-12-10)

    def test_compact_it_here(self):
        self.full()
        self.answers = ["compact it"]
        self.c._offer_move_or_compact(None)
        self.assertEqual(self.c.said[:1], [Chat.CHAT_FULL_QUESTION])
        self.assertEqual(self.c.said[-1], Chat.CHAT_COMPACTED)
        self.assertIn("won't keep it long term", Chat.CHAT_COMPACTED)
        self.assertTrue(self.c._chat_notes.startswith("Goal and where it stands"))
        self.assertEqual(self.c.folds[-1], compaction.CHAT_FOLD_AFTER_CHAT)  # after the chat, as it was read
        self.assertLess(len(self.c.chat_history), 24)
        self.assertEqual(self.stored(), [])  # nothing saved
        self.assertFalse(self.c._chat_mode_full())  # and not asked again right away
        self.assertEqual(self.c._running_notes(), self.c._chat_notes)

    def test_its_notes_keep_each_question_in_order(self):
        # Live 2026-12-10: with the project headings Main's notes kept none of ten one-off questions, so "what was the
        # first thing I asked you?" got the oldest message still word for word.
        asked = compaction.CHAT_FOLD_AFTER_CHAT
        for words in ("numbered list", "one line for each thing the owner asked", "the first one first",
                      "Keep the lines already in the notes first", "about 500 words", "keep one for each",
                      "not from your own instructions"):
            self.assertIn(words, asked)
        self.assertNotIn("Goal and where it stands", asked)
        self.assertGreater(int(config.COMPACT_NOTES_CHARS), 3927)  # 16 questions came to 3,927 characters

    def test_no_answer_compacts_and_says_so(self):
        self.full()
        self.c._offer_move_or_compact(None)
        self.assertEqual(self.c.said[-1], Chat.CHAT_COMPACTED_UNANSWERED)
        self.assertTrue(self.c._chat_notes)

    def test_move_it_into_a_project(self):
        self.full()
        everything = [m["content"] for m in self.c.chat_history]
        self.answers = ["yeah, move it to a project", "call it Bird House"]
        self.c._offer_move_or_compact(None)
        pm = self.c.project_manager
        self.assertEqual(pm.active_slug, "bird-house")
        self.assertEqual(self.c.said[1], Chat.CHAT_NAME_QUESTION)
        self.assertEqual(self.c.said[-1], "Done. Our chat is in the project Bird House, and we're in project mode now.")
        self.assertTrue(self.c._project_mode())
        rows = self.stored()
        self.assertEqual([r[1] for r in rows], everything)  # every message, in the project
        self.assertTrue(all(r[0] == "bird-house" for r in rows))
        notes, through = compaction.load_notes(pm.project_dir("bird-house"))
        self.assertTrue(notes.startswith("Goal and where it stands"))  # compacted first, cheaply, as chat mode's
        held = len(self.c.chat_history)
        self.assertLess(held, len(everything))
        self.assertEqual(through, self.c.chat_history_ids[0] - 1)
        self.assertEqual(self.c._history_slug, "bird-house")  # the conversation carries on, not read back
        self.assertEqual(self.c._chat_notes, "")

    def test_move_without_a_name_compacts_here(self):
        self.full()
        self.answers = ["the project one", "never mind"]
        self.c._offer_move_or_compact(None)
        self.assertEqual(self.c.said[-1], Chat.CHAT_NO_NAME)
        self.assertIsNone(self.c.project_manager.active_slug)

    def test_move_by_saying_so_any_time(self):
        self.talk(2)
        self.assertTrue(self.c._handle_move_chat_command("Hey BMO, save this chat as a project called Lamp"))
        self.assertEqual(self.c.project_manager.active_slug, "lamp")
        self.assertEqual(len(self.stored()), 4)
        self.assertEqual(self.c.folds, [])  # short: nothing to compact first
        self.assertTrue(self.c._handle_move_chat_command("move this chat into a project"))
        self.assertEqual(self.c.said[-1], "This chat is already in a project.")

    def test_move_asks_for_a_name(self):
        self.talk(1)
        self.answers = ["it's called Shed Solar"]
        self.assertTrue(self.c._handle_move_chat_command("make this a project"))
        self.assertEqual(self.c.project_manager.active_slug, "shed-solar")
        for said in ("make a project", "make a project called lamp", "move the couch", "project mode"):
            self.assertFalse(Chat._MOVE_CHAT.match(said), said)

    def test_nothing_to_move(self):
        self.assertTrue(self.c._handle_move_chat_command("turn this into a project"))
        self.assertIn("nothing in this chat to move", self.c.said[-1])

    def test_compact_the_chat_in_chat_mode(self):
        self.talk(12)
        self.assertTrue(self.c._handle_compact_command("compact the chat"))
        self.assertEqual(self.c.said[-1], Chat.CHAT_COMPACTED)
        self.assertEqual(self.stored(), [])
        with mock.patch.object(config, "ENGINE_READY", False):
            self.assertTrue(self.c._handle_compact_command("compact the chat"))
        self.assertEqual(self.c.said[-1], "Compacting is for project chats. Say project mode, and open a project.")

    def test_the_answers(self):
        for answer, choice in (("move it to a project", "move"), ("project", "move"), ("yeah", "move"),
                               ("the first one", "move"), ("compact it", "compact"), ("no, compact", "compact"),
                               ("stay here", "compact"), ("contact it", "compact"), ("hmm", None), ("", None)):
            self.assertEqual(Chat._move_or_compact_choice(Chat, answer), choice, answer)
        for answer, name in (("call it Bird House", "Bird House"), ("the project is called Lamp", "Lamp"),
                             ("Garage Shelf", "Garage Shelf"), ("never mind", "")):
            self.assertEqual(Chat._project_name_from(answer), name, answer)

    def test_the_listening_loop_asks_before_listening(self):
        loop = chat_source()
        loop = loop[loop.index("self._tracer().finish()  # the last turn is over"):]
        self.assertLess(loop.index("if self._chat_mode_full() and self._idle_for_tidy_up():"), loop.index("prompt = self.listen(source"))

    def test_another_chat_starts_without_the_old_notes(self):
        self.c._chat_notes = "Goal and where it stands\nold"
        self.c._project_changed()
        self.assertEqual(self.c._chat_notes, "")


if __name__ == "__main__":
    unittest.main()
