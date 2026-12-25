"""Project mode (2026-12-09, after the owner's first live try of the projects screen): more ways in ("project mode",
"open workbench"), a brain toggle (Auto: BMO switches as the work needs, without asking; Manual: the owner picks from
the brain menu), every message on the screen in the project's chat, a status line with a little BMO above the input,
Esc leaving the screen instead of closing BMO, and a new project never getting a deleted one's talk."""
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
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
from systems import library, project_screen
from systems.chat import Chat, State
from systems.context_policy import authorize_route
from systems.interface import InterfaceSettings
from systems.persistence import MemoryStore
from systems.projects import ProjectManager
from systems.routing import parse_route_signal
from systems.typing_box import BrainPicked, TypingBox
from chat_source import chat_source, method_source  # noqa: E402
from windows_skips import full_edition  # noqa: E402

SOURCE = chat_source()
CHOICES = [{"key": "normal", "name": "Main"}, {"key": "coding", "name": "Coding"},
           {"key": "engineering", "name": "Engineering"}, {"key": "deep-vision", "name": "Vision"},
           {"key": "emergency", "name": "Emergency"}]


def chat():
    root = Path(tempfile.mkdtemp())
    c = Chat.__new__(Chat)
    c.project_manager = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                                       exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                       retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=False)
    c.memory_store = MemoryStore(root / "memory.db")
    c.session_id = c.memory_store.start_session()
    c.interface_settings = InterfaceSettings(root / "interface.json")
    c.library_view = library.LibraryView()
    c.active_profile_name = "normal"
    c.state = State.READY
    c._visual_lock = threading.RLock()
    c._live_user_text = c._live_assistant_text = ""
    c.note_user_activity = lambda: None
    c.said = []
    c._say_local = lambda command, text: c.said.append(text) or True
    c.speak = c.said.append
    c._archive_local_exchange = lambda *a, **k: None
    c._music_playing = lambda: False
    c._installed_ollama_models = lambda: ["qwen3-main:30b", "qwen3-coder:30b"]
    c.chat_history, c.chat_history_ids = [], []
    return c


class OldTalk(unittest.TestCase):
    def test_a_new_project_doesnt_get_a_deleted_ones_talk(self):
        # Live 2026-12-09: a new "test" project got six messages from November's deleted "test".
        c = chat()
        for role, words in (("user", "old question"), ("assistant", "old answer")):
            c.memory_store.add_message(session_id=c.session_id, role=role, content=words, project_slug="test",
                                       model_profile="normal", model_name="x")
        with c.memory_store._lock, c.memory_store._conn:
            c.memory_store._conn.execute("UPDATE messages SET created_at = '2026-11-03T23:57:19+00:00'")
        self.assertEqual(len(c.memory_store.load_project_recent("test", 8)), 2)
        c.project_manager.create_project("Test")
        c._project_changed()
        self.assertEqual(c.chat_history, [])
        self.assertEqual(c._project_page("test")["talk"], [])
        c.memory_store.add_message(session_id=c.session_id, role="user", content="new question", project_slug="test",
                                   model_profile="normal", model_name="x")
        self.assertEqual([m["text"] for m in c._project_page("test")["talk"]], ["new question"])


