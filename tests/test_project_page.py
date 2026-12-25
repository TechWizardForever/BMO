"""BMO's projects screen (workbench W5; laid out like a chat app, owner's choice 2026-12-08): every project in a sidebar,
the open one's own conversation beside it with the step being worked on above it; "show the plan" swaps in the steps.
A click on a project, or "switch to" and its name or number, opens it, and its last few messages come back for the
brain, as when going back to a chat."""
import os
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
import pygame

import config
from systems import library, plan, project_screen, worklog
from systems.chat import Chat, State
from systems.persistence import MemoryStore
from systems.projects import ProjectManager
from systems.typing_box import Clicked, TypingBox
from chat_source import chat_source, methods_text  # noqa: E402
from windows_skips import full_edition  # noqa: E402

SOURCE = chat_source()
STEPS = [("Measure the wall space", "Main"), ("Design the bracket", "Engineering"), ("Write the cut list script", "Coding"),
         ("Write the tests", "Coding")]
NOW = datetime(2026, 12, 7, 15, 0).astimezone()


def manager(root):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0.0, auto_git=False)


def log_item(hours_ago, **kw):
    return worklog.entry(at=NOW - timedelta(hours=hours_ago), brains=kw.pop("brains", ["coding"]), asked="x",
                         answer=kw.pop("answer", "Done."), tools=[], files=kw.pop("files", []),
                         checks=kw.pop("checks", []), outcome=kw.pop("outcome", "done"), **kw)


