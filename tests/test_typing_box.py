"""Typing to BMO (2026-12-07): a key opens a box at the bottom of his screen, Enter sends it as if said with "Hey BMO",
talking leaves it alone, and 15 seconds without a key hides it with its words kept for the next key."""
import ast
import os
from pathlib import Path
import re
import sys
import types
import unittest

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
import numpy as np
import pygame

import config
from systems.typing_box import MAX_CHARS, Typed, TypingBox

SOURCE = (ROOT / "systems" / "chat.py").read_text()
K = pygame


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def box():
    sent, clock = [], Clock()
    b = TypingBox(sent.append, hide_after=15.0, clock=clock, paste=lambda: "pasted\nwords")
    return b, sent, clock


def type_in(b, words):
    for ch in words:
        b.key(0, 0, ch)


class TheBox(unittest.TestCase):
    def test_a_letter_opens_it_and_enter_sends(self):
        b, sent, _ = box()
        self.assertFalse(b.visible)
        type_in(b, "what's next")
        self.assertTrue(b.visible)
        self.assertEqual(b.text, "what's next")
        self.assertTrue(b.key(K.K_RETURN))
        self.assertEqual(sent, ["what's next"])
        self.assertEqual((b.text, b.cursor, b.visible), ("", 0, True))  # cleared, still open for the next one
        b.key(K.K_KP_ENTER)
        self.assertEqual(sent, ["what's next"])  # nothing to send

    def test_hides_15_seconds_after_the_last_key_and_keeps_the_words(self):
        b, sent, clock = box()
        type_in(b, "make the shelf")
        clock.now += 14.9
        self.assertTrue(b.tick())
        b.key(0, 0, " ")  # typing keeps it up
        clock.now += 14.9
        self.assertTrue(b.tick())
        clock.now += 0.2
        self.assertFalse(b.tick())
        self.assertEqual(b.text, "make the shelf ")
        type_in(b, "taller")  # the next key brings them back
        self.assertTrue(b.visible)
        self.assertEqual(b.text, "make the shelf taller")
        self.assertEqual(sent, [])

    def test_an_empty_box_hides_too(self):
        b, sent, clock = box()
        type_in(b, "ab")
        b.key(K.K_BACKSPACE)
        b.key(K.K_BACKSPACE)
        clock.now += 15.0
        self.assertFalse(b.tick())
        b, sent, clock = box()
        type_in(b, "hi")
        b.key(K.K_RETURN)
        clock.now += 15.0
        self.assertFalse(b.tick())

    def test_enter_on_a_hidden_box_shows_its_words_without_sending(self):
        b, sent, clock = box()
        type_in(b, "unfinished")
        clock.now += 20
        b.tick()
        self.assertTrue(b.key(K.K_RETURN))
        self.assertTrue(b.visible)
        self.assertEqual((sent, b.text), ([], "unfinished"))

    def test_esc_and_backspace_keep_their_old_jobs_while_its_hidden(self):
        b, _, clock = box()
        self.assertFalse(b.key(K.K_ESCAPE))  # closes BMO, as before
        self.assertFalse(b.key(K.K_BACKSPACE, busy=True))  # stops his reply, as before
        self.assertFalse(b.key(K.K_BACKSPACE))  # nothing kept: nothing to do
        type_in(b, "abc")
        self.assertTrue(b.key(K.K_ESCAPE))  # open: Esc only hides it
        self.assertFalse(b.visible)
        self.assertEqual(b.text, "abc")
        self.assertFalse(b.key(K.K_BACKSPACE, busy=True))
        self.assertTrue(b.key(K.K_BACKSPACE))  # kept words and BMO not answering: it opens and deletes
        self.assertEqual((b.visible, b.text), (True, "ab"))
        self.assertFalse(b.key(K.K_F11))  # still full screen

    def test_the_brain_swap_game_keeps_its_keys(self):
        b, _, _ = box()
        game = (K.K_SPACE, K.K_UP, K.K_w, K.K_DOWN, K.K_s)
        self.assertFalse(b.key(K.K_w, 0, "w", game_keys=game))
        self.assertFalse(b.key(K.K_SPACE, 0, " ", game_keys=game))
        self.assertFalse(b.visible)
        self.assertTrue(b.key(K.K_h, 0, "h", game_keys=game))
        self.assertTrue(b.key(K.K_w, 0, "w", game_keys=game))  # once it's open, keys are the box's
        self.assertEqual(b.text, "hw")

    def test_editing_keys(self):
        b, _, _ = box()
        type_in(b, "make it red now")
        b.key(K.K_LEFT, K.KMOD_LCTRL)
        self.assertEqual(b.cursor, len("make it red "))
        b.key(K.K_BACKSPACE, K.KMOD_LCTRL)
        self.assertEqual(b.text, "make it now")
        b.key(K.K_HOME)
        b.key(K.K_DELETE)
        self.assertEqual(b.text, "ake it now")
        b.key(K.K_RIGHT)
        b.key(K.K_RIGHT)
        type_in(b, "X")
        self.assertEqual(b.text, "akXe it now")
        b.key(K.K_END)
        b.key(K.K_u, K.KMOD_LCTRL, "\x15")
        self.assertEqual((b.text, b.cursor), ("", 0))

    def test_ctrl_and_alt_letters_dont_type(self):
        b, _, _ = box()
        type_in(b, "a")
        b.key(K.K_c, K.KMOD_LCTRL, "\x03")
        b.key(K.K_x, K.KMOD_LALT, "x")
        b.key(K.K_TAB, 0, "\t")
        self.assertEqual(b.text, "a")

    def test_paste_keeps_its_lines_and_indents(self):
        # 2026-12-13: a paste was made one line, so pasted code lost its layout.
        b, sent, _ = box()
        self.assertTrue(b.key(K.K_v, K.KMOD_LCTRL, "\x16"))  # opens it too
        b.key(K.K_INSERT, K.KMOD_LSHIFT)
        self.assertEqual(b.text, "pasted\nwordspasted\nwords")
        b._edit("", 0)
        b._paste = lambda: "target:\r\n\techo hello  \r\n"
        b.key(K.K_v, K.KMOD_LCTRL, "\x16")
        self.assertEqual(b.text, "target:\n\techo hello  \n")
        b.key(K.K_RETURN)
        self.assertEqual(sent[-1], "target:\n\techo hello  \n")

    def test_shift_enter_starts_a_new_line(self):
        b, sent, _ = box()
        type_in(b, "first")
        b.key(K.K_RETURN, K.KMOD_LSHIFT)
        type_in(b, "second")
        self.assertEqual(b.text, "first\nsecond")
        self.assertEqual(sent, [])
        b.key(K.K_RETURN)
        self.assertEqual(sent, ["first\nsecond"])
        type_in(b, "  one   line  ")
        b.key(K.K_RETURN)
        self.assertEqual(sent[-1], "one line")  # one line as it was always sent

    def test_up_brings_back_what_was_sent(self):
        b, sent, _ = box()
        for message in ("first", "second"):
            type_in(b, message)
            b.key(K.K_RETURN)
        type_in(b, "draft")
        b.key(K.K_UP)
        self.assertEqual(b.text, "second")
        b.key(K.K_UP)
        b.key(K.K_UP)
        self.assertEqual(b.text, "first")
        b.key(K.K_DOWN)
        self.assertEqual(b.text, "second")
        b.key(K.K_DOWN)
        self.assertEqual((b.text, b.cursor), ("draft", 5))
        b.key(K.K_UP)
        b.key(K.K_RETURN)
        self.assertEqual(sent, ["first", "second", "second"])

    def test_long_messages_stop_at_the_limit(self):
        b, _, _ = box()
        b._insert("x" * (MAX_CHARS + 50))
        self.assertEqual(len(b.text), MAX_CHARS)