@full_edition('project mode')
class InProjectMode(unittest.TestCase):
    def setUp(self):
        self.c = chat()
        self.c.project_manager.create_project("Garage Shelf")
        self.c._open_project_list("project mode")

    def test_opening_it_says_so_and_it_stays_open(self):
        self.assertEqual(self.c.said[-1], "Project mode, on Garage Shelf.")
        self.assertEqual(self.c.library_view._idle_close, math.inf)  # it closed itself after 5 minutes before
        self.assertTrue(self.c._project_mode())

    def test_everything_said_goes_in_the_projects_chat(self):
        c = self.c
        self.assertEqual(c._project_for_message("user", "what's the capital of Australia?"), "garage-shelf")
        self.assertEqual(c._project_for_message("assistant", "Canberra."), "garage-shelf")
        c.library_view.close()
        self.assertIsNone(c._project_for_message("user", "what's the capital of Australia?"))  # as before off it

    def test_what_was_said_shows_once(self):
        # 2026-12-09: a message kept differently from how it was heard (two requests in one breath, or files with it)
        # showed twice: the live copy stayed.
        c = self.c
        c._display_log = []
        c.session_id = c.memory_store.start_session()
        c._set_live_user_text("what time is it and what's the weather")
        c._record_message("user", "what time is it")
        self.assertEqual(c._live_user_text, "")

    def test_esc_leaves_the_plan_then_the_screen(self):
        c = self.c
        c.library_view.update_extra(c.library_view.generation, mode="plan")
        self.assertTrue(c.leave_project_mode())
        self.assertEqual(c.library_view.extra["mode"], "talk")
        self.assertTrue(c.leave_project_mode())
        # 2026-12-10: on BMO's own thread, as "chat mode", which closes the project too (the owner's call).
        self.assertEqual(str(c._take_typed()), "chat mode")
        c._library_action("chat mode", "close")
        self.assertFalse(c.library_view.active)
        self.assertIsNone(c.project_manager.active_slug)
        self.assertEqual(c.chat_history, [])  # the face starts its own chat; the project's is kept for next time
        self.assertFalse(c.leave_project_mode())  # not up: Esc closes BMO, as before

    def test_a_stray_never_mind_doesnt_close_it(self):
        c = self.c
        for said in ("never mind", "that's it", "done", "chat mode"):  # 2026-12-10: said, it always needs "Hey BMO"
            self.assertFalse(c._bare_library_command(said), said)
            self.assertTrue(c.library_view.active, said)

    def test_brains_by_voice(self):
        c = self.c
        for said, mode in (("manual brains", "manual"), ("brains on auto", "auto"), ("set the brains to manual", "manual"),
                           ("auto brain switching", "auto"), ("let me pick the brains", "manual"),
                           ("pick the brains for me", "auto"), ("brain's on manual.", "manual")):
            self.assertTrue(c._handle_brains_mode(said), said)
            self.assertEqual(c.interface_settings.project_brains, mode, said)
        self.assertEqual(c.said[-1], "Brains on Manual. I'll stay on the Main brain until you pick another.")
        c.library_view.close()
        self.assertFalse(c._handle_brains_mode("auto brains"))  # outside project mode every switch still asks
        self.assertFalse(c._handle_brains_mode("switch to coding"))

    def test_voice_on_or_off(self):
        # The owner's request (2026-12-09): answers always in the chat as text, said out loud only when voice is on.
        c = self.c
        self.assertTrue(c.interface_settings.project_voice)  # on unless turned off
        self.assertTrue(c._voice_on())
        for said, on in (("voice off", False), ("turn on your voice", True), ("Turn your voice off.", False),
                         ("voice on", True), ("text only", False), ("speak out loud", True), ("mute your voice", False),
                         ("unmute yourself", True), ("voice of", False), ("boys on", True),
                         ("stop talking out loud", False), ("read your answers out loud again", True),
                         ("answer in text only", False)):
            self.assertTrue(c._handle_project_voice(said), said)
            self.assertEqual(c.interface_settings.project_voice, on, said)
            self.assertEqual(c._voice_on(), on, said)
            self.assertEqual(c._project_mode_status({"model_switch_active": False}, 1.0)["voice"], on, said)
        self.assertEqual(c.said[-1], "Voice off. My answers will just be text in the chat.")
        c._handle_project_voice("voice on")
        self.assertEqual(c.said[-1], "Voice on. I'll say my answers out loud too.")
        c._handle_project_voice("voice off")
        self.assertEqual(c.said[-1], "Voice off. My answers will just be text in the chat.")
        for said in ("mute", "stop talking", "text mode", "turn off the lights", "voice", "unmute"):
            self.assertFalse(c._handle_project_voice(said), said)  # their old jobs
        self.assertFalse(InterfaceSettings(c.interface_settings.path).project_voice)  # kept
        c.library_view.close()
        self.assertTrue(c._voice_on())  # the face always talks
        self.assertFalse(c._handle_project_voice("voice on"))

    def test_every_speech_path_asks_the_voice_toggle(self):
        source = chat_source()
        speak = method_source('speak', source=source)
        self.assertIn("not self._voice_on()", speak)  # speak() alone
        pipeline = source[source.index("class _StreamingSpeechPipeline"):source.index("class Chat")]
        self.assertEqual(pipeline.count("self.chat._voice_on()"), 2)
        self.assertEqual(source.count("interface_settings.tts_enabled"), 3)  # status, loading the voice, the hello

    def test_the_toggle_is_kept(self):
        c = self.c
        c.set_project_brains("manual")
        again = InterfaceSettings(c.interface_settings.path)
        self.assertEqual(again.project_brains, "manual")
        self.assertEqual(again.display_mode, "face")

    def test_a_brain_picked_in_the_menu(self):
        c = self.c
        c._typed = __import__("collections").deque()
        c.submit_brain("coding")
        self.assertEqual(c.interface_settings.project_brains, "manual")  # picking one is Manual
        picked = c._typed.popleft()
        self.assertIsInstance(picked, BrainPicked)
        switched = []
        c._switch_profile = lambda profile, **kw: switched.append((profile, kw)) or (True, "ok")
        c._pick_brain(picked)
        self.assertEqual(switched, [("coding", {"pin": True, "ask": False})])
        c.active_profile_name = "coding"
        c._pick_brain(BrainPicked("coding"))
        self.assertEqual(c.said[-1], f"I'm already using the {config.MODEL_PROFILES['coding']['menu_name']} brain.")

    def test_the_brain_menu_lists_installed_brains(self):
        c = self.c
        self.assertEqual(c._brain_choices(), [{"key": "normal", "name": "Main"}, {"key": "coding", "name": config.MODEL_PROFILES["coding"]["menu_name"]}])
        c._installed_ollama_models = lambda: 1 / 0
        self.assertEqual([b["key"] for b in c._brain_choices()][0], "normal")  # all of them when Ollama can't say

    def test_what_the_brains_are_told(self):
        c = self.c
        c._brain_choice_cache = CHOICES
        auto = c._project_mode_brief("auto")
        self.assertIn('You are the Main brain, one of BMO\'s brains, working with the owner on their project "Garage '
                      'Shelf".', auto)
        self.assertIn("- Main (ROUTE: MAIN): conversation, planning", auto)
        self.assertIn("That's you.", auto.split("\n")[2])
        self.assertIn("- Coding (ROUTE: HEAVY_CODING): writing, changing", auto)
        self.assertIn("- Vision (ROUTE: DEEP_TECHNICAL_VISION)", auto)
        self.assertNotIn("Emergency", auto)  # picked by hand only
        self.assertIn("Brains are on Auto", auto)
        self.assertEqual(auto, c._project_mode_brief("auto"))  # the same words every turn: Ollama reuses them
        manual = c._project_mode_brief("manual")
        self.assertIn("never reply with a ROUTE line", manual)
        self.assertNotIn("Brains are on Auto", manual)

    def test_the_status_line(self):
        c = self.c
        status = {"model_switch_active": False, "indicator": "ready", "library": c.library_view.snapshot()}
        self.assertEqual(c._project_mode_status(status, 10.0)["line"], "Ready")
        c.state = State.THINKING
        first = c._project_mode_status(status, 10.0)
        later = c._project_mode_status(status, 22.0)
        self.assertEqual((first["line"], later["since"], later["busy"]), ("BMO is thinking...", 10.0, True))
        c._live_assistant_text = "Tomatoes"
        self.assertEqual(c._project_mode_status(status, 23.0)["line"], "BMO is writing...")
        c.state = State.TALKING
        self.assertEqual(c._project_mode_status(status, 24.0)["line"], "BMO is talking")
        loading = dict(status, model_switch_active=True, model_switch_to="HEAVY_CODING", model_switch_started=30.0)
        shown = c._project_mode_status(loading, 31.0)
        self.assertEqual((shown["line"], shown["since"]), (f"Loading the {config.MODEL_PROFILES['coding']['menu_name']} brain...", 30.0))
        c.state = State.READY
        self.assertIsNone(c._project_mode_status(status, 40.0)["since"])


