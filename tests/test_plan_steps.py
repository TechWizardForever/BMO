"""Working through a plan (workbench W3, 2026-12-06): "work on the next step" loads the brain the step needs (keeping
the plan was the owner's one yes for its brain switches), gives it the step with the plan and the project's recent
work, logs what it did, and goes back to Main unless the next step needs the same brain."""
from datetime import datetime
import os
from pathlib import Path
import sys
import tempfile
import threading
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
STEPS = [("Measure the wall space", "Main"), ("Design the bracket", "Engineering"), ("Write the cut list script", "Coding"),
         ("Write the tests", "Coding")]


def manager(root):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0.0, auto_git=False)


class Phrases(unittest.TestCase):
    def test_ways_to_say_it(self):
        for said, number in (("work on the next step", None), ("Let's do the next step.", None),
                             ("do step 3", "3"), ("work on step two", "two"), ("walk on the next stop", None),
                             ("okay let's work on step to", "to"), ("move on to step three", "three"),
                             ("do the next one please", None), ("keep going with the plan", None),
                             ("start the next step of the plan", None)):
            found = Chat._WORK_ON_STEP.match(Chat._normalize_command_text(said).strip(" .?!"))
            self.assertTrue(found, said)
            self.assertEqual(found.group("n"), number, said)

    def test_not_a_step(self):
        for said in ("start stop watch", "start the next one", "do step aside", "next step", "what's the next step",
                     "do the next episode", "work on my essay"):
            self.assertIsNone(Chat._WORK_ON_STEP.match(Chat._normalize_command_text(said).strip(" .?!")), said)

    def test_step_numbers_as_heard(self):
        self.assertEqual([Chat._plan_step_number(w) for w in ("to", "too", "for", "won", "3rd", "twenty one", "third")],
                         [2, 2, 4, 1, 3, 21, 3])


class OneYesPerPlan(unittest.TestCase):
    def test_same_goal_with_different_brains_requires_approval_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            plan.write_new(folder, "Build a shelf", [("Make a cut list", "Coding")])
            plan.approve(folder, plan.load(folder))
            plan.write_new(folder, "Build a shelf", [("Size the bracket", "Engineering")])
            self.assertFalse(plan.approved(folder, plan.load(folder)))

    def test_failed_replacement_keeps_the_active_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = plan.write_new(folder, "First plan", STEPS)
            old = path.read_bytes()
            replace = Path.replace

            def fail_new(source, destination):
                if destination == path:
                    raise OSError("disk full")
                return replace(source, destination)

            with mock.patch.object(Path, "replace", fail_new), self.assertRaises(OSError):
                plan.write_new(folder, "Replacement", STEPS)
            self.assertEqual(path.read_bytes(), old)

    def test_kept_with_its_goal_only(self):
        folder, ws = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        plan.write_new(ws, "Build a garage shelf", STEPS)
        current = plan.load(ws)
        self.assertFalse(plan.approved(folder, current))
        plan.approve(folder, current)
        self.assertTrue(plan.approved(folder, current))
        self.assertEqual(plan.specialists(current), ["Engineering", "Coding"])
        plan.write_new(ws, "Build a bike rack", STEPS)  # a new plan asks again
        self.assertFalse(plan.approved(folder, plan.load(ws)))