def mini_chat(names, extra=None):
    """Chat's own methods `names`, on a bare class (as tests/test_gui_tasks.py does)."""
    chat = next(n for n in ast.parse(SOURCE).body if isinstance(n, ast.ClassDef) and n.name == "Chat")
    body = [n for n in chat.body if isinstance(n, ast.FunctionDef) and n.name in set(names) | {"_update_input_locked"}]
    clock = types.SimpleNamespace(t=0.0)
    clock.monotonic = lambda: clock.t
    ns = {"config": config, "re": re, "Typed": Typed, "deque": __import__("collections").deque,
          "logger": types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None,
                                          debug=lambda *a, **k: None),
          "time": clock, "State": types.SimpleNamespace(RESPONDING="r", THINKING="t", LISTENING="l"), **(extra or {})}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ClassDef(
        name="Mini", bases=[], keywords=[], body=body, decorator_list=[])], type_ignores=[])), "mini", "exec"), ns)
    return ns["Mini"], clock


class TypedAnswers(unittest.TestCase):
    """A typed answer to his yes/no questions, with the real wake gate."""

    def ask(self, typed=(), heard=(), tag="T"):
        from voice_commands import VoiceSessionGate
        Mini, clock = mini_chat({"_confirm_by_voice", "_normalize_command_text", "_typed_inbox", "submit_typed",
                                 "_take_typed", "typed_waiting", "note_user_activity"})
        c = Mini()
        c._visual_lock = __import__("threading").Lock()
        c.voice_gate = VoiceSessionGate(wake_aliases=config.VOICE_WAKE_ALIASES)
        c._active_microphone, c.stop_event = object(), types.SimpleNamespace(is_set=lambda: False)
        c.spoken, heard = [], list(heard)
        for message in typed:
            c.submit_typed(message)

        def listen(source, take_typed=False):
            clock.t += 5.0
            if take_typed and c.typed_waiting():
                return c._take_typed()
            return heard.pop(0) if heard else None
        c.listen, c.speak = listen, c.spoken.append
        return c, c._confirm_by_voice("OK?", tag=tag, target="x", timeout=35.0)

    def test_a_typed_yes_needs_no_hey_bmo(self):
        for answer in ("yes", "Yes please", "hey bmo yes", "ok yes"):
            c, ok = self.ask([answer])
            self.assertTrue(ok, answer)
            self.assertEqual(c.spoken, ["OK?"])
            self.assertEqual(c._last_confirm_outcome, "approved")

    def test_a_typed_no_declines(self):
        c, ok = self.ask(["no"])
        self.assertEqual((ok, c._last_confirm_outcome), (False, "declined"))

    def test_anything_else_typed_is_a_no_and_is_taken_next(self):
        c, ok = self.ask(["make it 4 inches instead", "and blue"])
        self.assertEqual((ok, c._last_confirm_outcome), (False, "declined"))
        self.assertEqual([c._take_typed(), c._take_typed()], ["make it 4 inches instead", "and blue"])

    def test_a_spoken_yes_still_needs_hey_bmo(self):
        c, ok = self.ask(heard=["Yes.", "Hey BMO, yes."])
        self.assertTrue(ok)
        self.assertEqual(c.spoken, ["OK?", "Say: Hey BMO, yes."])