class Phrases(unittest.TestCase):
    def test_ways_in(self):
        for said in ("Hey BMO, project mode.", "open workbench", "Open the workbench.", "enter project mode",
                     "project area", "open the project area", "go to project mode", "work bench", "project mood",
                     "switch to project mode", "productivity mode", "put me in work mode", "go to the workbench please",
                     "show my projects", "projects mode", "take me to my workbench", "workbench mode",
                     # Whisper's (live 2026-12-12: "Project Mound." went to the brain as a question).
                     "Project Mound.", "project mold", "project mould", "Project mo.", "projector mode", "project node",
                     "project mowed", "open project moat"):
            self.assertEqual(library.open_request(said), "projects", said)

    def test_not_ways_in(self):
        for said in ("show me the project", "what mode are you in", "work on the next step", "I made a workbench",
                     "switch to coding", "what's the mood", "what is a project mode", "project management",
                     "the project made me happy"):
            self.assertIsNone(library.open_request(said), said)

    def test_ways_out(self):
        for said in ("chat mode", "back to chat mode", "switch to chat mode", "close project mode", "exit the workbench",
                     "leave project mode", "go back to chat", "turn off project mode", "close the workbench",
                     "chat mound", "Chat mold.", "chap mode", "back to chat mood", "close project mound"):
            self.assertEqual(library.command(said), ("close", 0), said)
        for said in ("chat model", "what is chat mode for"):
            self.assertIsNone(library.command(said), said)