class Working(unittest.TestCase):
    def chat(self, steps=STEPS, approved=True):
        c = Chat.__new__(Chat)
        c.project_manager = manager(Path(tempfile.mkdtemp()))
        c.project_manager.create_project("Garage Shelf")
        ws = c.project_manager._workspace(c.project_manager.active_slug)
        plan.write_new(ws, "Build a garage shelf", steps)
        if approved:
            plan.approve(c.project_manager.project_dir(), plan.load(ws))
        c.active_profile_name = config.MAIN_MODEL_PROFILE
        c._manual_profile_pin = False
        c.stop_event = threading.Event()
        c.said, c.asked, c.switches, c.requests = [], [], [], []
        c._say_local = lambda command, text: c.said.append(text) or True
        c.speak = lambda text, **k: c.said.append(text)
        c._last_confirm_outcome = "approved"
        c._confirm_by_voice = lambda question, **k: (c.asked.append(question), True)[1]

        def switch(profile, **k):
            c.switches.append((profile, k.get("plan_approved")))
            c.active_profile_name = profile
            return True, "Switched"
        c._switch_profile = switch
        c._return_to_main_after_specialist = lambda name: c.switches.append(("asks to go back", name))

        def respond(text, **k):
            c.requests.append((text, dict(c._plan_step), c.active_profile_name))
            c._last_work_outcome = "done"
        c.respond = respond
        return c

    def steps(self, c):
        return {s.number: s.status for s in plan.load(c.project_manager.active_workspace).steps}

    def test_a_main_step_needs_no_switch(self):
        c = self.chat()
        self.assertTrue(c._handle_work_on_step("work on the next step"))
        self.assertEqual(c.switches, [])
        self.assertEqual(c.requests[0][0], "Work on step 1 of the plan: Measure the wall space.")
        self.assertEqual(c.requests[0][1]["number"], 1)
        self.assertEqual(c.said, ["Working on step 1, Measure the wall space.", "Say mark step 1 done when it's finished."])
        self.assertEqual(self.steps(c)[1], "working")  # the owner ticks it off (checks come in W4)
        self.assertIsNone(c._plan_step)

    def test_the_plans_yes_covers_the_switch_and_the_way_back(self):
        c = self.chat()
        plan.set_status(plan.load(c.project_manager.active_workspace), 1, "done")
        c._handle_work_on_step("do the next step")
        self.assertEqual(c.asked, [])  # no question: keeping the plan was the yes
        self.assertEqual(c.said[0], "Step 2, Design the bracket, is for Engineering. Loading it now.")
        self.assertEqual(c.requests[0][2], "engineering")
        self.assertEqual(c.switches, [("engineering", True), ("normal", True)])  # step 3 is Coding: back to Main

    def test_same_brain_next_stays_loaded(self):
        c = self.chat()
        for n in (1, 2):
            plan.set_status(plan.load(c.project_manager.active_workspace), n, "done")
        c._handle_work_on_step("work on the next step")
        self.assertEqual(c.switches, [("coding", True)])  # step 4 is Coding too: no unloading and reloading
        self.assertEqual(c.active_profile_name, "coding")
        c.switches.clear()
        plan.set_status(plan.load(c.project_manager.active_workspace), 3, "done")
        c._handle_work_on_step("work on step four")
        self.assertEqual(c.switches, [("normal", True)])  # the last step: back to Main

    def test_a_hand_written_plan_asks_once(self):
        c = self.chat(approved=False)
        c._handle_work_on_step("do step 2")
        self.assertEqual(c.asked, ["This plan's steps use Engineering and Coding. Can I switch brains for them without "
                                   "asking each time? Say Hey BMO, yes, or just say no."])
        self.assertTrue(plan.approved(c.project_manager.project_dir(), plan.load(c.project_manager.active_workspace)))
        self.assertEqual(c.switches[0], ("engineering", True))

    def test_no_means_ask_each_time_and_silence_means_not_now(self):
        c = self.chat(approved=False)
        c._confirm_by_voice = lambda question, **k: (c.asked.append(question), False)[1]
        c._last_confirm_outcome = "expired"
        c._handle_work_on_step("do step 2")
        self.assertEqual(c.said, ["Okay, I didn't switch. Step 2 is still next."])
        self.assertEqual((c.switches, c.requests), ([], []))
        c._last_confirm_outcome = "declined"
        c._handle_work_on_step("do step 2")
        self.assertEqual(c.switches[0], ("engineering", False))  # the usual question at the switch
        self.assertEqual(c.switches[-1], ("asks to go back", "engineering"))
        c.asked.clear()
        c._handle_work_on_step("do step 3")
        self.assertEqual(c.asked, [])  # not asked again this session

    def test_a_stopped_step_stays_where_it_is(self):
        c = self.chat()
        c.respond = lambda text, **k: setattr(c, "_last_work_outcome", "stopped")
        c._handle_work_on_step("do step 3")
        self.assertEqual(c.switches, [("coding", True)])  # no switching back after "stop"
        self.assertNotIn("Say mark step 3 done when it's finished.", c.said)
        self.assertEqual(self.steps(c)[3], "working")

    def test_without_a_plan_or_a_project(self):
        c = self.chat()
        os.remove(plan.path_for(c.project_manager.active_workspace))
        c._handle_work_on_step("work on the next step")
        self.assertTrue(c.said[0].startswith("There's no plan for Garage Shelf yet."))
        c.project_manager.close_project()
        self.assertFalse(c._handle_work_on_step("let's do the next one"))  # conversation, for the brain
        c = self.chat()
        for n in (1, 2, 3, 4):
            plan.set_status(plan.load(c.project_manager.active_workspace), n, "done")
        c._handle_work_on_step("work on the next step")
        self.assertEqual(c.said, ["Every step of the Garage Shelf plan is done. Say add a step if there's more to do."])
        c._handle_work_on_step("do step 9")
        self.assertEqual(c.said[-1], "There's no step 9. The plan has 4 steps.")

    def test_the_step_remembers_its_files(self):
        c = self.chat()
        log = worklog.WorkLog(c.project_manager.project_dir())
        log.add(worklog.entry(at=datetime.now(), brains=["coding"], asked="Work on step 3 of the plan.", answer="Half done.",
                              tools=[], files=["cutlist.py"], checks=[], outcome="stopped", step=3,
                              goal="Build a garage shelf"))
        log.add(worklog.entry(at=datetime.now(), brains=["coding"], asked="Other.", answer="x", tools=[],
                              files=["other.py"], checks=[], outcome="done", step=3, goal="An older plan"))
        c._handle_work_on_step("do step 3")
        self.assertEqual(c.requests[0][1]["files"], ["cutlist.py"])