class WhatItShows(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        plan.write_new(self.ws, "Build a garage shelf", STEPS)
        plan.set_status(plan.load(self.ws), 1, "done")
        plan.set_status(plan.load(self.ws), 2, "done", "checked: part checks passed")
        plan.set_status(plan.load(self.ws), 3, "working")

    def test_the_right_side(self):
        entries = [log_item(30, brains=["normal"], answer="Measure twice. Then cut."),
                   log_item(2, brains=["engineering"], files=["bracket.stl"], checks=[{"kind": "part", "passed": True}],
                            step=2, goal="Build a garage shelf"),
                   log_item(1, files=["cutlist.py", "a.py", "b.py"])]
        talk = [{"role": "user", "content": "work on   the next step"}, {"role": "assistant", "content": "Loading Coding."},
                {"role": "assistant", "content": "  "}]
        shown = project_screen.page("Garage Shelf", "active", (NOW - timedelta(hours=1)).isoformat(), plan.load(self.ws),
                                    entries, ["cutlist.py", "bracket.stl", "PLAN.md", "notes.txt", "a.py", "b.py"], talk,
                                    now=NOW)
        self.assertEqual((shown["name"], shown["status"], shown["worked"]), ("Garage Shelf", "active", "worked on today"))
        self.assertEqual(shown["now"], "Now: step 3 of 4, Write the cut list script (CODE)")
        self.assertEqual(shown["talk"], [{"who": "you", "text": "work on the next step"},
                                         {"who": "bmo", "text": "Loading Coding."}])
        self.assertEqual((shown["goal"], shown["done"], shown["total"]), ("Build a garage shelf", 2, 4))
        self.assertEqual([(s["number"], s["status"], s["brain"]) for s in shown["steps"]],
                         [(1, "done", ""), (2, "done", "ENG"), (3, "working", "CODE"), (4, "todo", "CODE")])
        clock = lambda hours: (NOW - timedelta(hours=hours)).strftime("%I:%M %p").lstrip("0").lower()
        self.assertEqual(shown["work"], [f"today {clock(1)}  Coding changed a.py, b.py +1",
                                         f"today {clock(2)}  step 2: Engineering changed bracket.stl, part passed",
                                         f"yesterday {clock(30)}  Main answered: Measure twice"])
        self.assertEqual(shown["files"], "cutlist.py   bracket.stl   PLAN.md   notes.txt   +2 more")
        self.assertEqual(shown["hint"], "Say: work on the next step, or go back")

    def test_a_long_plan_shows_the_steps_around_the_next_one(self):
        plan.write_new(self.ws, "Big job", [(f"Step {n}", "Main") for n in range(1, 11)])
        for n in range(1, 6):
            plan.set_status(plan.load(self.ws), n, "done")
        shown = project_screen.page("Big", "on hold", None, plan.load(self.ws), [], [], now=NOW)
        self.assertEqual([s["number"] for s in shown["steps"]], [5, 6, 7, 8, 9, 10])
        self.assertEqual(shown["more_steps"], "steps 5-10 of 10")
        self.assertEqual(shown["now"], "Next: step 6 of 10, Step 6")
        self.assertEqual((shown["status"], shown["worked"], shown["files"], shown["talk"]), ("on hold", "", "", []))

    def test_no_plan_or_every_step_done(self):
        shown = project_screen.page("Bike Rack", "done", None, None, [], [], now=NOW)
        self.assertEqual((shown["total"], shown["steps"]), (0, []))
        self.assertEqual(shown["now"], "No plan yet. Say: make a plan for, and your goal.")
        self.assertEqual(shown["hint"], "Say: make a plan for your goal, or go back")
        for n in (3, 4):
            plan.set_status(plan.load(self.ws), n, "done")
        shown = project_screen.page("Shelf", "active", None, plan.load(self.ws), [], [], now=NOW)
        self.assertEqual((shown["now"], shown["hint"]), ("Every step of the plan is done.", "Say: add a step, or go back"))


@full_edition('project mode')
class Saying(unittest.TestCase):
    def chat(self):
        root = Path(tempfile.mkdtemp())
        c = Chat.__new__(Chat)
        c.project_manager = manager(root)
        pm = c.project_manager
        for name in ("Garage Shelf", "Bike Rack"):
            pm.create_project(name)
        pm.close_project()
        plan.write_new(pm._workspace("garage-shelf"), "Build a garage shelf", STEPS)
        (pm._workspace("garage-shelf") / "cutlist.py").write_text("print(1)\n")
        c.memory_store = MemoryStore(root / "memory.db")
        c.session_id = c.memory_store.start_session()
        c.library_view = library.LibraryView()
        c.active_profile_name = "normal"
        c.state = State.READY
        c.note_user_activity = lambda: None
        c.said, c.archived = [], []
        c._say_local = lambda command, text: c.said.append(text) or c.archived.append(command) or True
        c.speak = c.said.append
        c._archive_local_exchange = lambda *a, **k: None
        c._music_playing = lambda: False
        c.chat_history, c.chat_history_ids = [], []
        return c

    def screen(self, c):
        snap = c.library_view.snapshot()
        return snap and (snap["kind"], snap["extra"]["slug"], snap["extra"]["mode"])

    def talk(self, c, slug, *messages):
        for role, words in messages:
            c.memory_store.add_message(session_id=c.session_id, role=role, content=words, project_slug=slug,
                                       model_profile="normal", model_name="x")

    def test_show_this_project(self):
        c = self.chat()
        self.assertTrue(c._handle_project_page("show this project"))
        self.assertEqual(c.said, ["No project is open. Say open project, and its name, or show my projects."])
        self.assertIsNone(c.library_view.snapshot())
        c.project_manager.open_project("Garage Shelf")
        for said in ("Show this project.", "show me the project", "pull up the project page", "what's in this project",
                     "show me this projects", "look at the project", "show the conversation", "show me our chat"):
            c.said.clear()
            c.library_view.close()
            self.assertTrue(c._handle_project_page(said), said)
            self.assertEqual(self.screen(c), ("projects", "garage-shelf", "talk"), said)
            self.assertEqual(c.said, ["Here's Garage Shelf. Next is step 1, Measure the wall space."], said)
        page = c.library_view.snapshot()["extra"]["page"]
        self.assertEqual((page["files"], page["now"]), ("cutlist.py   PLAN.md", "Next: step 1 of 4, Measure the wall space"))
        self.assertEqual(sorted(t["key"] for t in c.library_view.snapshot()["tiles"]), ["bike-rack", "garage-shelf"])

    def test_the_plan_and_back(self):
        c = self.chat()
        c.project_manager.open_project("Garage Shelf")
        for said in ("show the plan", "let me see the plan", "show the steps", "show me this project's plan"):
            c.library_view.close()
            self.assertTrue(c._handle_project_page(said), said)
            self.assertEqual(self.screen(c), ("projects", "garage-shelf", "plan"), said)
        self.assertTrue(c._handle_library_command("go back"))
        self.assertEqual(self.screen(c)[2], "talk")
        c._handle_project_page("show the plan")
        self.assertFalse(c._bare_library_command("back to the conversation"))  # said: "Hey BMO" first (2026-12-10)
        self.assertTrue(c._handle_library_command("back to the conversation"))
        self.assertEqual(self.screen(c)[2], "talk")
        self.assertFalse(c._screen_back(c.library_view, "go back"))  # the conversation: nothing to go back to

    def test_by_name_switches_to_it(self):
        c = self.chat()
        c.project_manager.open_project("Garage Shelf")
        for said in ("show project bike rack", "show me the bike rack project", "pull up Bike Rack project"):
            c.said.clear()
            c.project_manager.open_project("Garage Shelf")
            self.assertTrue(c._handle_project_page(said), said)
            self.assertEqual(self.screen(c), ("projects", "bike-rack", "talk"), said)
            self.assertEqual(c.project_manager.active_slug, "bike-rack")
            self.assertEqual(c.said, ["Opened Bike Rack."], said)

    def test_not_about_the_screen(self):
        c = self.chat()
        c.project_manager.open_project("Garage Shelf")
        for said in ("show my projects", "show the projects", "show the project files", "show me how to start a project",
                     "show me the movies", "what's the plan", "show project robot arm"):
            self.assertFalse(c._handle_project_page(said), said)
        self.assertEqual(c.said, [])

    def test_switching_by_voice_while_its_up(self):
        c = self.chat()
        self.assertFalse(c._handle_project_switch("switch to bike rack"))  # not up: as before
        c._open_project_list("show my projects")
        self.assertEqual(self.screen(c), ("projects", None, "talk"))
        first, second = [item.key for item in c.library_view.items]
        for said, slug in (("switch to bike rack", "bike-rack"), ("go to Garage Shelf.", "garage-shelf"),
                           ("let's work on bike rack", "bike-rack"), ("switch to the garage shelf project", "garage-shelf"),
                           ("switch to number 2", second), ("previous project", first), ("next project", second)):
            c.said.clear()
            self.assertTrue(c._handle_library_command(said), said)
            self.assertEqual((c.project_manager.active_slug, self.screen(c)[1]), (slug, slug), said)
        self.assertEqual([item.key for item in c.library_view.items], [first, second])  # the rows stayed put
        self.assertTrue(c._handle_library_command("next project"))
        self.assertEqual(c.said[-1], "That's the last one.")
        self.assertFalse(c._bare_library_command("switch to garage shelf"))  # said: "Hey BMO" first (2026-12-10)
        self.assertTrue(c._handle_library_command("switch to garage shelf"))
        self.assertEqual(c.project_manager.active_slug, "garage-shelf")
        for said in ("switch to coding", "open the door", "go to the next step"):
            self.assertFalse(c._handle_project_switch(said), said)  # brains and everything else go on as before

    def test_open_number_on_the_list(self):
        c = self.chat()
        c._open_project_list("show my projects")
        second = c.library_view.items[1]
        c.said.clear()
        self.assertTrue(c._library_action("open number 2", "play", 2))
        self.assertEqual((c.project_manager.active_slug, self.screen(c)), (second.key, ("projects", second.key, "talk")))
        self.assertEqual(c.said, [f"Opened {second.title}."])

    def test_a_click_opens_it_without_being_kept_as_something_said(self):
        c = self.chat()
        c._open_project_list("show my projects")
        c.archived.clear()
        c.submit_click("bike-rack")
        clicked = c._take_typed()
        self.assertIsInstance(clicked, Clicked)
        self.assertEqual(clicked.slug, "bike-rack")
        c._open_clicked(clicked)
        self.assertEqual((c.project_manager.active_slug, self.screen(c)[1]), ("bike-rack", "bike-rack"))
        self.assertEqual((c.said[-1], c.archived), ("Opened Bike Rack.", []))
        run = methods_text('run', '_heard_announcement', '_weak_wake_request', source=SOURCE)
        self.assertLess(run.index("if isinstance(prompt, Clicked):"), run.index("typed = isinstance(prompt, Typed)"))

    def test_each_project_gets_its_own_talk_back(self):
        c = self.chat()
        self.talk(c, "garage-shelf", ("user", "how deep should it be"), ("assistant", "About 12 inches."))
        self.talk(c, None, ("user", "what time is it"), ("assistant", "Three o'clock."))  # not about a project
        self.talk(c, "bike-rack", ("assistant", "Hello."), ("user", "two bikes"), ("assistant", "Got it."))
        c._open_project_list("show my projects")
        c._handle_library_command("switch to garage shelf")
        self.assertEqual(c.chat_history, [{"role": "user", "content": "how deep should it be"},
                                          {"role": "assistant", "content": "About 12 inches."}])
        self.assertEqual(len(c.chat_history_ids), 2)
        self.assertEqual(c.library_view.snapshot()["extra"]["page"]["talk"][-1], {"who": "bmo", "text": "About 12 inches."})
        c._handle_library_command("switch to bike rack")
        self.assertEqual([m["content"] for m in c.chat_history], ["two bikes", "Got it."])  # starts with something said
        c._handle_project_command("close project")
        self.assertEqual(c.chat_history, [])
        dispatch = SOURCE[SOURCE.index("        project_before = self.project_manager.active_slug"):]
        self.assertLess(dispatch.index("self._follow_project()"), dispatch.index("if handled:"))

    def test_only_the_newest_that_fit_come_back(self):
        c = self.chat()
        room = 2400
        with mock.patch.object(config, "PROJECT_TALK_RESTORE_CHARS", room):
            self.talk(c, "garage-shelf", ("user", "old question"), ("assistant", "x" * (room - 20)),
                      ("user", "new question"), ("assistant", "short answer"))
            c.project_manager.open_project("Garage Shelf")
            c._project_changed()
        self.assertEqual([m["content"] for m in c.chat_history], ["new question", "short answer"])
        if config.ENGINE_READY:
            # 2026-12-10: everything since the notes, so the chat is the one the brain held when it closed and the
            # engine's saved copy fits; kept to a few messages, a project lost most of its recent talk.
            self.assertGreaterEqual(config.PROJECT_TALK_RESTORE_CHARS, config.PROJECT_CHAT_CHAR_BUDGET)
            self.assertEqual(config.PROJECT_TALK_RESTORE_MESSAGES, config.PROJECT_MAX_MESSAGES)
        else:
            self.assertLessEqual(config.PROJECT_TALK_RESTORE_CHARS, 3000)  # on Ollama every 1,000 is ~0.7 s here

    def test_it_keeps_up(self):
        c = self.chat()
        c.project_manager.open_project("Garage Shelf")
        c._confirm_by_voice = lambda *a, **k: True
        c._handle_project_page("show this project")
        self.assertTrue(c._handle_plan_command("mark step one done"))
        self.assertEqual(c.library_view.snapshot()["extra"]["page"]["done"], 1)
        self.talk(c, "garage-shelf", ("user", "is it level"))
        c._refresh_project_page()
        self.assertEqual(c.library_view.snapshot()["extra"]["page"]["talk"][-1]["text"], "is it level")
        record = methods_text('_record_message', source=SOURCE)
        self.assertIn("if project_slug:\n                self._refresh_project_page()", record)
        c._handle_project_command("close project")
        snap = c.library_view.snapshot()
        self.assertEqual((snap["extra"]["slug"], snap["extra"]["page"]), (None, None))  # the screen stays, none picked


class Drawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()

    @classmethod
    def tearDownClass(cls):
        pygame.key.set_repeat()
        pygame.quit()

    def renderer(self, size, extra, projects=3):
        from systems.render import FaceRenderer
        view = library.LibraryView()
        rows = [{"name": f"Project With A Long Name {n}", "slug": f"p{n}", "status": "on hold" if n == 2 else "active",
                 "last_worked_at": (NOW - timedelta(days=n)).isoformat()} for n in range(projects)]
        view.open("projects", library.project_items(rows), grid=False, extra=extra)
        status = {"idle_seconds": 0.0, "model_switch_generation": 0, "model_switch_active": False, "indicator": "ready",
                  "display_mode": "face", "library": view.snapshot()}
        chat = types.SimpleNamespace(state=State.READY, count=0.0, xf_list=[], yf_list=[], rms_list=[],
                                     typed_waiting=lambda: 0, visual_status=lambda: dict(status),
                                     managed_display_active=lambda: False)
        app = types.SimpleNamespace(SCREEN_WIDTH=size[0], SCREEN_HEIGHT=size[1], chat=chat, present=lambda: None,
                                    _screen=pygame.display.set_mode(size), typing_box=TypingBox(len))
        return FaceRenderer(app), app

    def page(self):
        ws = Path(tempfile.mkdtemp())
        plan.write_new(ws, "Build a garage shelf with a very long goal that will not fit on one line of the screen",
                       [(f"A long step number {n} with many words that go past the edge", "Engineering") for n in range(9)])
        talk = [{"role": "user" if n % 2 else "assistant", "content": f"message {n} " + "with words " * 12} for n in range(14)]
        return project_screen.page("A Project With A Rather Long Name Indeed", "on hold", NOW.isoformat(),
                                   plan.load(ws), [log_item(1, files=[f"f{n}.py" for n in range(9)])],
                                   [f"file{n}.py" for n in range(9)], talk, now=NOW)

    def test_every_way_it_can_look(self):
        shown = self.page()
        for size in ((640, 480), (1024, 768)):
            for extra in ({"slug": "p1", "mode": "talk", "page": shown}, {"slug": "p1", "mode": "plan", "page": shown},
                          {"slug": None, "mode": "talk", "page": None}):
                r, app = self.renderer(size, extra, projects=14)
                r.render()
                actions = [action for _rect, action in r._click_targets]
                self.assertIn(("open", "p1"), actions, (size, extra["mode"]))
                # The open project's name renames it; in the sidebar a double-click does (app.py).
                self.assertEqual(("project_action", "rename", "p1") in actions, extra["slug"] == "p1")
                self.assertIn(("new",), actions)
                self.assertEqual(("type",) in actions, extra["mode"] == "talk" and extra["page"] is not None)
                self.assertEqual(("project_action", "open_file", "p1") in actions,
                                 extra["mode"] == "talk" and extra["page"] is not None)
                for rect, _action in r._click_targets:
                    self.assertTrue(app._screen.get_rect().contains(rect), (size, rect))
            r, app = self.renderer(size, {"slug": "p1", "mode": "talk", "page": shown})
            app.typing_box._insert("hello")
            app.typing_box.show()
            r.render()
            typing = r._typing_frame["rect"]
            attach = next(rect for rect, action in r._click_targets
                          if action == ("project_action", "open_file", "p1"))
            self.assertEqual((typing.left, typing.right), project_screen.typing_span(*size))
            self.assertLess(typing.right, attach.left)
            self.assertNotIn(("type",), [a for _r, a in r._click_targets])
        r, app = self.renderer((1024, 768), {"slug": None, "mode": "talk", "page": None}, projects=0)
        r.render()  # no projects at all

    def test_clicks_land_where_they_were_drawn(self):
        r, app = self.renderer((1024, 768), {"slug": "p0", "mode": "talk", "page": self.page()})
        r.render()
        row = next(rect for rect, action in r._click_targets if action == ("open", "p1"))
        self.assertEqual(r.click_target(row.center), ("open", "p1"))
        self.assertIsNone(r.click_target((1000, 5)))

    def test_the_window_passes_clicks_on(self):
        import app as app_module
        a = app_module.App.__new__(app_module.App)
        a._pointer, a._running, a._key_repeat_on, a.fullscreen = None, True, False, False
        a.viewport_rect = pygame.Rect(10, 20, 1000, 700)
        clicked, seen, actions = [], [], []
        targets = {(90, 80): ("open", "bike-rack"), (90, 680): ("new",), (500, 680): ("type",),
                   (600, 680): ("project_action", "open_file", "bike-rack")}
        a.face_renderer = types.SimpleNamespace(click_target=lambda pos: targets.get(pos), game_keys=lambda: (),
                                                handle_event=seen.append)
        a.chat = types.SimpleNamespace(state=State.READY, note_user_activity=lambda: None, setup_view=None,
                                       typing_locked=lambda: False,
                                       library_view=None, submit_click=clicked.append,
                                       submit_project_action=lambda *action: actions.append(action))
        a.typing_box = TypingBox(len)
        pygame.display.set_mode((64, 48))
        click = lambda x, y: a.on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(x, y)))
        click(100, 100)
        self.assertEqual(clicked, ["bike-rack"])
        click(100, 700)
        self.assertEqual((a.typing_box.visible, a.typing_box.text), (True, "create project "))
        a.typing_box.hide()
        click(510, 700)
        self.assertTrue(a.typing_box.visible)
        click(610, 700)
        self.assertEqual(actions, [("open_file", "bike-rack")])
        self.assertEqual(seen, [])  # the brain-swap game didn't jump
        click(300, 300)  # nothing there
        self.assertEqual(len(seen), 1)
        # A double-click on a project renames it (the owner's call 2026-12-12); two slow clicks just open it.
        a._last_open_click = (None, 0.0)
        with mock.patch.object(app_module.time, "monotonic", side_effect=[50.0, 50.3, 60.0, 61.0]):
            click(100, 100)
            click(100, 100)
            self.assertEqual(actions[-1], ("rename", "bike-rack"))
            click(100, 100)
            click(100, 100)
        self.assertEqual(actions.count(("rename", "bike-rack")), 1)
        self.assertEqual(clicked, ["bike-rack"] * 4)
        targets[(40, 40)] = ("sidebar", True)
        with mock.patch.object(project_screen, "set_folded") as fold:
            click(50, 60)
        fold.assert_called_once_with(True)

    def test_long_names_wrap_and_the_list_scrolls(self):
        # The owner's call 2026-12-12: names wrap to three lines, and a list that doesn't fit scrolls (pages of ten
        # cut them short). Only the rows in sight take a click.
        r, app = self.renderer((640, 480), {"slug": "p1", "mode": "talk", "page": self.page()}, projects=10)
        r.render()
        rows = [(rect, action[1]) for rect, action in r._click_targets if action[0] == "open"]
        area = r._side_view["area"]
        self.assertGreater(r._side_view["most"], 0)  # more than fits
        self.assertIn(("side_bar",), [action for _rect, action in r._click_targets])
        self.assertTrue(all(area.contains(rect) for rect, _key in rows))
        line = r._side_view["line"]
        self.assertEqual(rows[0][1], "p0")
        self.assertGreaterEqual(rows[0][0].height, 3 * line)  # "Project With A Long Name 0" on three lines here
        self.assertLess(rows[0][0].height, 4 * line + line)  # never a fourth
        self.assertTrue(project_screen.scroll_side(r, notches=-100))  # the wheel, down
        r.render()
        keys = [action[1] for _rect, action in r._click_targets if action[0] == "open"]
        self.assertEqual(keys[-1], "p9")
        self.assertNotIn("p0", keys)
        project_screen.drag_side(r, area.top)  # the bar, to the top
        r.render()
        self.assertEqual([action[1] for _rect, action in r._click_targets if action[0] == "open"][0], "p0")
        project_screen.request_side_scroll(1)  # "Hey BMO, scroll down"
        r.render()
        self.assertGreater(r.side_scroll, 0)
        project_screen.request_side_scroll(-10**6)
        r.render()
        self.assertEqual(r.side_scroll, 0)
        r, app = self.renderer((1920, 1080), {"slug": "p1", "mode": "talk", "page": self.page()}, projects=2)
        r.render()
        self.assertEqual(r._side_view["most"], 0)  # all in sight: no bar
        self.assertNotIn(("side_bar",), [action for _rect, action in r._click_targets])

    def test_the_project_list_folds_away_for_more_chat_room(self):
        # The owner's call 2026-12-12: on a CRT the chat needs the room; the choice is kept from one run to the next.
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(setattr, project_screen, "_folded", False)
        with mock.patch.object(project_screen, "_fold_file", lambda: folder / "display" / "workbench.json"):
            project_screen._folded = None
            self.assertFalse(project_screen.folded())  # nothing saved yet: open
            for size in ((640, 480), (1920, 1080)):
                open_side, open_right = project_screen.sides(*size)
                r, app = self.renderer(size, {"slug": "p1", "mode": "talk", "page": self.page()})
                r.render()
                fold = next(rect for rect, action in r._click_targets if action == ("sidebar", True))
                self.assertTrue(open_side.contains(fold))
                project_screen.set_folded(True)
                side, right = project_screen.sides(*size)
                self.assertLess(side.width, open_side.width // 3)
                self.assertGreater(right.width, open_right.width)
                self.assertGreater(project_screen.typing_span(*size)[1] - project_screen.typing_span(*size)[0],
                                   open_right.width - 200)
                r.render()
                actions = [action for _rect, action in r._click_targets]
                self.assertIn(("sidebar", False), actions)
                self.assertFalse(any(action[0] == "open" for action in actions))  # no rows under the strip
                self.assertIn(("project_action", "rename", "p1"), actions)  # the rest is all there
                for rect, _action in r._click_targets:
                    self.assertTrue(app._screen.get_rect().contains(rect), (size, rect))
                project_screen._folded = None
                self.assertTrue(project_screen.folded())  # read back from the file
                project_screen.set_folded(False)

    def test_rename_is_the_name_not_a_button(self):
        # 2026-12-12: "Rename…" on every sidebar row crowded the names, and the pixel font drew "…" as "_".
        r, app = self.renderer((1024, 768), {"slug": "p1", "mode": "talk", "page": self.page()}, projects=3)
        r.render()
        renames = [rect for rect, action in r._click_targets if action == ("project_action", "rename", "p1")]
        self.assertEqual(len(renames), 1)  # the name at the top
        self.assertLess(renames[0].top, 80)
        source = (ROOT / "systems" / "project_screen.py").read_text()
        self.assertNotIn('"Rename…"', source)
        self.assertNotIn('…", "', source)

    def test_delete_shows_on_the_row_under_the_pointer(self):
        # 2026-12-13: the owner wanted to delete a project with a click, without typing or saying it.
        for size in ((640, 480), (1024, 768)):
            r, app = self.renderer(size, {"slug": "p1", "mode": "talk", "page": self.page()}, projects=3)
            r.render()
            self.assertFalse(any(action[1:2] == ("delete",) for _rect, action in r._click_targets))  # not on every row
            rows = {action[1]: rect for rect, action in r._click_targets if action[0] == "open"}
            for slug in ("p0", "p1"):  # the open one too
                r.pointer = rows[slug].center
                r.render()
                deletes = [rect for rect, action in r._click_targets if action == ("project_action", "delete", slug)]
                self.assertEqual(len(deletes), 1, (size, slug))
                self.assertTrue(rows[slug].contains(deletes[0]), (size, slug))
                self.assertEqual(r.click_target(deletes[0].center), ("project_action", "delete", slug))
                self.assertEqual(r.click_target(rows[slug].topleft), ("open", slug))  # the rest of the row opens it
                self.assertEqual(sum(action[1:2] == ("delete",) for _rect, action in r._click_targets), 1)

    def test_the_window_keeps_the_pointer_for_it(self):
        import app as app_module
        a = app_module.App.__new__(app_module.App)
        a._pointer, a.chat = None, None
        a.viewport_rect = pygame.Rect(40, 20, 640, 480)
        a.face_renderer = types.SimpleNamespace(pointer=None, game_keys=lambda: (), handle_event=lambda e: None)
        a.on_event(pygame.event.Event(pygame.MOUSEMOTION, pos=(100, 70), rel=(1, 1), buttons=(0, 0, 0)))
        self.assertEqual(a.face_renderer.pointer, (60, 50))  # where BMO draws, not the window
        a.on_event(pygame.event.Event(pygame.WINDOWLEAVE))
        self.assertIsNone(a.face_renderer.pointer)


if __name__ == "__main__":
    unittest.main()