class Handoffs(unittest.TestCase):
    def test_a_specialist_hands_on_only_on_auto(self):
        q = "Calculate the shaft torque and bearing load"
        self.assertFalse(authorize_route(q, "ENGINEERING", current_profile="coding")[0])
        self.assertTrue(authorize_route(q, "ENGINEERING", current_profile="coding", project_auto=True)[0])
        self.assertFalse(authorize_route(q, "ENGINEERING", current_profile="coding", project_auto=True, hops=1)[0])
        self.assertFalse(authorize_route("hello", "ENGINEERING", current_profile="coding", project_auto=True)[0])

    def test_back_to_main(self):
        self.assertEqual(parse_route_signal("ROUTE: MAIN"), "MAIN")
        self.assertEqual(config.MODEL_ROUTE_TO_PROFILE["MAIN"], config.MAIN_MODEL_PROFILE)
        self.assertTrue(authorize_route("name it", "MAIN", current_profile="coding", project_auto=True)[0])
        self.assertFalse(authorize_route("name it", "MAIN", current_profile="coding")[0])
        self.assertFalse(authorize_route("name it", "MAIN", current_profile="normal", project_auto=True)[0])

    @full_edition('project mode')
    def test_no_yes_and_no_way_back_in_project_mode(self):
        switch = method_source('_switch_profile', source=SOURCE)
        self.assertLess(switch.index("elif self._project_brains() is not None:"),
                        switch.index("elif ask or profile_name != config.MAIN_MODEL_PROFILE:"))
        c = chat()
        c.project_manager.create_project("Garage Shelf")
        c._open_project_list("project mode")
        c._plan_step = None
        c._switch_profile = lambda *a, **k: self.fail("went back to Main")
        c.active_profile_name = "coding"
        c._return_to_main_after_specialist("coding")  # stays loaded for the next message

    def test_plan_steps_follow_the_toggle(self):
        step = method_source('_handle_work_on_step', source=SOURCE)
        self.assertIn('covered = True if brains == "auto" else self._plan_switches_ok(slug, current)', step)
        self.assertIn('Brains are on Manual, so the', step)
        self.assertIn("stay = stay or self._project_mode()", step)

    def test_every_brain_has_a_menu_name(self):
        for name, profile in config.MODEL_PROFILES.items():
            self.assertTrue(profile.get("menu_name") and profile.get("does"), name)


class Drawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def renderer(self, size, mode, menu=False, plan_view=False, page=None, view_mode=None):
        from systems.render import FaceRenderer
        page = page or project_screen.page("Garage Shelf", "active", None, None, [], [],
                                           [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello!"}])
        view = library.LibraryView()
        view.open("projects", library.project_items([{"name": "Garage Shelf", "slug": "garage-shelf", "active": True}]),
                  grid=False, extra={"slug": "garage-shelf", "mode": view_mode or ("plan" if plan_view else "talk"),
                                     "page": page})
        status = {"idle_seconds": 0.0, "model_switch_generation": 0, "model_switch_active": True, "indicator": "ready",
                  "model_switch_started": 1.0, "display_mode": "face", "library": view.snapshot(), "project_mode": mode}
        chat_ = types.SimpleNamespace(state=State.READY, count=0.0, xf_list=[], yf_list=[], rms_list=[],
                                      typed_waiting=lambda: 0, visual_status=lambda: dict(status),
                                      managed_display_active=lambda: False)
        app = types.SimpleNamespace(SCREEN_WIDTH=size[0], SCREEN_HEIGHT=size[1], chat=chat_, present=lambda: None,
                                    _screen=pygame.display.set_mode(size), typing_box=TypingBox(len))
        r = FaceRenderer(app)
        r.brain_menu_open = menu
        return r, app

    def mode(self, **kw):
        return dict({"line": "BMO is thinking...", "since": 1.0, "talking": False, "busy": True, "indicator": "thinking",
                     "brains": "auto", "brain": "coding", "brain_name": "Coding", "choices": CHOICES,
                     "live_user": "add a paint shelf", "live_assistant": ""}, **kw)

    def test_every_way_it_can_look(self):
        for size in ((640, 480), (1024, 768), (1280, 720)):
            for kw in ({}, {"talking": True, "line": "BMO is talking", "since": None}, {"line": "Loading the Coding brain..."},
                       {"busy": False, "line": "Ready", "since": None, "indicator": "ready", "brains": "manual"}):
                for plan_view in (False, True):
                    r, app = self.renderer(size, self.mode(**kw), plan_view=plan_view)
                    r.render()
                    actions = [a for _r, a in r._click_targets]
                    for wanted in (("brain_menu",), ("brains", "auto"), ("brains", "manual"), ("voice", False)):
                        self.assertIn(wanted, actions, (size, kw))
                    for rect, _a in r._click_targets:
                        self.assertTrue(app._screen.get_rect().contains(rect), (size, rect))
                    self.assertFalse(r._switch_was_visible)  # a brain loading doesn't take over project mode

    def test_typing_waits_while_a_full_chat_is_tidied_up(self):
        for size in ((640, 480), (1280, 720)):
            r, app = self.renderer(size, self.mode(line="Tidying up the chat...", typing_locked=True))
            r.render()
            self.assertNotIn(("type",), [a for _r, a in r._click_targets], size)  # the box can't be clicked open
            r, app = self.renderer(size, self.mode())
            r.render()
            self.assertIn(("type",), [a for _r, a in r._click_targets], size)
        self.assertEqual(project_screen.LOCKED_HINT, "Wait until BMO's done")

    def test_the_brain_menu_opens_over_the_rest(self):
        r, app = self.renderer((1024, 768), self.mode(), menu=True)
        r.render()
        rows = {a[1]: rect for rect, a in r._click_targets if a[0] == "brain"}
        self.assertEqual(list(rows), [c["key"] for c in CHOICES])
        self.assertEqual(r.click_target(rows["engineering"].center), ("brain", "engineering"))

    def test_the_window_passes_brain_clicks_on(self):
        import app as app_module
        a = app_module.App.__new__(app_module.App)
        a._pointer, a._running, a._key_repeat_on, a.fullscreen = None, True, False, False
        a.viewport_rect = None
        picked, modes, voices = [], [], []
        targets = {(10, 10): ("brain_menu",), (10, 50): ("brain", "coding"), (10, 90): ("brains", "manual"),
                   (10, 130): ("voice", False)}
        a.face_renderer = types.SimpleNamespace(click_target=lambda pos: targets.get(pos), game_keys=lambda: (),
                                                handle_event=lambda e: None, brain_menu_open=False)
        a.chat = types.SimpleNamespace(state=State.READY, note_user_activity=lambda: None, setup_view=None,
                                       typing_locked=lambda: False,
                                       library_view=None, submit_brain=picked.append, set_project_brains=modes.append,
                                       set_project_voice=voices.append, leave_project_mode=lambda: True)
        a.typing_box = TypingBox(len)
        pygame.display.set_mode((64, 48))
        click = lambda x, y: a.on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(x, y)))
        click(10, 10)
        self.assertTrue(a.face_renderer.brain_menu_open)
        click(300, 300)  # anywhere else closes it
        self.assertFalse(a.face_renderer.brain_menu_open)
        click(10, 50)
        click(10, 90)
        click(10, 130)
        self.assertEqual((picked, modes, voices), (["coding"], ["manual"], [False]))
        a.face_renderer.brain_menu_open = True
        a.on_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
        self.assertFalse(a.face_renderer.brain_menu_open)  # Esc closes the menu first
        a.on_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
        self.assertTrue(a._running)  # then leaves project mode, and BMO keeps running (live 2026-12-09)

    def test_the_chat_scrolls_with_a_bar_back_to_the_wall(self):
        page = project_screen.page("Garage Shelf", "active", None, None, [], [],
                                   [{"role": "user" if n % 2 == 0 else "assistant", "content": f"message {n} " + "word " * 25}
                                    for n in range(60)],
                                   wall={"through": 5, "messages": 12, "summary": "A shelf for paint cans.",
                                         "at": "2026-12-09T09:00:00+00:00"}, notes="Goal and where it stands\nA shelf.")
        r, app = self.renderer((1024, 768), self.mode(), page=page)
        r.render()
        targets = [a for _r, a in r._click_targets]
        self.assertIn(("talk_bar",), targets)
        self.assertNotIn(("notes",), targets)  # the wall is far up
        self.assertEqual(r.talk_scroll, 0)
        self.assertTrue(project_screen.scroll_talk(r, notches=2))
        self.assertGreater(r.talk_scroll, 0)
        project_screen.scroll_talk(r, pages=1000)  # as far as it goes: the wall
        r.render()
        self.assertEqual(r.talk_scroll, r._talk_view["most"])
        wall = next(rect for rect, a in r._click_targets if a == ("notes",))
        self.assertEqual(r.click_target(wall.center), ("notes",))
        project_screen.scroll_talk(r, pages=-1000)
        self.assertEqual(r.talk_scroll, 0)
        track = r._talk_view["track"]
        project_screen.drag_talk(r, track.top)  # the bar dragged to the top
        self.assertEqual(r.talk_scroll, r._talk_view["most"])
        project_screen.drag_talk(r, track.bottom)
        self.assertEqual(r.talk_scroll, 0)
        for mode_name in ("notes", "plan"):
            r, app = self.renderer((640, 480), self.mode(), page=page, view_mode=mode_name)
            r.render()  # the notes in place of the chat, and the plan

    def test_the_window_scrolls_the_chat(self):
        import app as app_module
        a = app_module.App.__new__(app_module.App)
        a._pointer, a._running, a._key_repeat_on, a.fullscreen = None, True, False, False
        a.viewport_rect = None
        view = library.LibraryView()
        view.open("projects", [], grid=False, extra={})
        notes = []
        a.face_renderer = types.SimpleNamespace(click_target=lambda pos: ("notes",) if pos == (5, 5) else ("talk_bar",),
                                                game_keys=lambda: (), handle_event=lambda e: None, brain_menu_open=False,
                                                talk_scroll=0, _talk_view={"page": 100, "line": 20, "most": 1000,
                                                                           "track": pygame.Rect(900, 100, 8, 400),
                                                                           "thumb_h": 40})
        a.chat = types.SimpleNamespace(state=State.READY, note_user_activity=lambda: None, setup_view=None,
                                       typing_locked=lambda: False,
                                       library_view=view, show_notes=lambda: notes.append(1) or True)
        a.typing_box = TypingBox(len)
        pygame.display.set_mode((64, 48))
        a.on_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=2))
        self.assertEqual(a.face_renderer.talk_scroll, 120)
        a.on_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_PAGEUP, mod=0, unicode=""))
        self.assertEqual(a.face_renderer.talk_scroll, 220)
        a.on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(904, 120)))  # the bar, near the top
        self.assertGreater(a.face_renderer.talk_scroll, 900)
        a.on_event(pygame.event.Event(pygame.MOUSEMOTION, pos=(904, 480), rel=(0, 360), buttons=(1, 0, 0)))
        self.assertLess(a.face_renderer.talk_scroll, 100)  # dragged down: back near the newest
        a.on_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=(904, 480)))
        self.assertFalse(a._dragging_talk)
        a.on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(5, 5)))
        self.assertEqual(notes, [1])  # a click on the wall shows the notes
        # Over the project list the wheel scrolls the list, not the chat (2026-12-12).
        a.SCREEN_WIDTH, a.SCREEN_HEIGHT = 1000, 800
        a.face_renderer.side_scroll = 0
        a.face_renderer._side_view = {"most": 500, "line": 20, "page": 300, "track": pygame.Rect(300, 80, 6, 600),
                                      "thumb_h": 60}
        talk = a.face_renderer.talk_scroll
        with mock.patch("pygame.mouse.get_pos", return_value=(100, 300)):
            a.on_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=-1))
        self.assertEqual((a.face_renderer.side_scroll, a.face_renderer.talk_scroll), (60, talk))
        with mock.patch("pygame.mouse.get_pos", return_value=(700, 300)):
            a.on_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1))
        self.assertEqual(a.face_renderer.side_scroll, 60)
        self.assertGreater(a.face_renderer.talk_scroll, talk)

    def test_little_bmos_eyes_match(self):
        # 2026-12-09: the right eye was thinner when his pixels didn't come out a whole number of screen pixels.
        from systems.render import FaceRenderer
        r = types.SimpleNamespace(_BMO_PIXELS=FaceRenderer._BMO_PIXELS, _BMO_COLORS=FaceRenderer._BMO_COLORS,
                                  _BMO_LIMBS=FaceRenderer._BMO_LIMBS, _BMO_SHOULDER_ROW=FaceRenderer._BMO_SHOULDER_ROW,
                                  _draw_indicator=lambda *a, **k: None)
        font = pygame.font.Font(None, 18)
        eye = FaceRenderer._BMO_COLORS["K"]
        for tall in (40, 50, 62, 67, 75, 90, 110):
            screen = pygame.display.set_mode((400, 140))
            screen.fill((0, 0, 0))
            project_screen._status_line(r, screen, {"line": "Ready", "busy": False, "talking": False}, pygame.Rect(0, 0, 400, tall),
                                        font, 0.0)
            rows = [[x for x in range(120) if screen.get_at((x, y))[:3] == eye] for y in range(tall)]
            eye_row = next(row for row in rows if row)
            runs, start = [], eye_row[0]
            for a, b in zip(eye_row, eye_row[1:] + [None]):
                if b != a + 1:
                    runs.append(a - start + 1)
                    start = b
            self.assertEqual(len(runs), 2, tall)
            self.assertEqual(runs[0], runs[1], tall)

    def test_the_saver_comes_on_over_project_mode(self):
        render = (ROOT / "systems" / "render.py").read_text()
        self.assertIn('and (not status.get("library") or status["library"].get("kind") == "projects")', render)
        self.assertIn('elif status.get("library") and not idle_due:', render)


if __name__ == "__main__":
    unittest.main()