class CheckedBeforeDone(unittest.TestCase):
    """Workbench W4: a step is ticked off only once it's checked, and the plan says how."""

    def chat(self, turn, approve_tests=True):
        c = Working.chat(Working())
        for n in (1, 2):
            plan.set_status(plan.load(c.project_manager.active_workspace), n, "done")
        ws = c.project_manager.active_workspace

        def respond(text, **k):
            for name, content in turn.get("write", {}).items():
                (ws / name).parent.mkdir(parents=True, exist_ok=True)
                (ws / name).write_text(content)
            c._last_work_outcome = "done"
            c._last_work_turn = {"files": list(turn.get("write", {})) + turn.get("files", []),
                                 "checks": turn.get("checks", []), "tools": turn.get("tools", [])}
        c.respond = respond
        c.check_asked = []
        c._project_check_approved = lambda kind: (c.check_asked.append(kind), approve_tests)[1]
        return c

    def line(self, c, n=3):
        return next(line for line in plan.path_for(c.project_manager.active_workspace).read_text().splitlines()
                    if line.startswith(f"{n}. "))

    def test_the_brains_own_tests(self):
        c = self.chat({"write": {"cutlist.py": "x = 1\n"}, "checks": [{"kind": "pytest", "passed": True}]})
        c._handle_work_on_step("work on the next step")
        self.assertEqual(self.line(c), "3. [x] Write the cut list script - Coding (checked: pytest passed)")
        self.assertIn("Step 3 is done, and the pytest check passed. Next is step 4, Write the tests, for Coding.", c.said)
        self.assertEqual(c.check_asked, [])  # nothing run twice

    def test_a_failed_check_keeps_it_open(self):
        c = self.chat({"write": {"cutlist.py": "x = 1\n"}, "checks": [{"kind": "pytest", "passed": False}]})
        c._handle_work_on_step("work on the next step")
        self.assertTrue(self.line(c).startswith("3. [~]"))
        self.assertIn("The pytest check failed, so step 3 stays open. Say work on the next step to try again.", c.said)

    def test_python_with_no_tests_is_compiled(self):
        c = self.chat({"write": {"cutlist.py": "print('cut list')\n"}})
        c._handle_work_on_step("work on the next step")
        self.assertEqual(c.check_asked, ["python-compile"])  # compiling runs nothing (and asks nothing, as before)
        self.assertEqual(self.line(c), "3. [x] Write the cut list script - Coding (checked: python-compile passed)")
        logged = worklog.WorkLog(c.project_manager.project_dir()).recent()[-1]
        self.assertEqual((logged["asked"], logged["checks"], logged["step"]),
                         ("Check step 3.", [{"kind": "python-compile", "passed": True}], 3))
        c = self.chat({"write": {"broken.py": "def (:\n"}})
        c._handle_work_on_step("work on the next step")
        self.assertTrue(self.line(c).startswith("3. [~]"))

    def test_tests_that_run_code_still_ask(self):
        c = self.chat({"write": {"cutlist.py": "x = 1\n", "test_cutlist.py": "def test_x():\n    pass\n"}},
                      approve_tests=False)
        with mock.patch("importlib.util.find_spec", return_value=object()):
            c._handle_work_on_step("work on the next step")
        self.assertEqual(c.check_asked, ["pytest"])
        self.assertIn("Okay, I didn't run them. Say mark step 3 done if it's finished.", c.said)
        self.assertTrue(self.line(c).startswith("3. [~]"))

    def test_a_saved_part_has_passed_its_checks(self):
        c = self.chat({"files": ["parts/bracket.stl"], "tools": [{"name": "make_cad_part", "ok": True}]})
        plan.set_status(plan.load(c.project_manager.active_workspace), 2, "todo")
        c._handle_work_on_step("do step 2")
        self.assertEqual(self.line(c, 2), "2. [x] Design the bracket - Engineering (checked: part checks passed)")
        self.assertIn("Step 2 is done, and the part checks passed.", " ".join(c.said))

    def test_python_caches_stay_out_of_snapshots(self):
        pm = manager(Path(tempfile.mkdtemp()))
        pm.create_project("Garage Shelf")
        if not pm.git_available():
            self.skipTest("git isn't installed")
        ws = pm.active_workspace
        (ws / "cutlist.py").write_text("x = 1\n")
        self.assertTrue(pm.run_project_check("python-compile").startswith("exit=0"))
        self.assertTrue(list(ws.rglob("*.pyc")))
        pm.snapshot("Bemo: test")
        pm.ensure_git()  # twice: written once
        tracked = pm._git(pm.active_slug, "ls-files").stdout.split()
        self.assertIn("cutlist.py", tracked)
        self.assertFalse([f for f in tracked if f.endswith(".pyc")])
        self.assertEqual((ws / ".git" / "info" / "exclude").read_text().count("__pycache__/"), 1)

    def test_an_answer_waits_for_the_owner(self):
        c = self.chat({})
        c._handle_work_on_step("work on the next step")
        self.assertIn("Say mark step 3 done when it's finished.", c.said)
        self.assertTrue(self.line(c).startswith("3. [~]"))


