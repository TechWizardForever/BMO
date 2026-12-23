"""The live token readout on the project screen (the owner, 2026-12-15): the working chat out of the room it has (the
room less the answer buffer), and this reply so far while one is coming. Heavy's answer buffer is 32,768."""
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from systems.chat import Chat
from chat_source import chat_source  # noqa: E402


class Readout(unittest.TestCase):
    def chat(self):
        c = Chat.__new__(Chat)
        c._effective_context = lambda: 92160
        c._reply_reserve_tokens = lambda: 32768
        return c

    def test_nothing_until_a_reply_is_counted(self):
        self.assertIsNone(self.chat()._live_tokens(busy=True))

    def test_working_chat_and_reply(self):
        c = self.chat()
        c._last_prompt_tokens, c._live_last_reply, c._live_reply = (24000, 92160), 784, 1203
        self.assertEqual(c._live_tokens(busy=True), {"chat": 24784, "space": 59392, "reply": 1203, "estimated": False})
        self.assertEqual(c._live_tokens(busy=False), {"chat": 24784, "space": 59392, "reply": None, "estimated": False})

    def test_estimated_while_a_save_streams(self):
        import time
        c = self.chat()
        c.active_profile_name = "heavy-coding"
        c._last_prompt_tokens, c._live_last_reply, c._live_reply = (24000, 92160), 0, 300
        c._live_rates = {"heavy-coding": 14.0}
        c._live_first_piece = time.monotonic() - 100  # 100 s in: about 1,400 tokens, though only 300 pieces showed
        shown = c._live_tokens(busy=True)
        self.assertTrue(shown["estimated"])
        self.assertGreater(shown["reply"], 1300)

    def test_counted_as_it_streams_then_exact(self):
        src = chat_source()
        self.assertIn("self._live_reply += 1", src)
        self.assertIn("self._live_reply, self._live_last_reply = eg or self._live_reply, eg", src)
        self.assertIn('"tokens": self._live_tokens(busy),', src)

    def test_drawn(self):
        import pygame
        pygame.init()
        from systems.render import FaceRenderer
        from systems import project_screen
        r = types.SimpleNamespace(_BMO_PIXELS=FaceRenderer._BMO_PIXELS, _BMO_COLORS=FaceRenderer._BMO_COLORS,
                                  _BMO_LIMBS=FaceRenderer._BMO_LIMBS, _BMO_SHOULDER_ROW=FaceRenderer._BMO_SHOULDER_ROW,
                                  _draw_indicator=lambda *a, **k: None)
        screen = pygame.display.set_mode((900, 70))
        font = pygame.font.Font(None, 20)
        shots = []
        for tokens in (None, {"chat": 24784, "space": 59392, "reply": 1203}):
            screen.fill((0, 0, 0))
            project_screen._status_line(r, screen, {"line": "Working", "busy": True, "talking": False,
                                                    "tokens": tokens}, pygame.Rect(0, 0, 900, 62), font, 0.0)
            shots.append(pygame.image.tobytes(screen, "RGB"))
        self.assertNotEqual(shots[0], shots[1])

    def test_heavys_answer_buffer(self):
        heavy = config.MODEL_PROFILES.get("heavy-coding")
        if not heavy:
            self.skipTest("Heavy Coding isn't installed here")
        self.assertEqual((heavy["num_ctx"], heavy["num_predict"]), (92160, 32768))


if __name__ == "__main__":
    unittest.main()
