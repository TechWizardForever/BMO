"""BMO's drawing chat (roadmap #6, 2026-12-22): the relay's rules on BMO's side, and two BMOs drawing to each other
through the local relay (the same rules as the Cloudflare one, chat_relay/)."""
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import drawing_chat as dc  # noqa: E402


def stroke(p, c=1, s=2):
    return {"c": c, "s": s, "p": p}


class TheRules(unittest.TestCase):
    def test_same_as_the_relays(self):
        self.assertEqual(dc.clean_drawing({"t": "draw", "id": "x1", "strokes": [stroke([0, 0, 10, 10])], "x": 1}),
                         {"t": "draw", "id": "x1", "strokes": [stroke([0, 0, 10, 10])]})
        for bad in ({"t": "draw", "strokes": []}, {"t": "draw", "strokes": [stroke([dc.WIDTH, 0])]},
                    {"t": "draw", "strokes": [stroke([0, -1])]}, {"t": "draw", "strokes": [stroke([0, 0, 1])]},
                    {"t": "draw", "strokes": [stroke([0.5, 0])]}, {"t": "draw", "strokes": [stroke([0, 0], 8)]},
                    {"t": "draw", "strokes": [stroke([0, 0], 1, 9)]}, {"t": "draw", "strokes": [stroke([0, 0])] * 301},
                    {"t": "draw", "strokes": [stroke([1] * 16002)]}, {"t": "chat", "strokes": [stroke([0, 0])]},
                    None, {"t": "draw", "strokes": [stroke([True, 0])]}):
            self.assertIsNone(dc.clean_drawing(bad), str(bad)[:60])
        self.assertEqual(dc.clean_name("Henry <script>"), "Henry script")
        self.assertEqual(dc.clean_name(""), "BMO friend")
        self.assertEqual(len(dc.clean_name("x" * 40)), 16)

    def test_the_numbers_match_protocol_js(self):
        text = (ROOT / "chat_relay" / "protocol.js").read_text()
        for name, value in (("WIDTH", dc.WIDTH), ("HEIGHT", dc.HEIGHT), ("COLORS", len(dc.PALETTE)),
                            ("MAX_STROKES", dc.MAX_STROKES), ("MAX_POINTS", dc.MAX_POINTS), ("HISTORY", dc.HISTORY),
                            ("PER_MINUTE", dc.PER_MINUTE)):
            self.assertRegex(text, rf"export const {name} = {value};", name)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_relays_own_tests(self):
        done = subprocess.run(["node", "--test", str(ROOT / "chat_relay")], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout[-800:] + done.stderr[-400:])


@unittest.skipUnless(dc.available(), "needs the websockets package")
class TwoBMOs(unittest.TestCase):
    def setUp(self):
        self.relay = dc.LocalRelay()
        self.port = self.relay.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.relay.stop()

    def join(self, name, room="A"):
        heard = queue.Queue()
        client = dc.Client(f"ws://127.0.0.1:{self.port}/room/{room}", name, heard.put)
        client.start()
        self.clients.append(client)
        self.assertEqual(self.next(heard, "welcome")["t"], "welcome")
        return client, heard

    @staticmethod
    def next(heard, kind, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                message = heard.get(timeout=0.2)
            except queue.Empty:
                continue
            if message.get("t") == kind:
                return message
        raise AssertionError(f"no {kind} within {seconds} s")

    def test_a_drawing_reaches_the_room_and_stays_for_newcomers(self):
        henry, henry_heard = self.join("Henry")
        finn, finn_heard = self.join("Finn")
        self.assertEqual(self.next(henry_heard, "join")["name"], "Finn")
        self.assertTrue(henry.send_drawing([stroke([10, 10, 20, 20], c=2, s=3)]))
        got = self.next(finn_heard, "draw")
        self.assertEqual((got["from"], got["strokes"]), ("Henry", [stroke([10, 10, 20, 20], c=2, s=3)]))
        self.assertEqual(self.next(henry_heard, "draw")["from"], "Henry")   # the sender sees it went through
        jake, jake_heard = dc.Client(f"ws://127.0.0.1:{self.port}/room/A", "Jake", None), queue.Queue()
        jake.on_message = jake_heard.put
        jake.start()
        self.clients.append(jake)
        welcome = self.next(jake_heard, "welcome")
        self.assertEqual([d["from"] for d in welcome["history"]], ["Henry"])
        self.assertEqual(sorted(welcome["people"]), ["Finn", "Henry", "Jake"])

    def test_other_rooms_dont_see_it(self):
        henry, _ = self.join("Henry", "A")
        _, bea_heard = self.join("Bea", "B")
        henry.send_drawing([stroke([1, 1])])
        with self.assertRaises(AssertionError):
            self.next(bea_heard, "draw", seconds=0.8)

    def test_rules_and_slowing_down(self):
        henry, heard = self.join("Henry")
        self.assertFalse(henry.send_drawing([stroke([999, 0])]))   # not even sent
        for _ in range(dc.PER_MINUTE):
            henry.send_drawing([stroke([1, 1])])
            self.next(heard, "draw")
        henry.send_drawing([stroke([1, 1])])
        self.assertEqual(self.next(heard, "error")["why"], "slow down")

    def test_a_relay_thats_away_says_so(self):
        heard = queue.Queue()
        client = dc.Client("ws://127.0.0.1:9/room/A", "Henry", heard.put, open_timeout=2)
        client.start()
        self.assertEqual(self.next(heard, "closed")["t"], "closed")
        self.assertFalse(client.send_drawing([stroke([1, 1])]))


if __name__ == "__main__":
    unittest.main()