class TheStepsTurn(unittest.TestCase):
    def test_logged_with_its_step(self):
        c = Chat.__new__(Chat)
        c.project_manager = manager(Path(tempfile.mkdtemp()))
        c.project_manager.create_project("Garage Shelf")
        c.active_profile_name = "coding"
        c._turn_cancelled = lambda: False
        c._plan_step = {"number": 3, "text": "Write the cut list script", "goal": "Build a garage shelf", "files": []}
        c._start_work_log()
        c._finish_work_log("Work on step 3 of the plan: Write the cut list script.", "Done, cutlist.py.")
        for thread in threading.enumerate():
            if thread.name == "bemo-worklog":
                thread.join(5)
        got = worklog.WorkLog(c.project_manager.project_dir()).recent()[0]
        self.assertEqual((got["step"], got["goal"]), (3, "Build a garage shelf"))
        self.assertEqual(c._last_work_outcome, "done")

    def test_the_brain_gets_the_step_after_the_history(self):
        messages = method_source('_ollama_messages', source=SOURCE)
        self.assertIn('f"You\'re doing step {step[\'number\']} of this project\'s plan: {step[\'text\']}. Do this step only. "',
                      messages)
        self.assertLess(messages.index('step = getattr(self, "_plan_step", None)'),
                        messages.index('"content": "TURN-SPECIFIC CONTEXT (not policy):'))

    def test_the_plan_chose_the_brain(self):
        respond = method_source('respond', source=SOURCE)
        self.assertIn('if route_hops == 0 and not getattr(self, "_plan_step", None) and not keep_going_turn else None', respond)
        back = method_source('_return_to_main_after_specialist', source=SOURCE)
        self.assertLess(back.index('if getattr(self, "_plan_step", None):'), back.index("self._switch_profile(main"))
        switch = method_source('_switch_profile', source=SOURCE)
        self.assertLess(switch.index("if plan_approved:"), switch.index("elif ask or profile_name != config.MAIN_MODEL_PROFILE:"))
        c = Chat.__new__(Chat)
        c.active_profile_name = config.MAIN_MODEL_PROFILE
        c._plan_step = {"number": 1}
        self.assertTrue(c._project_context_wanted("Measure the wall space."))  # a step is about the project

    def test_keeping_a_plan_is_its_yes(self):
        c = Working.chat(Working(), approved=False)
        os.remove(plan.path_for(c.project_manager.active_workspace))
        c._keep_alive = lambda: "5m"
        c._ollama_options = lambda **k: {}
        c._response_content = lambda response: response["message"]["content"]
        draft = {"message": {"content": "1. Measure the wall | Main\n2. Design the bracket | Engineering"}}
        with mock.patch("systems.chat.ollama.chat", return_value=draft):
            c._handle_make_plan("make a plan for building a garage shelf")
        self.assertIn("Should I keep it, and switch brains for its steps without asking each time? Say Hey BMO, yes",
                      c.asked[0])
        self.assertTrue(plan.approved(c.project_manager.project_dir(), plan.load(c.project_manager.active_workspace)))
        c.asked.clear()
        draft = {"message": {"content": "1. Measure the wall | Main\n2. Buy the wood | Main"}}
        with mock.patch("systems.chat.ollama.chat", return_value=draft):
            c._handle_make_plan("make a plan for a simple shelf")
        self.assertIn("Should I keep it? Say Hey BMO, yes", c.asked[0])


if __name__ == "__main__":
    unittest.main()
