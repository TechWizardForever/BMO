"""The 13 plan and work-log bugs found 2026-12-13, one test each."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import plan, worklog


def workspace(text=None):
    folder = Path(tempfile.mkdtemp())
    if text is not None:
        (folder / "PLAN.md").write_text(text, encoding="utf-8", newline="")   # as given: no \r\n on Windows (2026-12-24)
    return folder


class PlanBugs(unittest.TestCase):
    def test_1_steps_all_numbered_one_are_counted_in_order(self):
        ws = workspace("# Plan: Shelf\n\n## Steps\n1. [x] Measure - Main\n1. [ ] Design - Engineering\n"
                       "1. [ ] Cut list - Coding\n")
        current = plan.load(ws)
        self.assertEqual([s.number for s in current.steps], [1, 2, 3])
        self.assertEqual(current.step(2).text, "Design")
        step = current.next_step
        self.assertEqual((step.number, step.text), (2, "Design"))
        plan.set_status(current, step.number, "working")
        lines = (ws / "PLAN.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[3:6], ["1. [x] Measure - Main", "1. [~] Design - Engineering", "1. [ ] Cut list - Coding"])
        self.assertEqual(plan.add_step(plan.load(ws), "Paint it"), 4)

    def test_2_brackets_typed_by_hand_stay(self):
        ws = workspace("# Plan: Shelf\n\n## Steps\n1. [ ] Measure - Main\n2. [x] Buy screws (M3 x 10)\n")
        current = plan.load(ws)
        self.assertEqual(current.step(2).text, "Buy screws (M3 x 10)")
        plan.set_status(current, 2, "todo")
        self.assertEqual((ws / "PLAN.md").read_text(encoding="utf-8").splitlines()[4], "2. [ ] Buy screws (M3 x 10)")
        plan.set_status(plan.load(ws), 1, "done", "checked: pytest passed")
        current = plan.load(ws)
        self.assertEqual((current.step(1).text, current.step(1).brain), ("Measure", "Main"))
        plan.set_status(current, 1, "todo")  # BMO's own note goes when it's reopened
        self.assertEqual((ws / "PLAN.md").read_text(encoding="utf-8").splitlines()[3], "1. [ ] Measure - Main")

    def test_3_brain_names_typed_any_way(self):
        ws = workspace("# Plan: X\n\n## Steps\n1. [ ] Write the script - coding\n2. [ ] Write the parser - Heavy Coding\n"
                       "3. [ ] Read the drawing - deep vision\n4. [ ] Tidy up - FAST CODING\n")
        steps = [(s.text, s.brain) for s in plan.load(ws).steps]
        self.assertEqual(steps, [("Write the script", "Coding"), ("Write the parser", "Heavy Coding"),
                                 ("Read the drawing", "Deep Vision"), ("Tidy up", "Fast Coding")])
        self.assertEqual(plan.BRAIN_PROFILES["Heavy Coding"], "heavy-coding")
        self.assertEqual(plan.BRAIN_PROFILES["Fast Coding"], "coding")

    def test_4_a_plan_without_a_goal_keeps_its_yes(self):
        current = plan.load(workspace("## Steps\n1. [ ] Design - Engineering\n"))
        folder = Path(tempfile.mkdtemp())
        self.assertFalse(plan.approved(folder, current))
        plan.approve(folder, current)
        self.assertTrue(plan.approved(folder, current))
        self.assertFalse(plan.approved(folder, plan.load(workspace("# Plan: Other\n\n## Steps\n1. [ ] A - Coding\n"))))

    def test_6_bold_from_a_draft_is_left_out(self):
        self.assertEqual(plan.parse_draft("1. **Measure the wall** | **Main**\n2. __Write the script__ | `Coding`\n"
                                          "3. Write cut_list.py | Coding"),
                         [("Measure the wall", "Main"), ("Write the script", "Coding"), ("Write cut_list.py", "Coding")])

    def test_7_a_windows_plan_keeps_its_line_endings(self):
        ws = workspace()
        (ws / "PLAN.md").write_bytes(b"# Plan: X\r\n\r\n## Steps\r\n1. [ ] A - Main\r\n")
        plan.set_status(plan.load(ws), 1, "done")
        self.assertEqual((ws / "PLAN.md").read_bytes(), b"# Plan: X\r\n\r\n## Steps\r\n1. [x] A - Main\r\n")
        plan.add_step(plan.load(ws), "B")
        self.assertNotIn(b"\n", (ws / "PLAN.md").read_bytes().replace(b"\r\n", b""))
        ws = workspace("# Plan: Y\n\n## Steps\n1. [ ] A - Main\n")
        plan.set_status(plan.load(ws), 1, "done")
        self.assertNotIn(b"\r", (ws / "PLAN.md").read_bytes())

    def test_8_the_spoken_goal_keeps_capitals_that_mean_something(self):
        for goal, said in (("PCB layout", "to PCB layout"), ("Build a shelf", "to build a shelf"), ("X", "to x")):
            ws = workspace(f"# Plan: {goal}\n\n## Steps\n1. [ ] A - Main\n")
            self.assertIn(said, plan.spoken_status(plan.load(ws), "Board"))


class AddingStepsByVoice(unittest.TestCase):
    def test_5_an_engineering_step_and_the_other_brains(self):
        from systems.chat import Chat
        for said, brain, text in (("add an engineering step check the load", "Engineering", "check the load"),
                                  ("add a deep vision step read the drawing", "Deep Vision", "read the drawing"),
                                  ("add a step for deep vision read the drawing", "Deep Vision", "read the drawing"),
                                  ("add a heavy coding step write the parser", "Heavy Coding", "write the parser"),
                                  ("add a fast coding step write the tests", "Fast Coding", "write the tests"),
                                  ("add a step that says buy screws", "Main", "buy screws"),
                                  ("add buy screws to the plan", "Main", "buy screws")):
            found = Chat._PLAN_ADD.match(said)
            self.assertIsNotNone(found, said)
            self.assertEqual(((found.group("brain") or found.group("brain2") or "main").title(),
                              found.group("text") or found.group("text2")), (brain, text), said)


class WorkLogBugs(unittest.TestCase):
    def test_9_a_new_plan_with_the_same_goal_starts_without_old_files(self):
        log = worklog.WorkLog(Path(tempfile.mkdtemp()))
        for n, (text, name) in enumerate((("Write the old script", "old_script.py"),), 1):
            log.add(worklog.entry(at=datetime.now(), brains=["coding"], asked="x", answer="y", tools=[], files=[name],
                                  checks=[], outcome="done", step=n, goal="Build a shelf", step_text=text))
        entries = log.recent(50)
        self.assertEqual(worklog.step_files(entries, 1, "Build a shelf", "Draw the bracket"), [])
        self.assertEqual(worklog.step_files(entries, 1, "Build a shelf", "Write the old script"), ["old_script.py"])
        legacy = {"step": 1, "goal": "Build a shelf", "files": ["legacy.py"]}  # from before step_text was kept
        self.assertEqual(worklog.step_files([legacy], 1, "Build a shelf", "Anything"), ["legacy.py"])

    def test_10_a_request_is_kept_past_a_word_or_two(self):
        cut = lambda text: worklog.first_sentence(text, 120, 3)
        self.assertEqual(cut("Okay. Write a snake game with a score. Then more."), "Okay. Write a snake game with a score.")
        self.assertEqual(cut("Write a snake game. Then more."), "Write a snake game.")
        self.assertEqual(cut("Fix it."), "Fix it.")
        self.assertEqual(cut("Okay. Sure"), "Okay. Sure")
        item = worklog.entry(at=datetime.now(), brains=["coding"], asked="Okay. Write a snake game.", answer="Done. Saved.",
                             tools=[], files=[], checks=[], outcome="done")
        self.assertEqual((item["asked"], item["answer"]), ("Okay. Write a snake game.", "Done."))  # answers as before
        self.assertIn('for "Okay. Write a snake game"', worklog.describe(item, datetime.now()))

    def test_11_only_a_tools_own_result_says_it_failed(self):
        self.assertTrue(worklog.tool_worked('1: {"ok": false, "reason": "none"}\n2: }'))
        self.assertFalse(worklog.tool_worked('{"ok": false, "error": "x"}'))
        self.assertFalse(worklog.tool_worked("{'ok': False, 'error': 'x'}".replace("False", "false")))

    def test_12_heavy_coding_is_named_for_a_brain_taking_over(self):
        item = worklog.entry(at=datetime.now(), brains=["heavy-coding"], asked="x", answer="y", tools=[], files=[],
                             checks=[], outcome="done")
        self.assertIn("[Heavy Coding]", worklog.for_brain([item]))

    def test_13_big_entries_still_trim_under_the_limit(self):
        log = worklog.WorkLog(Path(tempfile.mkdtemp()))
        old = worklog.MAX_BYTES, worklog.KEEP
        worklog.MAX_BYTES, worklog.KEEP = 20_000, 30
        try:
            for n in range(60):
                log.add(worklog.entry(at=datetime.now(), brains=["coding"], asked=f"Request {n}.", answer="b" * 160,
                                      tools=[{"name": f"tool_{k}", "ok": True} for k in range(30)],
                                      files=[f"src/folder/file_{k}.py" for k in range(20)], checks=[], outcome="done"))
                self.assertLessEqual(log.path.stat().st_size, worklog.MAX_BYTES + 2000)
        finally:
            worklog.MAX_BYTES, worklog.KEEP = old
        self.assertEqual(log.recent(1)[0]["asked"], "Request 59.")
        self.assertTrue(all(json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()))


if __name__ == "__main__":
    unittest.main()
