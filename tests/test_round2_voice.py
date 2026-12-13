"""What's due, tasks, day questions and fact questions by voice, answered without a brain (2026-12-12).
And none of them takes a sentence that belongs to another command or to the brain."""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import library, worklog
from systems.chat import Chat
from systems.projects import ProjectManager


class Voice(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        self.fan = self.pm.create_project("Bench Fan")["slug"]
        self.said = []
        c = self.c = Chat.__new__(Chat)
        c.project_manager = self.pm
        c.library_view = library.LibraryView()
        c._say_local = lambda command, text: self.said.append(text) or True
        c.state = None
        self.today = date.today()

    def workbench(self):
        self.c.library_view.open("projects", library.project_items(self.pm.list_projects()), grid=False,
                                 extra={"slug": self.pm.active_slug, "mode": "talk"})

    def ask(self, said):
        c = self.c
        return c._handle_day_question(said) or c._handle_task_command(said) or c._handle_fact_question(said)

    def test_add_list_tick_and_whats_due(self):
        friday = self.today + timedelta(days=(4 - self.today.weekday()) % 7 or 7)
        self.assertTrue(self.ask("Add a task to order filament by Friday."))
        self.assertTrue(self.said[-1].startswith("Okay, I added order filament to Bench Fan's tasks, due "), self.said[-1])
        text = (self.pm._workspace(self.fan) / "TASKS.md").read_text()
        self.assertIn(f"- [ ] order filament 📅 {friday.isoformat()}", text)
        self.assertTrue(self.ask("add a task sand the shroud"))
        self.assertTrue(self.ask("List my tasks."))
        self.assertTrue(self.said[-1].startswith("2 open tasks: "))
        self.assertTrue(self.ask("What's due this week?"))
        self.assertIn("order filament", self.said[-1])
        self.assertTrue(self.ask("Mark the filament task done."))
        self.assertEqual(self.said[-1], "Ticked off order filament.")
        self.assertIn("- [x] order filament", (self.pm._workspace(self.fan) / "TASKS.md").read_text())
        self.assertTrue(self.ask("mark the spaceship task done"))
        self.assertEqual(self.said[-1], "I couldn't find that task.")

    def test_a_task_needs_a_project(self):
        self.pm.close_project()
        self.assertTrue(self.ask("add a task to call the supplier"))
        self.assertEqual(self.said[-1], "Open a project first, and I'll add it there.")

    def test_days(self):
        worklog.WorkLog(self.pm.project_dir(self.fan)).add(worklog.entry(
            at=datetime.now() - timedelta(days=1), brains=["normal"], asked="Size the blade gap.", answer="20.5 mm.",
            tools=[], files=[], checks=[], outcome="done"))
        self.assertTrue(self.ask("What did I work on yesterday?"))
        self.assertTrue(self.said[-1].startswith("Yesterday on Bench Fan, you talked with Main once"), self.said[-1])
        self.assertTrue(self.ask("what did we do on the bench fan this week"))
        self.assertIn("Bench Fan", self.said[-1])
        self.assertFalse(self.ask("what did we do on the spaceship yesterday"))  # not a project: the brain's
        self.assertFalse(self.ask("what did we do"))  # no day: the work log's own answer

    def test_fact_questions_only_in_a_project(self):
        self.pm.set_project_fact("Intake fan", "23.8", units="V", category="measurement")
        self.assertFalse(self.ask("list the measurements over 20 volts"))  # on the face: no project's facts
        self.workbench()
        self.assertTrue(self.ask("List the measurements over 20 volts."))
        self.assertEqual(self.said[-1], "1 measurement: Intake fan, 23.8 V (today).")

    def test_facts_written_in_a_file_answer_too(self):
        (self.pm._workspace(self.fan) / "spec.md").write_text("# Spec\nBlade gap:: 20.5 mm\n")
        self.workbench()
        self.assertTrue(self.ask("Which facts are in millimeters?"))
        self.assertEqual(self.said[-1], "1 fact: Blade gap, 20.5 mm.")

    def test_a_measurements_trend(self):
        for value in ("22.1", "23.8"):
            self.pm.set_project_fact("Intake fan", value, units="V", category="measurement")
        self.workbench()
        self.c._open_project_path = mock.Mock()
        self.assertTrue(self.c._handle_trend_question("How has the intake fan changed?"))
        self.assertTrue(self.said[-1].startswith("Intake fan: 2 readings from "), self.said[-1])
        self.assertIn("22.1 V to 23.8 V, up 7.7%", self.said[-1])
        self.c._open_project_path.assert_not_called()  # a question: said, not drawn
        self.assertTrue(self.c._handle_trend_question("chart the intake fan"))
        self.c._open_project_path.assert_called_once()
        self.assertTrue(self.c._open_project_path.call_args.args[0].name == "intake-fan.png")
        self.assertFalse(self.c._handle_trend_question("how has the weather changed"))  # not a fact: the brain's

    def test_a_project_from_a_template(self):
        self.c.speak = lambda text, **kw: self.said.append(text)
        self.c.state = None
        self.c._archive_local_exchange = lambda *a: None
        self.c._compact_before_closing = self.c._follow_project = lambda: None
        with mock.patch("config.DATA_ROOT", Path(tempfile.mkdtemp())):
            self.assertTrue(self.c._handle_project_command("New firmware project called Kiln Timer."))
        self.assertEqual(self.said[-1], "Created and opened Kiln Timer, from the firmware template: 3 starter files.")
        self.assertTrue((self.pm.active_workspace / "src" / "main.ino").is_file())
        self.assertEqual(self.pm._read_metadata(self.pm.active_slug)["name"], "Kiln Timer")

    def memo_said(self, phrases, *, writing_seconds=0.0):
        """Take a memo with each phrase "heard" in turn (None: a moment of quiet, then for good once they run out);
        writing each one down takes writing_seconds. Returns the models it was written down with."""
        from voice_commands import VoiceSessionGate
        self.c._active_microphone = object()
        self.c.stop_event = mock.Mock(is_set=lambda: False)
        self.c.speak = lambda text, **kw: self.said.append(text)
        self.c._suspend_microphone_capture = lambda source: None
        self.c.voice_gate = VoiceSessionGate(wake_aliases=("hey bemo", "bemo", "beemo", "bmo"))
        heard = iter(list(phrases))

        def capture(source, stop_waiting=None):
            said = next(heard, None)
            if said is None:
                time.sleep(0.03)
            return said
        self.c._capture_phrase = capture
        models = []

        def write_down(audio):
            models.append(self.c.stt)
            time.sleep(writing_seconds)
            return audio  # the "audio" here is the words themselves
        self.c._transcribe_local = write_down
        with mock.patch("systems.chat.MEMO_QUIET_SECONDS", 0.05), mock.patch("systems.chat.MEMO_START_SECONDS", 0.05), \
                mock.patch("systems.chat.MEMO_ANSWER_SECONDS", 0.3):
            self.assertTrue(self.c._handle_memo("Take a memo."))  # "Hey BMO" is off by then
        return models

    def memo_text(self):
        memo, = (self.pm.active_workspace / "memos").glob("*.md")
        return memo.read_text().split("\n\n", 1)[1].strip()

    def test_a_memo(self):
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: "small.en"  # memos are heard with the bigger model, if it's here
        models = self.memo_said(["The installer comes Tuesday.", None, "Order a forty amp breaker.", "End memo."])
        self.assertEqual(set(models), {"small.en"})
        self.assertEqual(self.c.stt, "base.en")  # and commands with the usual one after
        self.assertEqual(self.said[0], "Go ahead.")
        self.assertEqual(self.said[-1], "Saved your memo, 9 words, in Bench Fan's memos.")
        self.assertEqual(self.memo_text(), "The installer comes Tuesday. Order a forty amp breaker.")
        self.assertFalse(self.c._handle_memo("what's a memo"))

    def test_the_live_memo(self):
        """Live 2026-12-12, as small.en wrote it: "End memo." came at the end of a phrase and was missed, "Hey BMO" went
        into the memo, and so did what was said after it."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["The installer comes on Tuesday the 16th.", "Order a forty amp breaker",
                        "and 25 feet of line set. End memo.", "Hey Bemo, what did we do today?"])
        self.assertEqual(self.memo_text(), "The installer comes on Tuesday the 16th. Order a forty amp breaker and 25 "
                                           "feet of line set.")
        self.said.clear()
        (self.pm.active_workspace / "memos").rename(self.pm.active_workspace / "memos-1")
        self.memo_said(["Hey Bemo, the blade gap is 20 mm.", "Hey Bemo End Meno", "Still here?"])
        self.assertEqual(self.memo_text(), "the blade gap is 20 mm.")

    def test_the_second_live_memo(self):
        """Live 2026-12-12, the retest: "End memo" came out as "…line set and memo.", and "Hey BMO, end memo" as
        "…comes on Habemo and Memo"."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["The installer comes on Tuesday the 16th. Order a 40 amp breaker and 25 feet of line set and "
                        "memo.", "The installer comes on Habemo and Memo"])
        self.assertEqual(self.memo_text(), "The installer comes on Tuesday the 16th. Order a 40 amp breaker and 25 feet "
                                           "of line set.")
        self.assertEqual(self.c._memo_words("The installer comes on Habemo and Memo"), ("The installer comes on.", True))
        self.assertEqual(self.c._memo_words("Okay, end memo."), ("", True))
        self.assertEqual(self.c._memo_words("Send the invoice and the memo."), ("Send the invoice and the memo.", False))
        self.assertEqual(self.c._memo_words("As noted in memo"), ("As noted in memo", False))
        self.assertEqual(self.c._memo_words("…25 feet of light set, and Bemo"), ("…25 feet of light set.", True))
        self.assertEqual(self.c._memo_words("Hate the moe, end the moe!"), ("", True))
        self.assertEqual(self.c._memo_words("Then call Larry and Moe"), ("Then call Larry and Moe", False))

    def test_esc_or_typing_ends_a_memo(self):
        """Esc on the projects screen is a typed "chat mode": the memo is saved, then project mode closes as usual."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        inbox = self.c._typed_inbox()
        phrases = iter(["Order a breaker.", "And a fuse."])

        def heard(source, stop_waiting=None):
            said = next(phrases, None)
            if said == "And a fuse.":
                inbox.append("chat mode")  # Esc while he listens
            return said
        self.c._active_microphone = object()
        self.c.stop_event = mock.Mock(is_set=lambda: False)
        self.c.speak = lambda text, **kw: self.said.append(text)
        self.c._suspend_microphone_capture = lambda source: None
        self.c._capture_phrase = heard
        self.c._transcribe_local = lambda audio: audio
        with mock.patch("systems.chat.MEMO_QUIET_SECONDS", 30):
            self.assertTrue(self.c._handle_memo("take a memo"))
        self.assertEqual(self.memo_text(), "Order a breaker. And a fuse.")
        self.assertEqual(list(inbox), ["chat mode"])  # still on its way
        inbox.clear()
        (self.pm.active_workspace / "memos").rename(self.pm.active_workspace / "memos-1")
        phrases = iter(["Check the fan."])
        self.c._capture_phrase = lambda source, stop_waiting=None: next(phrases, None) or inbox.append("end memo")
        with mock.patch("systems.chat.MEMO_QUIET_SECONDS", 30):
            self.assertTrue(self.c._handle_memo("take a memo"))
        self.assertEqual(self.memo_text(), "Check the fan.")
        self.assertEqual(list(inbox), [])  # a typed "end memo" is used up

    def test_are_you_done(self):
        """The owner's design (2026-12-12): after a quiet he asks; no says sorry and listens on, yes saves."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["Order a breaker.", None, None, None, "Hey BMO, no.", None, "And a fuse.", None, None, None,
                        "Hey BMO, yes."])
        self.assertEqual(self.memo_text(), "Order a breaker. And a fuse.")
        self.assertEqual(self.said, ["Go ahead.", "Are you done?", "Okay, sorry. Keep saying your memo.", "Are you done?",
                                     "Saved your memo, 6 words, in Bench Fan's memos."])

    def test_an_answer_after_a_misheard_hey_bmo(self):
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["Order a breaker.", None, None, None, "Take the mode, no.", "And a fuse.", None, None, None,
                        "Take the moe, yes", "I don't know."])
        self.assertEqual(self.memo_text(), "Order a breaker. And a fuse.")
        self.assertIn("Okay, sorry. Keep saying your memo.", self.said)

    def test_full_stops_between_phrases(self):
        join = Chat._memo_join
        self.assertEqual(join(["The installer comes on Tuesday the 16th", "Order a 40 amp breaker and 25 feet of line set."]),
                         "The installer comes on Tuesday the 16th. Order a 40 amp breaker and 25 feet of line set.")  # live
        self.assertEqual(join(["Order a forty amp breaker", "and 25 feet of line set"]),
                         "Order a forty amp breaker and 25 feet of line set.")  # one sentence, split by a pause
        self.assertEqual(join(["We need a fuse because", "I think the heater draws more"]),
                         "We need a fuse because I think the heater draws more.")
        self.assertEqual(join(["Check the fan,", "Then the shroud"]), "Check the fan, Then the shroud.")

    def test_are_you_done_with_no_answer(self):
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["Order a breaker."])  # then quiet: nobody's there
        self.assertEqual(self.memo_text(), "Order a breaker.")
        self.assertEqual(self.said[1:], ["Are you done?", "Saved your memo, 3 words, in Bench Fan's memos."])

    def test_talking_on_instead_of_answering(self):
        """Words said after "Are you done?" that aren't yes or no are more of the memo, not lost."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        self.memo_said(["Order a breaker.", None, None, None, "And a fuse for the heater.", None, None, None, "Yes."])
        self.assertEqual(self.memo_text(), "Order a breaker. And a fuse for the heater.")
        self.assertNotIn("Okay, sorry. Keep saying your memo.", self.said)
        self.assertEqual(self.said.count("Are you done?"), 2)

    def test_a_memo_keeps_listening_while_it_writes(self):
        """Writing a phrase down never holds up hearing the next one."""
        self.c.stt = "base.en"
        self.c._memo_whisper = lambda: None
        heard_at = []
        phrases = iter(["One.", "Two.", "Three.", "End memo."])
        self.c._capture_phrase = lambda source, stop_waiting=None: heard_at.append(time.monotonic()) or next(phrases, None)
        self.c._active_microphone = object()
        self.c.stop_event = mock.Mock(is_set=lambda: False)
        self.c.speak = lambda text, **kw: self.said.append(text)
        self.c._suspend_microphone_capture = lambda source: None
        self.c._transcribe_local = lambda audio: time.sleep(0.2) or audio
        with mock.patch("systems.chat.MEMO_QUIET_SECONDS", 0.05), mock.patch("systems.chat.MEMO_START_SECONDS", 0.05):
            self.assertTrue(self.c._handle_memo("take a memo"))
        self.assertLess(heard_at[3] - heard_at[0], 0.2)  # all four heard before the first was written down
        self.assertEqual(self.memo_text(), "One. Two. Three.")

    def test_a_memo_without_the_bigger_model(self):
        self.c.stt = "base.en"
        with mock.patch("config.MEMO_STT_MODEL", "no-such-whisper-model"):
            self.assertIsNone(Chat._memo_whisper())  # not on this computer: never downloaded here
            models = self.memo_said(["Order a breaker.", "End memo."])
        self.assertEqual(set(models), {"base.en"})
        self.assertEqual(self.said[-1], "Saved your memo, 3 words, in Bench Fan's memos.")

    def test_my_own_prompt(self):
        self.c.chat_history = [{"role": "user", "content": "Make a parts list from the notes: part, quantity, price."}]
        sent = []
        self.c.submit_typed = sent.append
        with mock.patch("config.DATA_ROOT", Path(tempfile.mkdtemp())):
            self.assertTrue(self.c._handle_saved_prompt("Save that as a prompt called parts list."))
            self.assertEqual(self.said[-1], "Saved. Say run my parts list to send it again.")
            self.assertTrue(self.c._handle_saved_prompt("Run my parts lists."))
            self.assertEqual(sent, ["Make a parts list from the notes: part, quantity, price."])
            self.assertEqual(self.said[-1], "Sending your parts list prompt.")
            self.assertFalse(self.c._handle_saved_prompt("run my tests"))  # no such prompt: someone else's
            self.assertFalse(self.c._handle_saved_prompt("run the tests"))

    def test_other_sentences_go_elsewhere(self):
        self.workbench()
        for said in ("what time is it", "mark step 2 done", "what did we do", "what changed in the code",
                     "remind me to call mom at 5", "I finished the print and it looks great", "show my projects",
                     "how do I add a task in python", "what is due process"):
            self.assertFalse(self.ask(said), said)


if __name__ == "__main__":
    unittest.main()