class Listening(unittest.TestCase):
    def chat(self):
        Mini, _clock = mini_chat({"listen", "_typed_inbox", "submit_typed", "_take_typed", "typed_waiting",
                                  "note_user_activity"})
        c = Mini()
        c._visual_lock = __import__("threading").Lock()
        c.cancel_turn_event = None
        c.paused = []
        c._suspend_microphone_capture = lambda source: c.paused.append(source)

        def resume(source):
            raise LookupError("went on to listen to the microphone")
        c._resume_microphone_capture = resume
        return c

    def test_pasted_code_preserves_lines_through_queue_and_wake_parser(self):
        from voice_commands import VoiceSessionGate
        c = self.chat()
        command = "Makefile\nall:\n\tprintf ok  \n"
        c.submit_typed(command)
        got = c.listen("mic", take_typed=True)
        self.assertEqual(got, command)
        self.assertEqual(VoiceSessionGate().parse(got, preserve_lines=True), (False, command))

    def test_the_main_loop_and_questions_take_typed_messages_first(self):
        c = self.chat()
        c.submit_typed("  what's   next  ")
        got = c.listen("mic", take_typed=True)
        self.assertIsInstance(got, Typed)
        self.assertEqual(got, "what's next")
        self.assertEqual(c.paused, ["mic"])  # the microphone pauses while he answers, as after a phrase
        self.assertEqual(c.typed_waiting(), 0)

    def test_other_listening_leaves_them_waiting(self):
        c = self.chat()
        c.submit_typed("keep it")
        with self.assertRaises(LookupError):
            c.listen("mic")  # screen calibration and setting previews listen only to the microphone
        self.assertEqual(c.typed_waiting(), 1)

    def test_the_main_loop_takes_them_like_hey_bmo(self):
        run = SOURCE[SOURCE.index("    def run(self):"):SOURCE.index("    def _restart_after_failure")]
        self.assertIn("prompt = self.listen(source, take_typed=True)", run)
        self.assertIn("typed = isinstance(prompt, Typed)", run)
        self.assertIn("self._current_turn_explicit_wake = typed or self.voice_gate.has_wake_prefix(prompt)", run)
        self.assertIn("gated_prompt = self.voice_gate.parse(prompt)[1] if typed else self._apply_command_gate(prompt)",
                      run)
        from voice_commands import VoiceSessionGate
        gate = VoiceSessionGate(wake_aliases=config.VOICE_WAKE_ALIASES)
        self.assertEqual(gate.parse(Typed("hey bmo, what's next"))[1], "what's next")
        self.assertEqual(gate.parse(Typed("what's next"))[1], "what's next")

    def test_typed_words_stay_out_of_the_log(self):
        run = SOURCE[SOURCE.index("    def run(self):"):SOURCE.index("    def _restart_after_failure")]
        self.assertIn('logger.info("Typed request ({} words)", len(gated_prompt.split()))', run)
        submit = SOURCE[SOURCE.index("    def submit_typed("):SOURCE.index("    def typed_waiting(")]
        self.assertNotIn("{!r}", submit)
        self.assertIn('logger.info("TYPED message waiting ({} words)", len(text.split()))', submit)

    def test_a_typed_message_stops_the_wait_for_speech(self):
        from systems.vad_capture import VoiceEndpointer
        calls = []

        class Mic:
            SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = 16000, 2, 512
            stream = types.SimpleNamespace(read=lambda frames: (calls.append(frames), bytes(frames * 2))[1])
        ep = VoiceEndpointer(lambda samples: np.zeros(len(samples) // 512), start_timeout_seconds=1.0)
        ep.stop_waiting = lambda: True
        self.assertIsNone(ep.capture(Mic()))
        self.assertLess(sum(calls) / 16000, 0.5)  # stopped before the usual second
        ep, calls[:] = VoiceEndpointer(lambda samples: np.zeros(len(samples) // 512), start_timeout_seconds=1.0), []
        self.assertIsNone(ep.capture(Mic()))
        self.assertGreaterEqual(sum(calls) / 16000, 1.0)


class TheWindow(unittest.TestCase):
    """app.py: keys go to the box first; Esc and Backspace do their old jobs only when it doesn't take them."""

    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((64, 48))

    @classmethod
    def tearDownClass(cls):
        pygame.key.set_repeat()
        pygame.quit()

    def app(self):
        import app as app_module
        from systems.chat import State
        a = app_module.App.__new__(app_module.App)
        a._pointer, a._running, a._key_repeat_on, a.fullscreen = None, True, False, False
        a.cancelled, a.game = [], []
        a.chat = types.SimpleNamespace(state=State.READY, note_user_activity=lambda: None, setup_view=None,
                                       typing_locked=lambda: False,
                                       library_view=None, cancel_generation=lambda: a.cancelled.append(1),
                                       leave_project_mode=lambda: False)
        a.sent = []
        a.typing_box = TypingBox(a.sent.append)
        a.face_renderer = types.SimpleNamespace(game_keys=lambda: (), handle_event=a.game.append)
        return a

    def press(self, a, key, unicode="", mod=0):
        a.on_event(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode=unicode))

    def test_nothing_typed_while_a_full_chat_is_tidied_up(self):
        a = self.app()
        a.chat.typing_locked = lambda: True
        left = []
        a.chat.leave_project_mode = lambda: left.append(1) or True
        for key, ch in ((pygame.K_h, "h"), (pygame.K_RETURN, ""), (pygame.K_BACKSPACE, "")):
            self.press(a, key, ch)
        self.assertFalse(a.typing_box.visible)
        self.assertEqual((a.typing_box.text, a.sent, a.cancelled), ("", [], []))
        self.press(a, pygame.K_ESCAPE)  # Esc still leaves project mode
        self.assertEqual(left, [1])
        a.chat.typing_locked = lambda: False
        self.press(a, pygame.K_h, "h")
        self.assertEqual(a.typing_box.text, "h")

    def test_typing_and_sending(self):
        a = self.app()
        for ch in "hi":
            self.press(a, ord(ch), ch)
        self.press(a, K.K_RETURN)
        self.assertEqual(a.sent, ["hi"])
        self.assertEqual(a.game, [])  # the brain-swap game didn't see those keys
        self.assertEqual(pygame.key.get_repeat(), (400, 35))  # held keys repeat while it's open
        a.typing_box.hide()
        a._match_key_repeat()
        self.assertEqual(pygame.key.get_repeat(), (0, 0))

    def test_esc_hides_the_box_and_only_then_closes_bmo(self):
        a = self.app()
        self.press(a, K.K_a, "a")
        self.press(a, K.K_ESCAPE)
        self.assertTrue(a._running)
        self.assertFalse(a.typing_box.visible)
        self.press(a, K.K_ESCAPE)
        self.assertFalse(a._running)

    def test_backspace_stops_his_reply_only_while_the_box_is_hidden(self):
        from systems.chat import State
        a = self.app()
        self.press(a, K.K_a, "a")
        a.chat.state = State.TALKING
        self.press(a, K.K_BACKSPACE)
        self.assertEqual((a.typing_box.text, a.cancelled), ("", []))
        a.typing_box.hide()
        self.press(a, K.K_BACKSPACE)
        self.assertEqual(a.cancelled, [1])

    def test_the_install_screen_keeps_every_key(self):
        a = self.app()
        pressed = []
        a.chat.setup_view = types.SimpleNamespace(active=True, press=pressed.append)
        self.press(a, K.K_y, "y")
        self.assertEqual(pressed, ["yes"])
        self.assertFalse(a.typing_box.visible)


class OnScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def renderer(self, mode="face", caption=None, width=1024, height=768):
        from systems.chat import State
        from systems.render import FaceRenderer
        status = {"idle_seconds": 0.0, "model_switch_generation": 0, "model_switch_active": False,
                  "indicator": "ready", "display_mode": mode, "caption": caption, "caption_started": 0.0}
        chat = types.SimpleNamespace(state=State.READY, count=0.0, xf_list=[], yf_list=[], rms_list=[],
                                     visual_status=lambda: dict(status), managed_display_active=lambda: False,
                                     typed_waiting=lambda: 0,
                                     text_display_snapshot=lambda: {"messages": [], "state": "ready"})
        app = types.SimpleNamespace(SCREEN_WIDTH=width, SCREEN_HEIGHT=height, chat=chat, present=lambda: None,
                                    _screen=pygame.display.set_mode((width, height)), typing_box=TypingBox(len))
        return FaceRenderer(app), app

    def test_lines_wrap_at_spaces_and_cover_every_letter(self):
        r, _ = self.renderer()
        font = pygame.font.SysFont("DejaVu Sans", 20)
        text = "work on the next step and make the bracket four inches wide " * 3
        rows = r._typing_rows(font, text, 300)
        self.assertGreater(len(rows), 3)
        self.assertEqual("".join(text[a:b] for a, b in rows), text)
        for a, b in rows[:-1]:
            self.assertTrue(text[b - 1] == " " or font.size(text[a:b + 1])[0] > 300)
            self.assertLessEqual(font.size(text[a:b])[0], 300)
        self.assertEqual(r._typing_rows(font, "x" * 80, 100)[0][0], 0)  # one long word still breaks
        code = "def f():\n    return 1\n\nprint(f())"
        rows = r._typing_rows(font, code, 300)
        self.assertEqual([code[a:b] for a, b in rows], ["def f():", "    return 1", "", "print(f())"])  # at its breaks

    def test_the_box_keeps_the_cursor_in_sight(self):
        r, app = self.renderer()
        self.assertIsNone(r._typing_layout())
        app.typing_box._insert("word " * 200)
        app.typing_box.show()
        layout = r._typing_layout()
        self.assertEqual(len(layout["rows"]), r.TYPING_LINES)
        self.assertEqual(layout["cursor_row"], r.TYPING_LINES - 1)
        self.assertEqual(layout["rows"][-1][1], len(app.typing_box.text))
        app.typing_box.cursor = 0
        layout = r._typing_layout()
        self.assertEqual((layout["rows"][0][0], layout["cursor_row"]), (0, 0))
        self.assertLessEqual(layout["rect"].bottom, 768)
        self.assertGreaterEqual(layout["rect"].left, int(1024 * 0.08))  # clear of a tube's rounded corners

    def test_drawn_on_the_face_with_captions_moved_up_and_in_text_mode(self):
        for mode, caption in (("face", "Next is step 2."), ("text", None), ("face", None)):
            r, app = self.renderer(mode, caption)
            r.render()
            spot = (512, int(768 * 0.94) - 6)  # inside the box, just above its bottom edge
            before = sum(app._screen.get_at(spot)[:3])
            app.typing_box._insert("hello")
            app.typing_box.show()
            r.render()
            self.assertLess(sum(app._screen.get_at(spot)[:3]), 100, mode)  # the box's dark fill, nearly opaque
            if mode == "face":
                self.assertGreater(before, 300)
        drawn = []
        r, app = self.renderer("face", "Next is step 2.")
        r._draw_caption = lambda text, started=None, now=None, top=None: drawn.append(top)
        r.render()
        app.typing_box.show()
        r.render()
        self.assertEqual(drawn, [None, int(768 * 0.13)])  # the top of the screen, clear of his mouth


if __name__ == "__main__":
    unittest.main()
