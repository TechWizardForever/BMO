"""The face, the CRT saver and the model-swap loader render headless (untouched-systems check, 2026-10-19).

No overlays on BMO's face (a listening dot was tried and dropped, 2026-10-18): with no sound playing, every
state must draw exactly the same face.
"""
import os
import types
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
import json
import tempfile
import pygame
import config
import visual_smoke_test as smoke
from systems import first_boot as fb
from systems import runner_game as runner
from systems.chat import Chat, State
from systems import render
from systems.render import FaceRenderer
from chat_source import chat_source  # noqa: E402
from windows_skips import full_edition, linux_only  # noqa: E402


class FaceRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def frame(self, renderer, app, times=3):
        for _ in range(times):
            renderer.render()
        return pygame.image.tostring(app._screen, "RGB")

    def test_no_overlays_in_any_state(self):
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        frames = {}
        for state in State:
            app.chat.state = state
            frames[state.name] = self.frame(renderer, app)
        first = frames["READY"]
        for name, pixels in frames.items():
            self.assertEqual(pixels, first, f"the face in state {name} differs from READY (an overlay?)")

    def test_update_screen_draws_in_order_and_blocks_window_close(self):
        from app import App
        from systems.updates import UPDATE_ROWS

        view = fb.SetupView(blocking=False)
        view.open_update(UPDATE_ROWS, "1.40.0")
        view.row("signature", "done")
        view.row("system", "running", "Approve the administrator prompt")
        snapshot = view.snapshot()
        self.assertEqual(snapshot["title"], "BMO UPDATE")
        self.assertEqual(snapshot["overall"], 1 / len(UPDATE_ROWS))
        self.assertEqual([row["key"] for row in snapshot["rows"]], [key for key, _ in UPDATE_ROWS])
        face = smoke.FakeApp()
        renderer = FaceRenderer(face)
        normal = self.frame(renderer, face)
        face.chat.status["setup"] = snapshot
        self.assertNotEqual(self.frame(renderer, face), normal)

        window = App.__new__(App)
        window.chat = types.SimpleNamespace(update_view=view)
        window._running = True
        window.face_renderer = None
        window.on_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
        window.on_event(pygame.event.Event(pygame.QUIT))
        self.assertTrue(window._running)
        view.active = False
        window.on_event(pygame.event.Event(pygame.QUIT))
        self.assertFalse(window._running)

    def test_update_rejects_commands_without_queueing_them(self):
        from systems.updates import UPDATE_ROWS

        chat = Chat.__new__(Chat)
        chat.update_view = fb.SetupView(blocking=False)
        chat.update_view.open_update(UPDATE_ROWS, "1.40.0")
        chat._suspend_microphone_capture = mock.Mock()
        chat._handle_one_request = mock.Mock()
        source = object()
        self.assertTrue(chat.typing_locked())
        chat.submit_typed("play music")
        self.assertFalse(chat.submit_drop("notes.txt"))
        self.assertIsNone(chat.listen(source, take_typed=True))
        chat._suspend_microphone_capture.assert_called_once_with(source)
        chat._handle_request_safely("play music")
        chat._handle_one_request.assert_not_called()
        self.assertEqual(chat.typed_waiting(), 0)
        chat.update_view.active = False
        self.assertFalse(chat.typing_locked())
        chat._handle_request_safely("play music")
        chat._handle_one_request.assert_called_once_with("play music")

    @full_edition("the saver on his only screen: BMO Lite's is for a second one")
    def test_saver_moves_and_loader_draws(self):
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        # Nothing on this desktop (a video in a browser) may hold the saver off in a test.
        renderer._saver_guard = type("QuietGuard", (), {"hold_off": lambda self: None})()
        face = self.frame(renderer, app)
        app.chat.status["idle_seconds"] = float(config.CRT_SCREENSAVER_IDLE_SECONDS) + 1.0
        saver_a = self.frame(renderer, app)
        time.sleep(0.5)
        saver_b = self.frame(renderer, app, times=20)
        self.assertNotEqual(saver_a, face)
        self.assertNotEqual(saver_a, saver_b, "the saver must move (no burn-in on the CRT)")
        app.chat.status.update({"idle_seconds": 0.0, "model_switch_generation": 1, "model_switch_active": True,
                                "model_switch_started": time.monotonic()})
        loader = self.frame(renderer, app)
        self.assertNotEqual(loader, face)

    @linux_only('Windows screensavers through Wine')
    def test_a_running_windows_saver_is_not_closed_by_its_own_full_screen_window(self):
        # Live 2026-10-23: the guard was asked again while the Wine saver ran, saw the saver itself
        # full screen and closed it within 5 s.
        class Wine:
            running, stops = False, 0
            def tick(self, now=None):
                self.running = True
                return {"running": True, "user_exit": False, "current": "Underwater.scr"}
            def stop(self):
                self.running, self.stops = False, self.stops + 1
        class Guard:
            def hold_off(self):
                return "full screen: underwater.scr" if wine.running else None
        app = smoke.FakeApp()
        wine = Wine()
        app.chat.windows_screensaver = wine
        renderer = FaceRenderer(app)
        renderer._saver_guard = Guard()
        app.chat.status["idle_seconds"] = float(config.CRT_SCREENSAVER_IDLE_SECONDS) + 1.0
        old = config.ENABLE_WINDOWS_SCR_SCREENSAVERS
        config.ENABLE_WINDOWS_SCR_SCREENSAVERS = True
        try:
            self.frame(renderer, app, times=10)
        finally:
            config.ENABLE_WINDOWS_SCR_SCREENSAVERS = old
        self.assertTrue(wine.running)
        self.assertEqual(wine.stops, 0)

    def test_static_refresh_timing(self):
        renderer = FaceRenderer(smoke.FakeApp())
        renderer._reset_crt_static_refresh(1000.0)
        interval = float(config.CRT_STATIC_REFRESH_INTERVAL_SECONDS)
        duration = float(config.CRT_STATIC_REFRESH_DURATION_SECONDS)
        self.assertFalse(renderer._crt_static_refresh_active(1000.0 + interval - 1, allowed=True))
        self.assertTrue(renderer._crt_static_refresh_active(1000.0 + interval, allowed=True))
        self.assertTrue(renderer._crt_static_refresh_active(1000.0 + interval + duration - 0.5, allowed=True))
        self.assertFalse(renderer._crt_static_refresh_active(1000.0 + interval + duration + 0.1, allowed=True))
        # Not while BMO is busy (or anything else that disallows it), and it stops at once.
        self.assertTrue(renderer._crt_static_refresh_active(5000.0, allowed=True))
        self.assertFalse(renderer._crt_static_refresh_active(5000.5, allowed=False))
        self.assertFalse(renderer._crt_static_refresh_active(5001.0, allowed=True))


    def test_the_install_screen_comes_first_and_frames_the_screen_for_the_last_question(self):
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        face = self.frame(renderer, app)
        view = fb.SetupView(blocking=False)
        view.open()
        view.row("internet", fb.DONE, "connected")
        view.row("qwen3-main:30b", fb.RUNNING, "41%", 0.41)
        app.chat.status["setup"] = view.snapshot()
        app.chat.status["idle_seconds"] = float(config.CRT_SCREENSAVER_IDLE_SECONDS) + 1.0  # no saver over it
        installing = self.frame(renderer, app)
        self.assertNotEqual(installing, face)
        self.assertIsNone(renderer._saver_started)
        self.assertNotEqual(tuple(app._screen.get_at((1, 1)))[:3], (255, 255, 255))
        view.frame = True  # "can you see the whole white frame?"
        view.show_problems(["Microphone: I couldn't hear you."])
        app.chat.status["setup"] = view.snapshot()
        self.frame(renderer, app)
        w, h = app.SCREEN_WIDTH, app.SCREEN_HEIGHT
        for corner in ((1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2)):
            self.assertEqual(tuple(app._screen.get_at(corner))[:3], (255, 255, 255), corner)

    def test_the_brain_swap_game_plays_and_keeps_a_best_score_when_the_brain_is_ready(self):
        old = config.RUNNER_SCORES_PATH
        config.RUNNER_SCORES_PATH = Path(tempfile.mkdtemp()) / "runner-game.json"
        try:
            app = smoke.FakeApp()
            renderer = FaceRenderer(app)
            app.chat.status.update({"model_switch_generation": 1, "model_switch_active": True,
                                    "model_switch_started": time.monotonic()})
            self.frame(renderer, app, times=1)
            renderer.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE))
            self.assertEqual(renderer._runner.state, runner.RUNNING)
            renderer.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN))
            self.assertTrue(renderer._runner.ducking)
            playing = self.frame(renderer, app, times=2)
            renderer._runner.score = 77.0
            app.chat.status.update({"model_switch_active": False, "model_switch_started": time.monotonic() - 10,
                                    "model_switch_finished": time.monotonic()})
            self.assertNotEqual(self.frame(renderer, app, times=1), playing)  # back to the face
            self.assertEqual(json.loads(config.RUNNER_SCORES_PATH.read_text())["best"], 77)
            score = renderer._runner.score
            renderer.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE))
            self.assertEqual(renderer._runner.score, score)  # Space is nothing to the game under BMO's face
        finally:
            config.RUNNER_SCORES_PATH = old

    def test_the_runner_bmo_has_arms_his_yellow_and_red_buttons_and_a_crash_face(self):
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        game = runner.RunnerGame(None)
        rect = pygame.Rect(200, 150, 56, 93)
        legs = int(rect.height * 0.18)

        def draw(state, y=0.0):
            app._screen.fill((0, 0, 0))
            game.state, game.y = state, y
            renderer._draw_little_bmo(rect, game, False)
            return pygame.image.tostring(app._screen, "RGB")

        draw(runner.RUNNING)
        colours = {tuple(app._screen.get_at((x, y)))[:3] for x in range(rect.left, rect.right)
                   for y in range(rect.top, rect.bottom - legs)}
        self.assertIn(renderer._BMO_COLORS["Y"], colours)
        self.assertIn(renderer._BMO_COLORS["R"], colours)
        arms = [x for x in range(rect.left - 30, rect.left) for y in range(rect.top, rect.bottom)
                if tuple(app._screen.get_at((x, y)))[:3] == renderer._BMO_LIMBS]
        self.assertTrue(arms, "an arm outside his body")
        running = draw(runner.RUNNING)
        self.assertNotEqual(draw(runner.OVER), running)  # the flat crash mouth
        self.assertNotEqual(draw(runner.RUNNING, y=0.2), draw(runner.RUNNING))  # arms up mid-jump

    def test_the_runner_bmos_eyes_match(self):
        # 2026-12-09: his pixels came out 1 and 2 screen pixels wide, so one eye was thinner than the other: at an odd
        # multiple of 7 pixels wide, Python's rounding of halves made his right eye 1 px and his left 2.
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        game = runner.RunnerGame(None)
        game.state, game.y = runner.RUNNING, 0.0
        eye = renderer._BMO_COLORS["K"]
        for w, h in ((21, 35), (35, 58), (40, 66), (49, 82), (56, 93), (63, 105), (86, 144), (115, 192)):
            rect = pygame.Rect(200, 150, w, h)
            app._screen.fill((0, 0, 0))
            renderer._draw_little_bmo(rect, game, False)
            rows = [[x for x in range(rect.left - 5, rect.right + 5) if tuple(app._screen.get_at((x, y)))[:3] == eye]
                    for y in range(rect.top - 5, rect.bottom)]
            row = next(r for r in rows if r)
            runs, start = [], row[0]
            for a, b in zip(row, row[1:] + [None]):
                if b != a + 1:
                    runs.append(a - start + 1)
                    start = b
            self.assertEqual(len(runs), 2, (w, h))
            self.assertEqual(runs[0], runs[1], (w, h))

    def test_the_libraries_draw_pictures_with_names_or_a_list_and_hold_the_saver_off(self):
        # 2026-10-28: "show my movies" / "show my games" (systems/library.py).
        from systems import library
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        renderer._saver_guard = type("QuietGuard", (), {"hold_off": lambda self: None})()
        face = self.frame(renderer, app)
        still = Path(tempfile.mkdtemp()) / "still.png"
        picture = pygame.Surface((160, 90))
        picture.fill((250, 20, 200))  # a colour nothing else on these screens uses
        pygame.image.save(picture, str(still))
        view = library.LibraryView()
        view.open("movies", [library.Item("Spirited Away", "movie", "/v/a.mkv", still),
                             library.Item("Ponyo", "movie", "/v/b.mkv", None, Path("/v/b.mkv")),
                             library.Item("Jimmy Neutron", "show", "Jimmy", still)])
        app.chat.status["library"] = view.snapshot()
        app.chat.status["idle_seconds"] = float(config.CRT_SCREENSAVER_IDLE_SECONDS) + 1.0
        movies = self.frame(renderer, app)
        self.assertNotEqual(movies, face)
        self.assertIsNone(renderer._saver_started)  # the saver waits while a library is open
        colours = {tuple(app._screen.get_at((x, y)))[:3] for x in range(0, app.SCREEN_WIDTH, 3)
                   for y in range(0, app.SCREEN_HEIGHT, 3)}
        self.assertTrue(any(max(abs(a - b) for a, b in zip(c, (250, 20, 200))) <= 8 for c in colours),
                        "the picture (scaled, so a shade or two off)")
        title_rows = [y for y in range(app.SCREEN_HEIGHT // 2) for x in range(0, app.SCREEN_WIDTH, 2)
                      if tuple(app._screen.get_at((x, y)))[:3] == (205, 236, 228)]
        self.assertTrue(title_rows, "the names under the tiles")
        view.open("games", [library.Item(f"Game {n}", "game", f"/g/{n}.rvz") for n in range(14)])
        app.chat.status["library"] = view.snapshot()
        games = self.frame(renderer, app)
        self.assertNotEqual(games, movies)
        app.chat.status["library"] = None
        app.chat.status["idle_seconds"] = 0.0
        self.assertEqual(self.frame(renderer, app), face)  # closed: the face is back as it was

    def test_the_corner_symbol_is_the_only_mark_on_the_face(self):
        # Since 2026-10-31 there is one: green circle ready, microphone once woken, brain thinking; nothing while
        # he talks. Everything outside the top-right corner stays exactly the face.
        app = smoke.FakeApp()
        renderer = FaceRenderer(app)
        w, h = app.SCREEN_WIDTH, app.SCREEN_HEIGHT
        corner_width = int(w * render.INDICATOR_INSET) + 13 * max(1, round(h * 0.004)) + 2
        corner = pygame.Rect(w - corner_width, 0, corner_width,
                             int(h * render.INDICATOR_INSET) + 11 * max(1, round(h * 0.004)) + 2)

        def frame(kind):
            app.chat.status["indicator"] = kind
            renderer.render()
            screen = app._screen.copy()
            return screen, pygame.image.tostring(screen.subsurface(corner), "RGB")

        plain, plain_corner = frame(None)
        drawn = {}
        for kind in ("ready", "listening", "thinking"):
            screen, drawn[kind] = frame(kind)
            self.assertNotEqual(drawn[kind], plain_corner, kind)
            outside = screen.copy()
            outside.fill((0, 0, 0), corner)
            reference = plain.copy()
            reference.fill((0, 0, 0), corner)
            self.assertEqual(pygame.image.tostring(outside, "RGB"), pygame.image.tostring(reference, "RGB"), kind)
        self.assertEqual(len(set(drawn.values())), 3)  # three different symbols

        def lit(now):  # where the symbol is, and how strong, at a moment of its pulse
            app._screen.fill(renderer.BACKGROUND_COLOR)
            renderer._draw_indicator("listening", now)
            spots = [(x, y) for x in range(corner.left, corner.right) for y in range(corner.top, corner.bottom)
                     if tuple(app._screen.get_at((x, y)))[:3] != renderer.BACKGROUND_COLOR]
            return spots, tuple(app._screen.get_at(spots[0]))[:3]
        quarter = render.INDICATOR_PULSE_SECONDS / 4
        (at_full, strong), (at_low, faint) = lit(quarter), lit(3 * quarter)
        self.assertEqual(at_full, at_low)  # it stays put (no drift; the static covers burn-in)
        self.assertNotEqual(strong, faint)  # and slowly pulses, never gone
        self.assertNotEqual(faint, renderer.BACKGROUND_COLOR)

    def test_the_corner_symbol_stays_clear_of_a_tubes_corners(self):
        # 2026-11-02: on the owner's CRT (1024x768) the symbols were cropped 3% in from the edges. The face itself
        # starts about 29% in from each side, so nothing crowds it there. The owner then moved them to the top right.
        for size in ((640, 480), (1024, 768), (1280, 720), (1920, 1080)):
            app = smoke.FakeApp()
            app.SCREEN_WIDTH, app.SCREEN_HEIGHT = size
            app._screen = pygame.Surface(size)
            renderer = FaceRenderer(app)
            for kind in renderer.INDICATOR_COLORS:
                app._screen.fill(renderer.BACKGROUND_COLOR)
                renderer._draw_indicator(kind, render.INDICATOR_PULSE_SECONDS / 4)
                mask = pygame.mask.from_threshold(app._screen, renderer.BACKGROUND_COLOR, (1, 1, 1, 255))
                mask.invert()
                box = mask.get_bounding_rects()
                self.assertTrue(box, (size, kind))
                self.assertGreater(min(b.left for b in box), size[0] / 2, (size, kind))  # the right-hand side
                self.assertLessEqual(max(b.right for b in box), size[0] * 0.91, (size, kind))
                self.assertGreaterEqual(min(b.top for b in box), size[1] * 0.09, (size, kind))

    def test_which_symbol_when(self):
        import threading
        from systems.chat import Chat
        chat = Chat.__new__(Chat)
        chat._visual_lock = threading.Lock()
        chat.voice_gate = type("Gate", (), {"followup_armed_until": 0.0})()
        chat.state = State.LISTENING
        chat._woken = False
        self.assertEqual(chat._indicator(), "ready")       # waiting; room talk alone doesn't change it
        chat._heard_speech_start()
        self.assertEqual(chat._indicator(), "ready")
        chat.voice_gate.followup_armed_until = time.monotonic() + 10  # after a bare "Hey BMO"
        self.assertEqual(chat._indicator(), "listening")
        chat._heard_speech_start()                                     # the command after it
        chat.voice_gate.followup_armed_until = 0.0
        self.assertEqual(chat._indicator(), "listening")               # stays while he takes it in
        chat._woken = False
        chat._heard_wake()                                             # "Hey BMO, play..." heard live
        self.assertEqual(chat._indicator(), "listening")
        chat.state = State.THINKING
        self.assertEqual(chat._indicator(), "thinking")
        chat.state = State.RESPONDING                                  # first word written, no sound yet
        chat._woken = False
        self.assertEqual(chat._indicator(), "thinking")
        chat._woken = True                                             # answering a bare "Hey BMO"
        self.assertEqual(chat._indicator(), "listening")
        chat.state = State.TALKING
        self.assertIsNone(chat._indicator())
        chat.state, chat._woken = State.LISTENING, False
        chat._awaiting_answer_until = time.monotonic() + 30            # waiting for a yes or no
        self.assertEqual(chat._indicator(), "listening")

    def test_listening_loads_before_he_says_hes_ready(self):
        import speech_recognition as sr
        from systems.chat import Chat
        calls = []
        source = types.SimpleNamespace(_load=lambda: calls.append("detector"))
        live = types.SimpleNamespace(reset=lambda: calls.append("reset"), source=source,
                                     feed=lambda raw, rate, width: calls.append(("feed", len(raw), rate, width)))
        chat = Chat.__new__(Chat)
        chat._live_wake = lambda: live
        chat._transcribe_local = lambda audio: calls.append(("whisper", isinstance(audio, sr.AudioData))) or ""
        chat._warm_listening()
        self.assertIn("detector", calls)
        self.assertIn(("whisper", True), calls)
        self.assertEqual(calls.count("reset"), 2)                      # no trace of the warm-up left in the watcher
        self.assertTrue(any(call[0] == "feed" for call in calls if isinstance(call, tuple)))
        src = chat_source()
        self.assertLess(src.index("self._warm_listening()\n"), src.index("config.VOICE_STARTUP_READY_ANNOUNCEMENT)"))

    def test_trouble_warming_up_never_stops_him(self):
        from systems.chat import Chat
        chat = Chat.__new__(Chat)
        chat._live_wake = lambda: (_ for _ in ()).throw(RuntimeError("no"))
        chat._warm_listening()

    def test_listening_windows(self):
        # 2026-11-01: 4 s after a bare "Hey BMO", counted from when "Yeah?" ends, and 6 s after an answer.
        import config
        self.assertEqual(config.VOICE_WAKE_FOLLOWUP_SECONDS, 4.0)
        if not os.environ.get("BEMO_ANSWER_FOLLOWUP_SECONDS"):
            self.assertEqual(config.VOICE_ANSWER_FOLLOWUP_SECONDS, 6.0)
        src = chat_source()
        start = src.index("self.speak(config.VOICE_WAKE_ACKNOWLEDGEMENT)")
        self.assertIn("float(config.VOICE_WAKE_FOLLOWUP_SECONDS)", src[start:start + 420])

    def test_an_accepted_command_shows_he_is_working(self):
        # Live 2026-11-01: while he ran his own commands (eject, sort) the symbol stayed green or on the microphone,
        # and the microphone could blink after a turn.
        src = chat_source()
        start = src.index('logger.info("Heard accepted speech: {}", shown)')
        turn = src[start:start + 220]
        self.assertIn("self.state = State.THINKING", turn)
        self.assertIn("self._woken = False", turn)

    def test_the_live_wake_watch_fires_once_per_phrase(self):
        import numpy as np
        from systems import wakeword
        source = wakeword.WakeWordDetector("/x/hey_bmo.onnx", "/x/mel.onnx", "/x/emb.onnx", 0.5)
        woke = []
        live = wakeword.LiveWake(source, lambda: woke.append(1))
        scores = iter([0.1, 0.2, 0.9] + [0.0] * 3 + [0.9] + [0.0] * 40)
        fake = type("M", (), {"predict": lambda s, frame: {"hey_bmo": next(scores)}, "reset": lambda s: None})()
        live._twin._model = fake
        live.feed(np.zeros(1280 * 6, dtype="<i2").tobytes(), 16000, 2)
        self.assertEqual(woke, [1])
        live.reset()
        live.feed(np.zeros(1280 * 3, dtype="<i2").tobytes(), 16000, 2)
        self.assertEqual(woke, [1])  # nothing new heard
        live.feed(np.zeros(1280 * 2, dtype="<i2").tobytes(), 16000, 2)
        self.assertEqual(woke, [1, 1])  # the next phrase's "Hey BMO"

    def test_the_face_shows_the_chosen_character_and_falls_back_to_bmo(self):
        """The frame editor's "Put on BMO's face" (2026-12-23): a whole character's parts and color, and BMO's own
        face when nothing's chosen, a part is missing, or a drawing won't load."""
        from systems import characters as ch
        data = Path(tempfile.mkdtemp())
        library = ch.Library(data / "characters", ROOT / "sprites")
        robo = library.set_face_color(library.create("Robo").slug, (10, 20, 30))
        with mock.patch.object(config, "DATA_ROOT", str(data)):
            app = smoke.FakeApp()
            self.assertEqual(FaceRenderer(app).CHARACTER, ch.BMO)
            ch.choose_face(data, robo.slug)
            renderer = FaceRenderer(app)
            self.assertEqual((renderer.CHARACTER, renderer.BACKGROUND_COLOR), ("robo", (10, 20, 30)))
            renderer.render()
            self.assertEqual(tuple(app._screen.get_at((5, app.SCREEN_HEIGHT // 2)))[:3], (10, 20, 30))
            whole = (robo.face / "O.png").read_bytes()
            (robo.face / "O.png").write_bytes(whole[:120])  # its size reads, its pixels don't
            renderer = FaceRenderer(app)
            self.assertEqual((renderer.CHARACTER, renderer.BACKGROUND_COLOR),
                             (ch.BMO, tuple(config.FACE_BACKGROUND_COLOR)))
            (robo.face / "O.png").unlink()
            self.assertEqual(FaceRenderer(app).CHARACTER, ch.BMO)

if __name__ == "__main__":
    unittest.main()
