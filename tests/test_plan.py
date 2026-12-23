"""A project's plan (workbench W2, 2026-12-06): PLAN.md the owner can open and edit; BMO reads it back, ticks steps off
and adds steps himself, and a brain drafts a new one that "Hey BMO, yes" keeps."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from systems import plan, worklog
from systems.chat import Chat
from systems.projects import ProjectManager
from chat_source import chat_source, method_source  # noqa: E402

SOURCE = chat_source()
STEPS = [("Measure the wall space", "Main"), ("Design the bracket", "Engineering"), ("Write the cut list script", "Coding")]


def manager(root):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0.0, auto_git=False)


class TheFile(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        plan.write_new(self.ws, "Build a garage shelf", STEPS)

    def test_read_back(self):
        got = plan.load(self.ws)
        self.assertEqual(got.goal, "Build a garage shelf")
        self.assertEqual([(s.number, s.text, s.brain, s.status) for s in got.steps],
                         [(1, "Measure the wall space", "Main", "todo"), (2, "Design the bracket", "Engineering", "todo"),
                          (3, "Write the cut list script", "Coding", "todo")])
        self.assertIsNone(plan.load(Path(tempfile.mkdtemp())))

    def test_changes_leave_the_owners_own_writing_alone(self):
        path = plan.path_for(self.ws)
        path.write_text(path.read_text().replace("## Decisions\n", "## Decisions\n- PLA for the brackets\n")
                        + "\nMy own note.\n")
        current = plan.load(self.ws)
        plan.set_status(current, 1, "done", "checked: measured twice")
        plan.add_step(plan.load(self.ws), "Print a test bracket.")
        text = path.read_text()
        self.assertIn("1. [x] Measure the wall space - Main (checked: measured twice)", text)
        self.assertIn("4. [ ] Print a test bracket - Main", text)
        self.assertIn("- PLA for the brackets", text)
        self.assertTrue(text.rstrip().endswith("My own note."))
        self.assertEqual(plan.load(self.ws).decisions, ["PLA for the brackets"])

    def test_steps_the_owner_typed_differently(self):
        plan.path_for(self.ws).write_text("# Plan: Shelf\n\n## Steps\n1) [X] Buy wood\n2. [~] Cut it — Engineering\n"
                                          "3. [-] Paint it\n")
        got = plan.load(self.ws)
        self.assertEqual([(s.status, s.brain) for s in got.steps], [("done", "Main"), ("working", "Engineering"),
                                                                    ("skipped", "Main")])
        self.assertEqual(got.next_step.number, 2)

    def test_adding_to_a_handwritten_plan_creates_its_steps_section(self):
        path = plan.path_for(self.ws)
        path.write_text("# Plan: Garden\n## Decisions\n- Wood\n")
        stale = plan.load(self.ws)
        self.assertEqual(plan.add_step(stale, "Draw the layout"), 1)
        self.assertEqual(plan.add_step(stale, "Check the layout", "Vision"), 2)
        current = plan.load(self.ws)
        self.assertEqual([s.number for s in current.steps], [1, 2])
        self.assertEqual(plan.BRAIN_PROFILES[current.step(2).brain], "deep-vision")
        self.assertEqual(current.decisions, ["Wood"])

    def test_status_follows_shifted_lines_and_preserves_manual_edits(self):
        stale = plan.load(self.ws)
        path = stale.path
        path.write_text("Owner note.\n" + path.read_text().replace("1. [ ]", "1) [ ]"))
        self.assertTrue(plan.set_status(stale, 1, "working"))
        self.assertIn("1) [~] Measure the wall space", path.read_text())
        path.write_text(path.read_text().replace("Measure the wall space", "Check the width"))
        self.assertIsNone(plan.set_status(stale, 1, "done"))
        self.assertEqual(plan.load(self.ws).step(1).status, "working")

    def test_a_new_plan_keeps_the_old_one(self):
        plan.write_new(self.ws, "Another goal", STEPS[:2])
        self.assertEqual(len(list(self.ws.glob("PLAN-*.md"))), 1)
        self.assertEqual(plan.load(self.ws).goal, "Another goal")

    def test_what_bmo_says(self):
        current = plan.load(self.ws)
        self.assertEqual(plan.spoken_next(current, "Garage Shelf"), "Next is step 1, Measure the wall space.")
        plan.set_status(current, 1, "done")
        current = plan.load(self.ws)
        self.assertEqual(plan.spoken_status(current, "Garage Shelf"),
                         "The Garage Shelf plan to build a garage shelf has 3 steps, 1 done. "
                         "Next is step 2, Design the bracket, for Engineering.")
        self.assertEqual(plan.spoken_steps(current), "1: Measure the wall space (done). 2: Design the bracket, Engineering. "
                                                     "3: Write the cut list script, Coding.")

    def test_for_a_brain_short_and_capped(self):
        text = plan.for_brain(plan.load(self.ws))
        self.assertEqual(text.splitlines()[:2], ["Goal: Build a garage shelf (0 of 3 steps done)",
                                                 "now: step 1 [Main] Measure the wall space"])
        long = plan.load(self.ws)
        long.decisions = ["x" * 300] * 3
        self.assertLessEqual(len(plan.for_brain(long, cap=600)), 600)

    def test_a_brains_draft(self):
        self.assertEqual(plan.parse_draft("Here is the plan:\n1. Measure the wall | Main\n2. Design the bracket | engineering\n"
                                          "- Write a script | Coder\nThanks!"),
                         [("Measure the wall", "Main"), ("Design the bracket", "Engineering"), ("Write a script", "Coding")])


class Saying(unittest.TestCase):
    def chat(self, with_plan=True):
        c = Chat.__new__(Chat)
        c.project_manager = manager(Path(tempfile.mkdtemp()))
        c.project_manager.create_project("Garage Shelf")
        if with_plan:
            plan.write_new(c.project_manager._workspace(c.project_manager.active_slug), "Build a garage shelf", STEPS)
        c.active_profile_name = "normal"
        c.said, c.asked = [], []
        c._say_local = lambda command, text: c.said.append(text) or True
        c._confirm_by_voice = lambda question, **k: (c.asked.append(question), True)[1]
        c._keep_alive = lambda: "5m"
        c._ollama_options = lambda **k: {}
        c._response_content = lambda response: response["message"]["content"]
        return c

    def test_asking_and_ticking_off(self):
        c = self.chat()
        for said, expected in (("What's next?", "Next is step 1, Measure the wall space."),
                               ("mark step one done", "Step 1 done. Next is step 2, Design the bracket, for Engineering."),
                               ("Where are we on the plan?", "The Garage Shelf plan to build a garage shelf has 3 steps, 1 done. "
                                                 "Next is step 2, Design the bracket, for Engineering."),
                               ("skip step 2", "Step 2 skipped. Next is step 3, Write the cut list script, for Coding."),
                               ("undo step 2", "Step 2 is open again."),
                               ("add a coding step write the tests", "Added step 4: write the tests, for Coding."),
                               ("step 9 is done", "There's no step 9. The plan has 4 steps.")):
            c.said.clear()
            self.assertTrue(c._handle_plan_command(said), said)
            self.assertEqual(c.said, [expected], said)
        self.assertIn("4. [ ] write the tests - Coding", plan.path_for(c.project_manager.active_workspace).read_text())

    def test_without_a_plan_or_a_project(self):
        c = self.chat(with_plan=False)
        c._handle_plan_command("what's next")
        self.assertTrue(c.said[0].startswith("There's no plan for Garage Shelf yet."))
        c.project_manager.close_project()
        self.assertFalse(c._handle_plan_command("what's next"))  # conversation, for the brain
        self.assertTrue(c._handle_plan_command("mark step 2 done"))
        self.assertEqual(c.said[-1], "No project is open. Say open project, and its name.")
        self.assertFalse(c._handle_make_plan("let's plan my weekend"))

    def test_making_a_plan(self):
        c = self.chat(with_plan=False)
        draft = {"message": {"content": "1. Measure the wall | Main\n2. Design the bracket | Engineering\n"
                                        "3. Write the cut list script | Coding"}}
        with mock.patch("systems.chat.ollama.chat", return_value=draft) as asked:
            self.assertTrue(c._handle_make_plan("make a plan for building a garage shelf"))
        sent = asked.call_args.kwargs["messages"]
        self.assertEqual(sent[0]["content"], Chat.PLAN_DRAFT_SYSTEM)
        self.assertIn("Goal: building a garage shelf", sent[1]["content"])
        self.assertIn("Here's a plan with 3 steps. 1: Measure the wall. 2: Design the bracket, Engineering.", c.asked[0])
        saved = plan.load(c.project_manager.active_workspace)
        self.assertEqual(saved.goal, "Building a garage shelf")
        self.assertEqual(len(saved.steps), 3)
        self.assertEqual(c.said[-1], "Saved. It's in the Garage Shelf project as PLAN.md. Say what's next to start.")
        logged = worklog.WorkLog(c.project_manager.project_dir()).recent()
        self.assertEqual(logged[-1]["files"], ["PLAN.md"])

    def test_no_keeps_nothing(self):
        c = self.chat(with_plan=False)
        c._confirm_by_voice = lambda question, **k: False
        draft = {"message": {"content": "1. A step here | Main\n2. Another step | Coding"}}
        with mock.patch("systems.chat.ollama.chat", return_value=draft):
            c._handle_make_plan("let's plan the robot arm")
        self.assertEqual(c.said[-1], "Okay, I didn't save it.")
        self.assertIsNone(plan.load(c.project_manager.active_workspace))

    def test_given_to_the_brains_after_the_history(self):
        c = self.chat()
        self.assertTrue(c._plan_for_brain().startswith("Goal: Build a garage shelf"))
        c.project_manager.close_project()
        self.assertEqual(c._plan_for_brain(), "")
        messages = method_source('_ollama_messages', source=SOURCE)
        self.assertLess(messages.index("plan_text = self._plan_for_brain()"),
                        messages.index('"content": "TURN-SPECIFIC CONTEXT (not policy):'))
        self.assertLessEqual(config.PLAN_CONTEXT_CHARS, 600)


if __name__ == "__main__":
    unittest.main()
