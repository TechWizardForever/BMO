"""The drawing chat's window (roadmap #6, 2026-12-22), driven with made-up mouse and key events on a hidden screen."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())
os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

import drawing_chat_app as app  # noqa: E402


class FakeClient:
    def __init__(self, room):
        self.room, self.sent, self.connected, self.closed = room, [], True, False

    def send_drawing(self, strokes):
        self.sent.append([dict(s, p=list(s["p"])) for s in strokes])
        return True

    def close(self):
        self.closed = True


class TheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((1040, 640))

    def setUp(self):
        self.clients = []

        def connect(room, on_message):
            self.clients.append(FakeClient(room))
            return self.clients[-1]
        self.chat = app.DrawingChat(connect, "Henry")

    def at(self, x, y):
        return (app.CANVAS.left + x * app.SCALE, app.CANVAS.top + y * app.SCALE)

    def test_a_line_drawn_and_sent_in_the_panels_pixels(self):
        chat = self.chat
        chat.draw(self.screen)
        chat.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=self.at(10, 20)))
        chat.handle(pygame.event.Event(pygame.MOUSEMOTION, pos=self.at(30, 25), rel=(1, 1), buttons=(1, 0, 0)))
        chat.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=self.at(30, 25)))
        chat.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode="\r"))
        self.assertEqual(self.clients[0].sent, [[{"c": 1, "s": 2, "p": [10, 20, 30, 25]}]])
        self.assertEqual(chat.strokes, [])

    def test_friends_drawings_and_rooms(self):
        chat = self.chat
        chat.inbox.put({"t": "welcome", "people": ["Henry", "Finn"], "history": []})
        chat.inbox.put({"t": "draw", "from": "Finn", "strokes": [{"c": 3, "s": 2, "p": [5, 5, 50, 50]}]})
        chat.inbox.put({"t": "draw", "from": "Bad", "strokes": [{"c": 99, "s": 2, "p": [5, 5]}]})
        chat.take_in()
        self.assertEqual([m["from"] for m, _ in chat.log], ["Finn"])
        chat.draw(self.screen)
        chat.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_b, mod=0, unicode="b"))
        self.assertEqual((chat.room, self.clients[0].closed, self.clients[1].room), ("B", True, "B"))

    def test_undo_clear_and_eraser(self):
        chat = self.chat
        chat.draw(self.screen)
        chat.erasing = True
        chat.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=self.at(1, 1)))
        self.assertEqual(chat.strokes[0]["c"], 0)      # paper
        chat.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_z, mod=pygame.KMOD_CTRL, unicode=""))
        self.assertEqual(chat.strokes, [])

    def test_the_relay_away_is_said(self):
        self.chat.inbox.put({"t": "closed", "why": "ConnectionRefusedError"})
        self.chat.take_in()
        self.assertIn("No relay", self.chat.status)

    def test_from_its_menu_entry_the_internet_chat_joined_before_or_one_at_home(self):
        # 2026-12-23: with neither --serve nor --relay (its app menu entry) it used to stop with "Say where"
        folder = Path(tempfile.mkdtemp())
        settings = folder / "drawing-chat.json"
        self.assertIsNone(app.saved_internet_relay(settings))  # never joined one: a chat on this PC, as --serve
        settings.write_text('{"relay": "wss://bmo-chat.example.workers.dev", "key": "k1"}')
        self.assertEqual(app.saved_internet_relay(settings), "wss://bmo-chat.example.workers.dev")
        settings.write_text('{"relay": "wss://bmo-chat.example.workers.dev"}')
        self.assertIsNone(app.saved_internet_relay(settings))  # no key kept: not joined after all
        settings.write_text("not json")
        self.assertIsNone(app.saved_internet_relay(settings))
        source = (ROOT / "drawing_chat_app.py").read_text()
        self.assertNotIn("Say where", source)
        self.assertIn("own_apps.one_copy(own_apps.DRAWING_CHAT)", source.split('if __name__ == "__main__":')[1])

    def test_a_home_relay_needs_no_key(self):
        self.assertEqual(app.relay_url("ws://192.168.1.5:8765/", "C", Path(tempfile.mkdtemp()) / "s.json"),
                         "ws://192.168.1.5:8765/room/C")


if __name__ == "__main__":
    unittest.main()
