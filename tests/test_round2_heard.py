"""The questions answered without a brain, as Whisper really writes them (2026-12-12 hear check): each one said in BMO's
own Piper voice at three speeds, quiet and with fan noise, and written down by base.en with his settings. Before the
fixes only 224 of 462 of those hearings reached their command; these rows are ones that didn't. And sentences that are
the brain's stay the brain's, sound-alikes or not. Some are what BMO's voice does ("Shelly the readings"); the owner's
voice will have its own: add what the logs show."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import command_router as router  # noqa: E402
import config  # noqa: E402
from systems import fact_query, file_history, library, reminders  # noqa: E402
from systems.chat import Chat  # noqa: E402
from systems.projects import ProjectManager  # noqa: E402

HEARD = (  # what Whisper wrote -> the command that must take it
    ("What did we do with Friday?", "day_question"), ("Where have we done this week?", "day_question"),
    ("What did I work on the suite?", "day_question"), ("Why have we done this week?", "day_question"),
    ("What's do?", "task_command"), ("What's do this week?", "task_command"), ("What's to this week?", "task_command"),
    ("What's still?", "task_command"), ("Any overdue tests?", "task_command"), ("I need overdue tests!", "task_command"),
    ("What's on my to-do list?", "task_command"), ("What's on my digital list?", "task_command"),
    ("With my tasks.", "task_command"), ("Bliss my tasks!", "task_command"), ("List my casks.", "task_command"),
    ("At a task to order filament by Friday.", "task_command"), ("Added cast to order filament by Friday.", "task_command"),
    ("Mark the filament test done.", "task_command"), ("Mark the filament cast done.", "task_command"),
    ("Tip off the filament task.", "task_command"), ("Stick off the filament task!", "task_command"),
    ("Shelly, the readings.", "fact_question"), ("Joey the readings.", "fact_question"),
    ("Chilling the readings?", "fact_question"), ("Where are the bench tests?", "fact_question"),
    ("What's the measurements from yesterday?", "fact_question"), ("List of measurements from yesterday.", "fact_question"),
    ("Liston measurement is over 20 volts.", "fact_question"), ("With the facts!", "fact_question"),
    ("List effects!", "fact_question"), ("Where's the facts?", "fact_question"),
    ("Sharky Intique Fan!", "trend_question"), ("Braff the intake fan!", "trend_question"),
    ("What changed in plan die indeed today?", "file_history"), ("What changed and planned on in tea today?", "file_history"),
    ("Show the History of Notes.MD", "file_history"), ("Show the history of notes.empty!", "file_history"),
    ("Put back yesterday's planned on in tea!", "file_history"), ("Put that yesterday's plan dot indeed.", "file_history"),
    ("Pick a memo.", "memo"), ("Start it eating!", "memo"), ("Start the cheating.", "memo"),
    ("See that as a prompt call parts list?", "saved_prompt"), ("See that is a pro called parts list.", "saved_prompt"),
    ("Say that is a prompt call parts list", "saved_prompt"), ("Run the parts list.", "saved_prompt"),
    ("Remind the next Tuesday morning to call the supplier.", "reminder_command"),
    ("Reminding the next Tuesday morning to call the supplier.", "reminder_command"),
    ("Twitch to the bench, Ben.", "project_switch"), ("Be a firmware project called Fan Controller.", "project_command"),
    ("Should the history of notes dot MD?", "file_history"), ("Jilly the readings.", "fact_question"),
    ("Let's the measurements from yesterday.", "fact_question"), ("What's two?", "task_command"),
    ("What's on my to-to list?", "task_command"), ("I had tasked order filament by Friday.", "task_command"),
    ("Attached to order filament by Friday.", "task_command"), ("Boy have we done this week?", "day_question"),
    ("Look did I work on this week?", "day_question"), ("Say that is a prob call part list.", "saved_prompt"),
    ("New firmware product called Fan Controller", "project_command"),
    ("Nemo open bench fan.", "library_command"), ("Nemo, what's due?", "task_command"),  # a clipped Hey BMO, live 12-12
    # Other wordings, not mishearings
    ("Draw the intake fan.", "trend_question"),
    ("What's on my plate today?", "task_command"), ("What do I need to do this week?", "task_command"),
    ("Is there anything due tomorrow?", "task_command"), ("What's left to do?", "plan_command"),  # the plan's, as before
    ("Give me a recap of yesterday.", "day_question"), ("What got done this week?", "day_question"),
    ("How is the intake fan trending?", "trend_question"), ("Show me a chart of the intake fan.", "trend_question"),
    ("Show the history of the notes file.", "file_history"), ("New memo.", "memo"), ("Take a note.", "memo"),
    ("Keep that as a prompt called parts list.", "saved_prompt"),
)
MEMO_ENDS = ("And memo!", "and Mimmel", "Drop the memo.", "Top the memo!", "Bang memo!", "And lemo!", "Dr. Nemo",
             "Duck the memo!", "Finished the memo!", "Finish the demo!", "Hey Bemo End Meno", "Save the memo.", "Memo over.",
             "Stop dictating.", "End memo.")
BRAIN = ("What's new today?", "What's doing today?", "Let's do this week!", "What do we do on Friday?",
         "What can we decide?", "What changed in the code?", "What changed in the new kernel?",
         "What is the history of Rome?", "Show me the history of the Roman Empire.", "What's the trend in AI this year?",
         "How has the weather changed?", "How is the stock market trending?", "Run the tests.", "Take a break.",
         "Start ticking.", "List the effects of caffeine.", "What are the side effects?",
         "Where are the measurements stored?", "Mark the bench test done.", "What's to like about it?",
         "What is due process?", "Chart a course to Mars.", "How is the intake fan doing?", "How has the team changed?",
         "What did we decide about dinner?", "What's the trend for winter coats?", "Show the history of Python.",
         "Put back the chairs.", "Remind the team about the meeting.", "See that is a problem.",
         "What do I need to do to fix the fan?", "Give me a recap of the movie we watched yesterday.",
         "Why have we done this?", "Where's my phone?", "With the facts we have, what should I buy?",
         "Joey is my friend.", "Take off the lid.", "Drop the subject.", "What's due on a credit card?",
         "List of the best movies.", "What changed and why?", "Save that thought.", "Run the dishwasher.",
         "Send the email.", "What's the train schedule for Boston?", "What's still open on Sundays?",
         "I need overdue library books renewed.", "That's the measurements from yesterday.",
         "Should the history books be updated?", "Draw me a picture.", "Draw the curtains.", "Duck the question.",
         "I had a task to finish yesterday but I forgot.", "Attached to the wall by the door.", "What's two plus two?",
         "There's a new Apple product called Vision Pro.", "Let's do it.", "Let's the fun begin.",
         "Look, did you see that?", "Boy, that was loud.", "And a to-do list would help.",
         "Finding Nemo is a good movie.")


class Heard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(tempfile.mkdtemp())
        cls.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                                exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=2000,
                                retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        cls.slug = cls.pm.create_project("Bench Fan")["slug"]
        cls.ws = cls.pm._workspace(cls.slug)
        (cls.ws / "plan.md").write_text("# Plan\n\nBuild the shroud.\n")
        (cls.ws / "notes.md").write_text("# Notes\n\nThe fan is loud.\n")
        for value in ("23.8", "24.1"):
            cls.pm.set_project_fact("Intake fan", value, units="V", category="measurement")
        cls.data = tempfile.mkdtemp()
        (Path(cls.data) / "prompts").mkdir()
        (Path(cls.data) / "prompts" / "parts-list.md").write_text("List the parts we still need to buy.\n")

    def route(self, said):
        for project in self.pm.list_projects():
            if project["slug"] != self.slug:  # a template phrase makes its project each time
                import shutil
                shutil.rmtree(self.pm.project_dir(project["slug"]), ignore_errors=True)
        self.pm.open_project(self.slug)
        (self.ws / "TASKS.md").write_text("- [ ] order filament 📅 2030-01-04\n")
        c = router.make("idle")
        c.project_manager = self.pm
        c.memory_store = None
        c.chat_history = [{"role": "user", "content": "List the parts we still need to buy."}]
        c._open_project_path = lambda *a, **k: None
        c.library_view.open("projects", library.project_items(self.pm.list_projects()), grid=False,
                            extra={"slug": self.pm.active_slug, "mode": "talk"})
        with contextlib.redirect_stdout(io.StringIO()), mock.patch("config.DATA_ROOT", Path(self.data)), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("no network in the test")):
            taken = c._handle_local_command(said)
        return [name.removeprefix("_handle_") for name in c._taken] if taken else ["BRAIN"]

    def test_what_whisper_wrote_reaches_its_command(self):
        for said, wanted in HEARD:
            with self.subTest(said=said):
                self.assertIn(wanted, self.route(said))

    def test_the_brains_sentences_stay_the_brains(self):
        for said in BRAIN:
            with self.subTest(said=said):
                self.assertEqual(self.route(said), ["BRAIN"])

    def test_a_memo_ends_as_heard_and_only_then(self):
        for said in MEMO_ENDS:
            self.assertTrue(Chat._is_memo_end(said), said)
        for said in ("And then we ordered the memo paper.", "Drop it off tomorrow.", "In the middle of the shroud.",
                     "The end."):
            self.assertFalse(Chat._is_memo_end(said), said)

    def test_a_file_named_with_whispers_dot_md(self):
        for said, wanted in (("plan die indeed", "plan.md"), ("planned i am deep", "plan.md"),
                             ("plan down empty", "plan.md"), ("notes.empty", "notes.md"), ("the notes file", "notes.md"),
                             ("plan dot-indee", "plan.md"), ("spaceship dot md", None)):
            self.assertEqual(file_history.find_file(self.pm, self.slug, said), wanted, said)

    def test_a_fact_question_about_no_fact_is_the_brains(self):
        facts = self.pm.project_facts(self.slug, include_superseded=True)
        self.assertTrue(fact_query.names_a_fact(facts, fact_query.parse("list the measurements for the intake fan")))
        self.assertTrue(fact_query.names_a_fact(facts, fact_query.parse("list the measurements over 20 volts")))
        self.assertFalse(fact_query.names_a_fact(facts, fact_query.parse("show me the history of the roman empire")))
        self.assertIsNone(fact_query.parse("what change in the code"))  # BMO's cleaned retry of "what changed…"

    def test_a_misheard_remind_me_only_with_a_time(self):
        self.assertIsNotNone(reminders.parse("Remind the next Tuesday morning to call the supplier."))
        self.assertIsNone(reminders.parse("Remind the team about the meeting."))


if __name__ == "__main__":
    unittest.main()
